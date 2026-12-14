#!/usr/bin/env python3
"""Synthetic morning-brief demo for Ruby (offline, practice mode, nothing is sent).

What runs for real: Ruby's own tick (``ruby.tick.run``), its practice-mode config writer (``paths.install_config``),
the Daily Rhythm switch (``rhythm.set_mode``), the router client's schema checks, the lane validator, the rhythm
composer, the SQLite store and the shadow digest composer (``digest.compose``).

What is replaced, in-process, so the demo needs no accounts, devices or network:
  * the source collectors return invented records (a task, a bill and a calendar event);
  * the local model is a scripted stand-in that answers the router client's readiness polls and returns one fixed
    JSON answer (it never opens a socket). One of its three proposed lines claims an action Ruby never takes
    ("I booked ..."), so the demo also shows Ruby's own validator dropping it;
  * the message transport raises if anything tries to send, so a send attempt would fail the demo loudly.

Usage (from the repository root, with Python >= 3.11):
    python3 demo/sample_briefing.py --workdir <a new, empty directory>

Every file the demo writes lives under --workdir. Delete that directory afterwards.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_CORE = HERE.parent / "core"

MONDAY = (2026, 11, 23)                                 # a Monday
FETCHED = "2026-11-23T13:00:00+00:00"
MODEL = "demo/local-model"
RHYTHM_SCHEMA = "ruby_rhythm"


class SendRefused(RuntimeError):
    pass


class NoSend:
    """Message transport stand-in: any call is a demo failure (practice mode must not send)."""

    def __init__(self):
        self.calls = 0

    def __call__(self, *args, **kwargs):
        self.calls += 1
        raise SendRefused("the demo refuses to send messages")


class ScriptedModel:
    """Stands in for a local llama.cpp router at the transport seam of ``ruby.router.Router``.

    GET /models reports the configured model as loaded, GET /slots reports one idle slot, and every chat completion
    is answered from a fixed script keyed by the JSON-schema name Ruby asks for. No socket is opened."""

    def __init__(self, rhythm_answer: dict):
        self.rhythm_answer = rhythm_answer
        self.completions: list[str] = []

    def __call__(self, method, url, body, connect_timeout, total_timeout):
        path = "/" + url.split("://", 1)[1].split("/", 1)[1] if "/" in url.split("://", 1)[1] else "/"
        path = path.split("?", 1)[0]
        if method == "GET" and path.endswith("/models"):
            return 200, {"object": "list", "data": [{"id": MODEL, "object": "model", "status": {"value": "loaded"}}]}
        if method == "GET" and path.endswith("/slots"):
            return 200, [{"id": 0, "is_processing": False}]
        if method == "POST" and path.endswith("/chat/completions"):
            name = body["response_format"]["json_schema"]["name"]
            self.completions.append(name)
            if name == RHYTHM_SCHEMA:
                doc = self.rhythm_answer
            else:  # the regular interrupt judgment: stay silent, so only the brief is shown
                doc = {"decision": "silent", "item_ref": None, "trigger": None, "lane": None,
                       "time_critical": False, "text": None}
            return 200, {"model": MODEL, "choices": [{"index": 0, "finish_reason": "stop",
                                                      "message": {"role": "assistant", "content": json.dumps(doc)}}],
                         "usage": {"prompt_tokens": 100, "completion_tokens": 30}}
        return 404, None


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def synthetic_records(base):
    """Invented records in the shape Ruby's collectors produce. No real account, person or place."""
    return {
        "todoist": [base.record("personal", "todoist", "todoist:1", FETCHED, title="Renew library card",
                                due="2026-11-23", due_has_time=False, overdue=False, evidence_sources=["todoist"])],
        "bills": [base.record("personal", "bills", "bill:water", FETCHED, payee="Water utility", category="utilities",
                              due_rule="monthly", next_due="2026-11-23", overdue=False, amount=40.0, autopay=False,
                              status="active", source_hint=None, last_seen=None, eligible=True,
                              needs_confirmation=False)],
        "calendar": [base.record("personal", "calendar", "cal:dentist", FETCHED, event_id="dentist",
                                 occurrence="2026-11-23T15:30:00-05:00", title="Dentist checkup",
                                 start="2026-11-23T15:30:00-05:00", end="2026-11-23T16:00:00-05:00", all_day=False,
                                 busy=True, location=None, virtual=False)],
    }


def fake_collectors(records: dict, base):
    def make(source):
        def fn(cfg, now, *rest):
            recs = records.get(source, [])
            return base.Result(list(recs), base.coverage(source, True, None, len(recs)))
        return fn
    return {s: make(s) for s in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}


def main() -> int:
    ap = argparse.ArgumentParser(description="Offline synthetic morning-brief demo (practice mode, sends nothing).")
    ap.add_argument("--workdir", required=True, help="a new or empty directory; everything is written here")
    ap.add_argument("--core", default=str(DEFAULT_CORE), help="Ruby core checkout (default: ../core)")
    a = ap.parse_args()

    work = Path(a.workdir).expanduser().absolute()
    if work.exists() and any(work.iterdir()):
        print(f"REFUSED: --workdir must be new or empty: {work}")
        return 2
    core = Path(a.core).expanduser().resolve()
    if not (core / "ruby" / "tick.py").is_file():
        print(f"REFUSED: no Ruby core at {core}")
        return 2

    data = work / "profiles" / "ruby" / "workspace"
    data.mkdir(parents=True)
    os.environ["RUBY_DATA"] = str(data)          # Ruby's documented data-dir override; nothing else is consulted
    for var in ("RUBY_MODE", "RUBY_NOW", "RUBY_GPU_LEASE", "HERMES_HOME"):
        os.environ.pop(var, None)
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(core))

    from ruby import clock, digest, paths, rhythm, router, schedule, store, tick
    from ruby.collectors import base

    # Ruby's runtime clock, resolved once (RUBY_TZ, then <data dir>/clock.json, then America/New_York). The demo runs
    # the same wall-clock times in whatever zone Ruby is configured for, so `RUBY_TZ=America/Los_Angeles` moves every
    # instant three hours and nothing else.
    tz = schedule.TZ
    brief_at = datetime(*MONDAY, 8, 0, tzinfo=tz)            # the weekday brief slot (08:00 wall clock)
    digest_at = datetime(*MONDAY, 21, 0, tzinfo=tz)          # evening, when the shadow digest would be composed

    (data / "collectors.json").write_text(json.dumps(
        {"schema": "ruby-collectors/v1", "timeouts_s": {"default": 2},
         **{k: {} for k in ("calendar", "travel", "todoist", "reminders", "weather", "bills", "mail")}}))
    # base_url stays at the loopback default; the scripted transport answers instead of a server.
    (data / "router.json").write_text(json.dumps({"schema": "ruby-router/v1", "model": MODEL}))
    (data / "judge.json").write_text(json.dumps({"max_silence_h": 12}))

    setup_at = datetime(2026, 11, 22, 12, 0, tzinfo=tz)      # the day before, on the same clock
    paths.install_config(data, now=setup_at)                     # what a fresh `rubyctl.py install` writes
    rhythm.set_mode(data, "shadow", by="demo", now=setup_at)    # `rubyctl.py rhythm set-mode shadow`

    answer = {"slot": "brief", "items": [
        {"ref": "todoist:1", "why": "Your library card renewal is due today.", "related_refs": None},
        {"ref": "bill:water", "why": "The water bill is due today and is not on autopay.", "related_refs": None},
        # Ruby never acts on its own; the validator must refuse this line (rule completed_action_claim).
        {"ref": "cal:dentist", "why": "I booked your dentist checkup for 3:30 PM.", "related_refs": None},
    ]}
    model = ScriptedModel(answer)
    clock = Clock()
    judge_router = router.Router({"model": MODEL, "poll_interval_s": 30}, transport=model,
                                 clock=clock.monotonic, sleep=clock.sleep)
    sender = NoSend()
    records = synthetic_records(base)
    rec = tick.run(now=brief_at, collectors=fake_collectors(records, base), judge_router=judge_router,
                   clock=clock.monotonic, transport=sender)

    cfg = paths.load_config(data)
    print("Ruby synthetic morning-brief demo (offline, practice mode)")
    print(f"mode: {cfg['mode']} (set by {cfg['mode_set_by']}); rhythm: {rhythm.load_config(data)['mode']}")
    print(f"tick at {brief_at.isoformat()}: decision={rec.get('decision')} "
          f"rhythm_slot={rec.get('rhythm_slot')} rhythm_outcome={rec.get('rhythm_outcome')}")

    conn = store.open_store(data)
    try:
        row = conn.execute("SELECT slot, mode, outcome, items_proposed, items_shown, dropped, text "
                           "FROM rhythm_runs ORDER BY id").fetchone()
        if row is None:
            print("FAILED: no rhythm run was recorded")
            return 1
        rules = json.loads(row["dropped"] or "{}").get("validator_rules", {})
        print(f"rhythm run: slot={row['slot']} mode={row['mode']} outcome={row['outcome']} "
              f"items_proposed={row['items_proposed']} items_shown={row['items_shown']}")
        print("dropped by validator: " + (", ".join(f"{k}={v}" for k, v in sorted(rules.items())) or "none"))
        print("--- prepared brief (stored, not sent) ---")
        print(row["text"] or "(no text)")
        print("--- shadow digest preview (composed, not sent) ---")
        plan = digest.compose(conn, digest_at, digest.load_config(data))
        for item in plan["items"]:
            print(f"{item[0]}: {item[4]}")
        if not plan["items"]:
            print("(empty)")
    finally:
        conn.close()

    text = row["text"] or ""
    claim_shown = "I booked" in text
    print("--- checks ---")
    print(f"messages sent: {sender.calls}")
    print(f"scripted model answers: {len(model.completions)} ({', '.join(sorted(set(model.completions)))})")
    print(f"action-claim line in brief: {'YES (FAIL)' if claim_shown else 'no'}")
    ok = (sender.calls == 0 and not claim_shown and row["mode"] == "shadow" and row["outcome"] == "shadow"
          and row["items_shown"] == 2 and rules.get("completed_action_claim") == 1)
    print("DEMO OK" if ok else "DEMO FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
