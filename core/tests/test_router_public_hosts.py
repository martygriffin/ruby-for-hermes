"""Public / DNS model hosts behind an explicit opt-in (``allow_public_hosts``).

``SECURITY.md`` promises "No cloud model … no cloud fallback", so this is a policy change, not a bug fix: it goes out
as an issue first, and the default stays exactly as it was. With the key absent (the default) every host rule is
unchanged — ``test_private_host_only_when_explicitly_allowed`` in ``test_router.py`` keeps its two ``ConfigError``
assertions verbatim. With the key set, a DNS name or a public address is admitted **only** over https, **only** with
``api_key_env`` set, and **only** with ``readiness`` other than ``"router"`` (a public endpoint has no local
``/models`` status API); every result then records ``endpoint_policy`` so a run can be audited.
"""
from __future__ import annotations

import pytest

from router_helpers import FakeClock, FakeTransport, completion_doc, models_doc, slots_doc
from ruby import router

MODEL = "daily/test-model"
GOOD = completion_doc({"items": []})
SCHEMA = {"type": "object", "additionalProperties": False, "required": ["items"],
          "properties": {"items": {"type": "array", "maxItems": 3, "items": {"type": "object"}}}}
MSGS = [{"role": "user", "content": "invented"}]
CHAT = "POST /v1/chat/completions"
ENV_NAME = "HERMES_PROVIDER_EXAMPLE_API_KEY"
DNS, PUBLIC_IP = "https://models.example.org", "https://8.8.8.8"
LOCAL = "http://127.0.0.1:18080"


def cfg(**over):
    base = {"base_url": LOCAL, "model": MODEL, "poll_interval_s": 30}
    base.update(over)
    return base


def public_cfg(**over):
    """The minimum a public endpoint needs: the opt-in, https, a key name, and a readiness that is not "router"."""
    base = {"base_url": DNS, "allow_public_hosts": True, "api_key_env": ENV_NAME, "readiness": "models"}
    base.update(over)
    return cfg(**base)


class KeyedTransport(FakeTransport):
    """FakeTransport that also accepts the ``headers=`` the client sends when a key is configured."""

    def __init__(self, script, clock=None):
        super().__init__(script, clock)
        self.headers: list = []

    def __call__(self, method, url, body, connect_timeout, total_timeout, headers=None):
        self.headers.append(headers)
        return super().__call__(method, url, body, connect_timeout, total_timeout)


# ---------- the default is unchanged ----------

@pytest.mark.parametrize("url", [DNS, "http://models.example.org", PUBLIC_IP, "https://1.1.1.1:8443"])
def test_public_hosts_are_refused_without_the_opt_in(url):
    with pytest.raises(router.ConfigError):
        router.parse_config(cfg(base_url=url))


def test_the_opt_in_does_not_loosen_the_allow_list():
    with pytest.raises(router.ConfigError):     # a public address can never be allow-listed
        router.parse_config(public_cfg(allowed_hosts=["8.8.8.8"]))
    with pytest.raises(router.ConfigError):     # DNS names are never allow-list entries
        router.parse_config(public_cfg(allowed_hosts=["models.example.org"]))


def test_allow_public_hosts_must_be_a_boolean():
    for bad in ("true", 1, None, []):
        with pytest.raises(router.ConfigError):
            router.parse_config(cfg(allow_public_hosts=bad))


def test_loopback_and_private_hosts_are_unaffected_by_the_new_key():
    for url, hosts in ((LOCAL, []), ("http://localhost:18080", []), ("http://[::1]:18080", []),
                       ("http://10.20.30.40:8080", ["10.20.30.40"])):
        router.parse_config(cfg(base_url=url, allowed_hosts=hosts))
        assert router.endpoint_policy(router.parse_config(cfg(base_url=url, allowed_hosts=hosts))) == "local"


# ---------- the opt-in admits exactly what it says ----------

@pytest.mark.parametrize("url", [DNS, PUBLIC_IP, "http://127.0.0.1:18080"])
def test_a_public_host_passes_with_the_opt_in(url):
    parsed = router.parse_config(public_cfg(base_url=url))
    assert parsed["allow_public_hosts"] is True
    assert router.endpoint_policy(parsed) == ("public" if url != LOCAL else "local")
    router.Router(public_cfg(base_url=url, _env_file=None), transport=KeyedTransport({}))


@pytest.mark.parametrize("url", ["http://models.example.org", "http://8.8.8.8"])
def test_a_public_host_must_be_https(url):
    with pytest.raises(router.ConfigError) as exc:
        router.parse_config(public_cfg(base_url=url))
    assert "https" in str(exc.value)


def test_a_public_host_needs_an_api_key():
    with pytest.raises(router.ConfigError) as exc:
        router.parse_config(public_cfg(api_key_env=None))
    assert "api_key_env" in str(exc.value)


def test_a_public_host_cannot_use_router_readiness():
    with pytest.raises(router.ConfigError) as exc:
        router.parse_config(public_cfg(readiness="router"))
    assert "readiness" in str(exc.value)
    for ok in ("models", "none"):
        assert router.parse_config(public_cfg(readiness=ok))["readiness"] == ok


def test_the_api_key_name_must_still_be_a_provider_key():
    with pytest.raises(router.ConfigError):
        router.parse_config(public_cfg(api_key_env="TELEGRAM_BOT_TOKEN"))


# ---------- fallbacks: each public entry carries the same rules ----------

def test_a_public_fallback_inherits_the_policy_and_is_validated():
    ok = router.parse_config(public_cfg(fallbacks=[
        {"label": "second", "base_url": "https://second.example.org", "model": "second/model",
         "api_key_env": ENV_NAME}]))
    entries = {label: ep for label, _shares, ep in router.chain_configs(ok)}
    assert entries["primary"]["allow_public_hosts"] is True and entries["second"]["allow_public_hosts"] is True
    assert entries["second"]["readiness"] == "models"        # readiness is inherited by the entry
    assert entries["second"]["api_key_env"] == ENV_NAME
    assert router.endpoint_policy(entries["second"]) == "public"
    with pytest.raises(router.ConfigError):          # a public fallback without its own key is refused (R7 keeps
        router.parse_config(public_cfg(fallbacks=[   # each endpoint's key its own: the primary's is never inherited)
            {"label": "second", "base_url": "https://second.example.org", "model": "second/model"}]))
    with pytest.raises(router.ConfigError):          # ... and cannot fall back to router readiness
        router.parse_config(public_cfg(fallbacks=[
            {"label": "second", "base_url": "https://second.example.org", "model": "second/model",
             "readiness": "router"}]))


def test_a_public_fallback_from_a_local_primary():
    parsed = router.parse_config(cfg(allow_public_hosts=True, fallbacks=[
        {"label": "remote", "base_url": "https://models.example.org", "model": MODEL,
         "api_key_env": ENV_NAME, "readiness": "models"}]))
    entries = {label: ep for label, _shares, ep in router.chain_configs(parsed)}
    assert router.endpoint_policy(entries["primary"]) == "local"
    assert router.endpoint_policy(entries["remote"]) == "public"


# ---------- every result records where its text could have gone ----------

def test_a_local_result_is_recorded_as_local():
    clock = FakeClock()
    t = FakeTransport({"GET /models": [(200, models_doc([(MODEL, "loaded")]))],
                       "GET /slots": [(200, slots_doc([False]))], CHAT: [(200, GOOD)]}, clock)
    c = router.Router(cfg(), transport=t, clock=clock.monotonic, sleep=clock.sleep)
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.endpoint_policy == "local" and res.record()["endpoint_policy"] == "local"
    assert c.wait_ready(1).endpoint_policy == "local"


def test_a_public_result_is_recorded_as_public_and_sends_its_key(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"{ENV_NAME}=example-not-a-real-key\n")
    clock = FakeClock()
    t = KeyedTransport({"GET /v1/models": [(200, {"object": "list", "data": [{"id": MODEL}]})],
                        CHAT: [(200, GOOD)]}, clock)
    c = router.Router(public_cfg(models_path="/v1/models", _env_file=str(env)),
                      transport=t, clock=clock.monotonic, sleep=clock.sleep)
    assert c.endpoint_policy == "public" and c.key_missing is False
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "ok" and res.endpoint_policy == "public"
    assert res.record()["endpoint_policy"] == "public"
    assert all(h == {"Authorization": "Bearer example-not-a-real-key"} for h in t.headers if h)
    assert c.wait_ready(1).endpoint_policy == "public"


def test_a_missing_key_on_a_public_endpoint_never_requests(tmp_path):
    clock = FakeClock()
    t = KeyedTransport({CHAT: [(200, GOOD)]}, clock)
    c = router.Router(public_cfg(_env_file=str(tmp_path / "absent.env")),
                      transport=t, clock=clock.monotonic, sleep=clock.sleep)
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "error" and res.error == "api_key_missing"
    assert res.endpoint_policy == "public" and t.posts() == []


def test_a_chain_result_carries_the_policy_of_the_entry_that_answered(tmp_path):
    env = tmp_path / ".env"
    env.write_text(f"{ENV_NAME}=example-not-a-real-key\n")
    clock = FakeClock()
    t = KeyedTransport({"GET /models": [(200, models_doc([(MODEL, "loaded")]))],
                        "GET /slots": [(200, slots_doc([False]))],
                        "GET /v1/models": [(200, {"object": "list", "data": [{"id": MODEL}]})],
                        CHAT: [(200, GOOD)]}, clock)
    cfg_ = cfg(allow_public_hosts=True, _env_file=str(env), fallbacks=[
        {"label": "remote", "base_url": DNS, "model": MODEL, "api_key_env": ENV_NAME, "readiness": "models",
         "models_path": "/v1/models"}])
    c = router.Router(cfg_, transport=t, clock=clock.monotonic, sleep=clock.sleep)
    res = c.complete(MSGS, SCHEMA, deadline_s=60)
    assert res.outcome == "ok" and res.endpoint == "primary" and res.endpoint_policy == "local"
    assert [a["endpoint"] for a in res.attempts][0] == "primary"
