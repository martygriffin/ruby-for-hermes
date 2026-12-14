"""A server without llama.cpp-router semantics must be able to read ``ready`` (``readiness``).

``status()`` used to require ``GET models_path`` to answer 200 with ``{"data": [{"id", "status"}]}``; anything else was
``offline``, so an OpenAI-compatible endpoint with no ``/models`` route at all (a plain llama-server with a different
path, LM Studio behind a proxy, a provider) never became ready and every request ended ``offline``.

The fix is a probe setting, not a looser rule: ``readiness`` = ``router`` (default, today's behaviour) | ``models`` |
``none``. The ``state`` vocabulary, ``wait_ready``/``busy_timeout`` semantics and every default are unchanged, and no
test of the router-mode path was touched.
"""
from __future__ import annotations

import pytest

from router_helpers import FakeTransport, completion_doc, models_doc, slots_doc
from ruby import router

MODEL = "daily/test-model"
GOOD = completion_doc({"items": []})
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "object"}}}}
MSGS = [{"role": "user", "content": "invented"}]
CHAT = "POST /v1/chat/completions"


def client(script, gpu_lease=lambda: False, **over):
    """A router with a fake clock and transport (no network, no sleeps)."""
    from router_helpers import FakeClock
    clock = FakeClock()
    t = FakeTransport(script, clock)
    return router.Router({"base_url": "http://127.0.0.1:18080", "model": MODEL, "poll_interval_s": 30, **over},
                         transport=t, clock=clock.monotonic, sleep=clock.sleep, gpu_lease=gpu_lease), t, clock


# ---------- the defect: an endpoint with no /models route ----------

def test_no_models_route_stays_offline_under_router():
    """The default is unchanged: no llama.cpp-router document, no readiness."""
    c, t, _ = client({CHAT: [(200, GOOD)]})
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "offline" and res.last_error == "models_http_404"
    assert t.posts() == []


def test_no_models_route_reaches_ready_under_models():
    c, t, _ = client({CHAT: [(200, GOOD)]}, readiness="models")
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "ok" and len(t.posts()) == 1


def test_no_models_route_reaches_ready_under_none():
    c, t, _ = client({CHAT: [(200, GOOD)]}, readiness="none")
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "ok" and len(t.posts()) == 1
    assert {m for m, *_ in t.calls} == {"POST"}          # no probe at all: no GET was sent


def test_none_never_waits_or_polls():
    c, t, clock = client({CHAT: [(200, GOOD)]}, readiness="none")
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "ok" and res.wait_ms == 0 and res.polls == 1 and clock.sleeps == []


# ---------- an OpenAI-compatible model list ----------

def test_models_list_without_per_model_status_is_ready():
    c, t, _ = client({"GET /v1/models": [(200, {"object": "list", "data": [{"id": MODEL, "object": "model"}]})],
                      CHAT: [(200, GOOD)]}, readiness="models", models_path="/v1/models")
    assert c.complete(MSGS, SCHEMA, deadline_s=60).outcome == "ok"
    assert [(m, url.split("://")[1].split("/", 1)[1]) for m, url, *_ in t.calls] == [
        ("GET", "v1/models"), ("POST", "v1/chat/completions")]


def test_models_list_naming_another_model_is_missing_and_not_waited_on():
    c, t, clock = client({"GET /v1/models": [(200, {"object": "list", "data": [{"id": "other/model"}]})],
                          CHAT: [(200, GOOD)]}, readiness="models", models_path="/v1/models")
    res = c.complete(MSGS, SCHEMA, deadline_s=600)
    assert res.outcome == "model_missing" and clock.sleeps == [] and t.posts() == []


def test_models_list_that_is_empty_is_not_offline():
    c, t, _ = client({"GET /v1/models": [(200, {"object": "list", "data": []})], CHAT: [(200, GOOD)]},
                     readiness="models", models_path="/v1/models")
    assert c.complete(MSGS, SCHEMA, deadline_s=60).outcome == "ok"


def test_models_mode_still_calls_a_refused_connection_offline():
    c, t, _ = client({"GET /v1/models": [ConnectionRefusedError()]}, readiness="models", models_path="/v1/models")
    res = c.complete(MSGS, SCHEMA, deadline_s=10, offline_grace_s=0)
    assert res.outcome == "offline" and res.error == "connect" and t.posts() == []


# ---------- none: never busy, and the request is the only signal ----------

def test_none_is_never_busy_although_slots_say_busy():
    script = {"GET /models": [(200, models_doc([(MODEL, "loaded")]))], "GET /slots": [(200, slots_doc([True]))],
              CHAT: [(200, GOOD)]}
    c, t, _ = client(script, readiness="none")
    assert c.status() == {"state": "ready"}
    res = c.complete(MSGS, SCHEMA, deadline_s=100)
    assert res.outcome == "ok" and res.wait_reason is None
    assert t.posts() and all("slots" not in url for _, url, *_ in t.calls)


def test_none_never_yields_busy_timeout():
    """Whatever the server would have said, ``none`` cannot end as ``busy_timeout``."""
    script = {"GET /models": [(200, models_doc([(MODEL, "unloaded"), ("x/other", "loaded")]))],
              "GET /slots": [(200, slots_doc([True]))], CHAT: [(200, GOOD)]}
    c, t, clock = client(script, readiness="none")
    assert c.wait_ready(deadline_s=200).outcome == "ok"
    assert c.complete(MSGS, SCHEMA, deadline_s=200).outcome == "ok"
    assert clock.sleeps == [] and t.posts()


def test_none_ignores_the_gpu_lease_but_models_does_not():
    c, t, _ = client({CHAT: [(200, GOOD)]}, readiness="none", gpu_lease=lambda: True)
    assert c.status() == {"state": "ready"} and c.complete(MSGS, SCHEMA, deadline_s=5).outcome == "ok"
    c, t, _ = client({"GET /models": [(200, models_doc([(MODEL, "loaded")]))]}, readiness="models",
                     gpu_lease=lambda: True)
    res = c.complete(MSGS, SCHEMA, deadline_s=5)
    assert res.outcome == "busy_timeout" and res.wait_reason == "gpu_lease" and t.posts() == []


# ---------- config: default, validation, fallbacks ----------

def test_readiness_defaults_to_router():
    assert router.DEFAULTS["readiness"] == "router"
    assert router.parse_config({"model": MODEL})["readiness"] == "router"
    assert router.READINESS == ("router", "models", "none")


@pytest.mark.parametrize("bad", ["slots", "", None, True, 1, "ROUTER"])
def test_readiness_is_validated(bad):
    with pytest.raises(router.ConfigError):
        router.parse_config({"model": MODEL, "readiness": bad})


@pytest.mark.parametrize("value", list(router.READINESS))
def test_every_readiness_value_parses(value):
    assert router.parse_config({"model": MODEL, "readiness": value})["readiness"] == value


def test_a_fallback_entry_may_override_readiness_and_inherits_it_by_default():
    cfg = router.parse_config({"model": MODEL, "readiness": "models",
                               "allowed_hosts": ["10.20.30.40", "10.20.30.41"], "fallbacks": [
        {"label": "second", "base_url": "http://10.20.30.40:8080", "model": "second/model"},
        {"label": "third", "base_url": "http://10.20.30.41:8080", "model": "third/model", "readiness": "none"},
    ]})
    entries = {label: ep for label, _shares, ep in router.chain_configs(cfg)}
    assert entries["primary"]["readiness"] == "models"
    assert entries["second"]["readiness"] == "models"      # inherited from the primary
    assert entries["third"]["readiness"] == "none"          # overridden by the entry


def test_an_unknown_fallback_key_is_still_refused():
    with pytest.raises(router.ConfigError):     # readiness is allowed; readiness_probe is not
        router.parse_config({"model": MODEL, "allowed_hosts": ["10.20.30.40"], "fallbacks": [
            {"label": "second", "base_url": "http://10.20.30.40:8080", "model": "m", "readiness_probe": "none"}]})


# ---------- the router-mode path is untouched ----------

def test_router_mode_vocabulary_is_unchanged():
    loaded = {"GET /models": [(200, models_doc([(MODEL, "loaded")]))], "GET /slots": [(200, slots_doc([False]))]}
    assert client(loaded)[0].status() == {"state": "ready"}
    busy = {"GET /models": [(200, models_doc([(MODEL, "loaded")]))], "GET /slots": [(200, slots_doc([True]))]}
    assert client(busy)[0].status() == {"state": "busy"}
    loading = {"GET /models": [(200, models_doc([(MODEL, "loading")]))]}
    assert client(loading)[0].status() == {"state": "loading"}
    other = {"GET /models": [(200, models_doc([(MODEL, "unloaded"), ("x/o", "loaded")]))]}
    assert client(other)[0].status() == {"state": "other_model"}
    missing = {"GET /models": [(200, models_doc([("x/o", "loaded")]))]}
    assert client(missing)[0].status() == {"state": "missing"}
    idle = {"GET /models": [(200, models_doc([(MODEL, "unloaded"), ("x/o", "unloaded")]))]}
    assert client(idle)[0].status() == {"state": "ready"}
    assert client(idle, allow_load_when_idle=False)[0].status() == {"state": "idle"}
    assert client({})[0].status() == {"state": "offline", "error": "models_http_404"}
