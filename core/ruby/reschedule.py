"""S18 Max FR06: exact, deadline-safe rescheduling proposals (pure; no I/O, no sends, no grants).

A proposal (:class:`Option`) is frozen when it is offered: the exact executor ``params`` of ONE request and their
``params_sha256`` (the ``ruby-grants/v1`` canonical hash, ``hands.authority.params_sha256``), the precondition it was
built on, its provenance (``evidence_sources`` / ``taint``) and an expiry. ``option_id`` hashes all of it, so a
persisted option that was edited (params, provenance, precondition) no longer loads. This module adds NO action
type and changes no executor: the requests it builds are the existing ``calendar.block.move`` (``dayplan.calq``,
the optional assistant's calendar executor) and ``todoist.reschedule`` (``hands.protocol``, ruby-hands) shapes, at level ``ask``,
and both executors still require the user's exact grant (``issuer.issue``) — an option never makes anything standing.

Two distinct kinds, never mixed for one task (:func:`bundle` refuses ``same_ref_twice``):

- ``calendar_block``: move one of Ruby's own calendar blocks to an exact slot **today** (local day, ``schedule.TZ``).
  The Todoist due date is untouched. The duration is kept in real elapsed time, so DST days stay exact; a wall time
  that does not exist (spring-forward gap) is refused. Without ``start`` the earliest free slot comes from
  ``dayplan.placer.next_free_slot``.
- ``todoist_date``: set a Todoist task's due DATE (``YYYY-MM-DD``) on or after today.

Deadlines (collector ``deadline`` + ``deadline_state``): a known deadline is never crossed (date or block end after it
-> ``past_deadline``; on the deadline day is allowed). An unknown deadline is not "no deadline": a Todoist re-date is
refused (``deadline_unknown``); a same-day block move cannot cross a deadline of today or later and is allowed.

Supported / unsupported (:data:`SUPPORT`) — refused visibly with a stable :class:`Refusal` code, never degraded:

- timed Todoist dues (``due_has_time``) -> ``unsupported:timed_due``: the unchanged hands adapter writes
  ``{"due_date": ...}`` and would silently drop the time (``hands/todoist.reschedule_body``);
- recurring dues -> ``unsupported:recurring`` (the adapter rebases the recurrence ``starting`` the new date — a
  different action than the one the user is shown);
- WORK lane -> ``never:work_lane`` for Todoist (hands never takes WORK); WORK calendar blocks move like any Ruby block.

Runtime interface (the reply / grant wiring is the runtime node's; nothing here sends, writes or issues):

1. offer:   ``o = propose_todoist_date(record, new_date, now=...)`` or ``propose_block_move(block, record, now=...,
   calendar_id=..., start=None|aware, busy=[(start, end), ...])`` -> :class:`Option` | :class:`Refusal`.
   Persist ``o.to_json()`` with the offer; render only ids / times (never titles here). ``bundle([...])`` gives a
   numbered choice its ``choice_sha256``.
2. consent: on the authenticated reply, ``o = load_option(stored)``; ``code = check_current(o, now=..., current=
   <fresh record>, current_block=<day_blocks row>, source_ok=<coverage ok>, used=<consumed option ids>)``; only
   ``"ok"`` proceeds. Then ``doc = to_request(o, now=..., seq=...)``; ``issuer.issue(conn, root, doc, source=...)``;
   enqueue; record ``o.option_id`` as used (replay -> ``replayed``).
3. outcome: ``verify(o, request=doc, response=<executor response>, readback=<re-collected record | block>,
   readback_ok=<source ok>)`` -> :class:`Verdict` ``verified`` only when the executor said ``executed`` AND an ok
   read-back shows exactly the proposed value; ``pending`` / ``unverified`` / ``failed`` otherwise — never "done".

Block dicts are exactly ``{block_id, ref, start, end, lane, state}`` (a projection of a ``day_blocks`` row).

Pre-write deadline fence (r1): hands' drift fingerprint (the record's ``fp`` = the request's ``seen``) binds the
normalised deadline (key presence, state, date; ``hands.protocol.deadline_of``). A deadline edited, deleted or made
unreadable after consent makes the executor's fresh read ``drift`` and nothing is written; a request whose ``seen`` used
the older deadline-free formula is refused the same way. The executor also refuses a due date past the fresh deadline
(``past_deadline``). Residual: Todoist's task update has no conditional (If-Match / version) form, so an edit landing
between the executor's fresh read and its POST cannot be prevented; the executor compares the provider's answer and
rolls back with ``deadline_changed``, and :func:`verify` still fails a crossed deadline. That is detect-and-restore,
not atomic protection.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from . import clock as _clock
from .dayplan import calq
from .dayplan.placer import Busy, PlacerConfig, next_free_slot
from .hands import authority, protocol
from .schedule import TZ, to_local

CONTRACT = "ruby-reschedule/v1"
V = 1
KIND_BLOCK, KIND_DATE = "calendar_block", "todoist_date"
ACTIONS = {KIND_BLOCK: calq.MOVE, KIND_DATE: "todoist.reschedule"}
LEVEL = "ask"
CLOCK_SKEW = timedelta(minutes=5)
SLOT_LEAD = timedelta(minutes=15)    # an automatic slot starts at least this far ahead (time for the user to answer)
DEADLINE_STATES = ("date", "none", "unknown")
BLOCK_KEYS = frozenset({"block_id", "ref", "start", "end", "lane", "state"})
OPTION_KEYS = frozenset({"v", "option_id", "kind", "action_type", "ref", "origin_lane", "params", "params_sha256",
                         "precondition", "evidence_sources", "taint", "created_at", "expires_at"})
TODOIST_REF_RE = re.compile(r"todoist:([A-Za-z0-9_-]{1,40})", re.ASCII)
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)

SUPPORT = {
    KIND_BLOCK: {"same_local_day": "supported", "other_day": "unsupported", "nonexistent_local_time": "unsupported",
                 "work_lane": "supported", "deadline_unknown": "supported", "past_deadline": "unsupported"},
    KIND_DATE: {"date_only_due": "supported", "timed_due": "unsupported", "recurring": "unsupported",
                "work_lane": "unsupported", "deadline_unknown": "unsupported", "past_deadline": "unsupported",
                "past_date": "unsupported"},
}
REFUSALS = (
    "unsupported:timed_due", "unsupported:recurring", "never:work_lane", "deadline_unknown", "past_deadline",
    "past_date", "no_change", "not_today", "nonexistent_local_time", "past_time", "slot_busy", "no_free_slot",
    "duration", "block_closed", "precondition_missing", "same_ref_twice", "empty", "refused_option",
    "malformed:ref", "malformed:source", "malformed:lane", "malformed:fp", "malformed:due", "malformed:deadline",
    "malformed:date", "malformed:block", "malformed:calendar_id", "malformed:start", "malformed:request",
)
CONSENT_CODES = ("ok", "replayed", "expired", "not_yet", "source_unavailable", "task_gone", "drift",
                 "deadline_changed", "block_gone", "block_closed", "block_changed", "slot_passed")
VERDICTS = ("verified", "pending", "unverified", "failed")


class ProposalError(ValueError):
    """A persisted option or a request that no longer matches its frozen proposal (stable ``code``)."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class Refusal:
    """A visible, text-free refusal: the caller says plainly that this one cannot be proposed (never degrades it)."""
    code: str
    ref: str | None = None
    kind: str | None = None
    ok: bool = False

    def to_json(self) -> dict:
        return {"ok": False, "code": self.code, "ref": self.ref, "kind": self.kind}


@dataclass(frozen=True)
class Verdict:
    status: str      # VERDICTS
    code: str


@dataclass(frozen=True)
class Option:
    v: int
    option_id: str
    kind: str
    action_type: str
    ref: str
    origin_lane: str
    params_json: str
    params_sha256: str
    precondition_json: str
    evidence_sources: tuple
    taint: str
    created_at: str
    expires_at: str
    ok: bool = True
    requires_grant: bool = True      # always: exact single-use consent, never a standing policy

    @property
    def params(self) -> dict:
        return json.loads(self.params_json)

    @property
    def precondition(self) -> dict:
        return json.loads(self.precondition_json)

    def to_json(self) -> dict:
        return {"v": self.v, "option_id": self.option_id, "kind": self.kind, "action_type": self.action_type,
                "ref": self.ref, "origin_lane": self.origin_lane, "params": self.params,
                "params_sha256": self.params_sha256, "precondition": self.precondition,
                "evidence_sources": list(self.evidence_sources), "taint": self.taint,
                "created_at": self.created_at, "expires_at": self.expires_at}


# ---------- helpers ----------

def _aware(now) -> datetime:
    if not isinstance(now, datetime) or now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("aware datetime required")
    return now


def _canon(value) -> str:
    return authority.canonical_json(value).decode("utf-8")


def _iso(value: datetime) -> str:
    return to_local(value).replace(microsecond=0).isoformat(timespec="seconds")


def _instant(value) -> datetime | None:
    """An aware value as a UTC instant (same-tzinfo comparisons in Python ignore ``fold``), else None."""
    if isinstance(value, str) and len(value) <= 40:
        value = authority.parse_ts(value)
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(timezone.utc)


def _valid_date(value) -> bool:
    if not isinstance(value, str) or _DATE_RE.fullmatch(value) is None:
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def deadline_of(record: dict) -> tuple[str, str | None]:
    """``(state, date)`` from a collector record. ``deadline_state`` when present (must agree with ``deadline``),
    else a bare ``deadline`` (date string or None); no evidence at all is ``unknown``. Raises :class:`ProposalError`
    ``malformed:deadline`` for a contradictory or malformed pair."""
    if "deadline_state" in record:
        state, value = record.get("deadline_state"), record.get("deadline")
        if state not in DEADLINE_STATES or (state == "date") != _valid_date(value) or \
                (state != "date" and value is not None):
            raise ProposalError("malformed:deadline")
        return state, value
    if "deadline" in record:
        value = record["deadline"]
        if value is None:
            return "none", None
        if _valid_date(value):
            return "date", value
        raise ProposalError("malformed:deadline")
    return "unknown", None


def _sources(record: dict | None, extra=()) -> tuple:
    cleaned = authority.clean_sources(record.get("evidence_sources")) if isinstance(record, dict) else None
    base = set(cleaned) if cleaned is not None else {"todoist", "unknown"}   # dropped provenance -> external
    return tuple(sorted(base | set(extra)))


def _option_id(fields: dict) -> str:
    return "o" + hashlib.sha256(authority.canonical_json(fields)).hexdigest()[:24]


def _make(kind, ref, lane, params, pre, sources, now) -> Option:
    fields = {"v": V, "kind": kind, "action_type": ACTIONS[kind], "ref": ref, "origin_lane": lane,
              "params_sha256": authority.params_sha256(params), "precondition": pre,
              "evidence_sources": list(sources), "taint": authority.taint_of(list(sources)),
              "created_at": _iso(now), "expires_at": _iso(authority.plan_grant_expiry(now, tz=_clock.RUNTIME_TZ))}
    return Option(v=V, option_id=_option_id(fields), kind=kind, action_type=fields["action_type"], ref=ref,
                  origin_lane=lane, params_json=_canon(params), params_sha256=fields["params_sha256"],
                  precondition_json=_canon(pre), evidence_sources=tuple(sources), taint=fields["taint"],
                  created_at=fields["created_at"], expires_at=fields["expires_at"])


def _task_pre(record: dict, kind: str):
    """Validate a non-WORK Todoist record; -> (task_id, precondition dict) or a Refusal."""
    def no(code):
        return Refusal(code, record.get("ref") if isinstance(record, dict) else None, kind)
    if not isinstance(record, dict):
        return no("malformed:ref")
    if record.get("source") != "todoist":
        return no("malformed:source")
    m = TODOIST_REF_RE.fullmatch(record.get("ref") or "") if isinstance(record.get("ref"), str) else None
    if m is None:
        return no("malformed:ref")
    if record.get("lane") == "work":
        return no("never:work_lane")
    if record.get("lane") not in protocol.ORIGIN_LANES:
        return no("malformed:lane")
    if any(k not in record for k in ("fp", "due", "due_has_time", "recurring")):
        return no("precondition_missing")
    if not isinstance(record["fp"], str) or protocol.FP_RE.fullmatch(record["fp"]) is None:
        return no("malformed:fp")
    if not isinstance(record["due_has_time"], bool) or not isinstance(record["recurring"], bool):
        return no("malformed:due")
    if record["due_has_time"]:
        return no("unsupported:timed_due")
    if record["recurring"]:
        return no("unsupported:recurring")
    if not _valid_date(record["due"]):
        return no("malformed:due")
    try:
        state, dl = deadline_of(record)
    except ProposalError as exc:
        return no(exc.code)
    return m.group(1), {"seen": record["fp"], "due": record["due"], "due_has_time": False, "recurring": False,
                        "deadline_state": state, "deadline": dl}


# ---------- proposals ----------

def propose_todoist_date(record: dict, new_date, *, now: datetime) -> Option | Refusal:
    """Exact ``todoist.reschedule`` of one date-only, non-recurring personal/business task to ``new_date``."""
    now = _aware(now)
    got = _task_pre(record, KIND_DATE)
    if isinstance(got, Refusal):
        return got
    task_id, pre = got
    ref = record["ref"]
    if isinstance(new_date, datetime) or not isinstance(new_date, (date, str)):
        return Refusal("malformed:date", ref, KIND_DATE)
    new = new_date.isoformat() if isinstance(new_date, date) else new_date
    if not _valid_date(new):
        return Refusal("malformed:date", ref, KIND_DATE)
    if pre["deadline_state"] == "unknown":
        return Refusal("deadline_unknown", ref, KIND_DATE)
    today = to_local(now).date().isoformat()
    if pre["deadline"] is not None and max(new, today) > pre["deadline"]:
        return Refusal("past_deadline", ref, KIND_DATE)
    if new < today:
        return Refusal("past_date", ref, KIND_DATE)
    if new == pre["due"]:
        return Refusal("no_change", ref, KIND_DATE)
    sources = _sources(record)
    tasks = [{"id": task_id, "seen": pre["seen"], "due_date": new}]
    try:
        doc = protocol.build_request("todoist.reschedule", tasks, request_id="rs-probe-0", why_ref="reschedule:probe",
                                     origin_lane=record["lane"], level=LEVEL, now=now, evidence_sources=list(sources))
    except protocol.ProtocolError:
        return Refusal("malformed:request", ref, KIND_DATE)
    return _make(KIND_DATE, ref, record["lane"], doc["params"], pre, sources, now)


def _real_wall_time(value: datetime) -> bool:
    """False for a wall time inside a DST gap (it does not exist: it would silently shift by an hour)."""
    back = value.astimezone(timezone.utc).astimezone(value.tzinfo)
    return back.replace(tzinfo=None) == value.replace(tzinfo=None)


def propose_block_move(block: dict, record: dict | None, *, now: datetime, calendar_id: str, start=None, busy=(),
                       config: PlacerConfig | None = None) -> Option | Refusal:
    """Exact ``calendar.block.move`` of one ``on`` Ruby block to a slot today, same elapsed duration."""
    now = _aware(now)
    ref = block.get("ref") if isinstance(block, dict) else None

    def no(code):
        return Refusal(code, ref if isinstance(ref, str) else None, KIND_BLOCK)
    if not isinstance(block, dict) or set(block) != BLOCK_KEYS:
        return no("malformed:block")
    b_start, b_end = _instant(block["start"]), _instant(block["end"])
    if (not isinstance(block["block_id"], str) or calq.BLOCK_ID_RE.fullmatch(block["block_id"]) is None or
            not isinstance(ref, str) or calq.TITLE_REF_RE.fullmatch(ref) is None or block["lane"] not in calq.LANES
            or b_start is None or b_end is None or b_end <= b_start):
        return no("malformed:block")
    if not calq.valid_calendar_id(calendar_id):
        return no("malformed:calendar_id")
    if block["state"] != "on":
        return no("block_closed")
    if record is not None and (not isinstance(record, dict) or record.get("ref") != ref):
        return no("malformed:ref")
    try:
        state, dl = deadline_of(record) if record is not None else ("unknown", None)
    except ProposalError as exc:
        return no(exc.code)
    duration = b_end - b_start
    minutes = duration.total_seconds() / 60
    if not calq.MIN_MIN <= minutes <= calq.MAX_MIN:
        return no("duration")
    today = to_local(now).date()
    spans = []
    for s, e in busy:
        s, e = _instant(s), _instant(e)
        if s is None or e is None:
            return no("malformed:start")
        spans.append((s, e))
    if start is None:
        slot = next_free_slot(int(minutes), day=today, tz=TZ, events=tuple(Busy(s, e) for s, e in spans), now=now + SLOT_LEAD,
                              config=config)
        if slot is None:
            return no("no_free_slot")
        start = slot[0]
    if not isinstance(start, datetime) or start.tzinfo is None or start.utcoffset() is None:
        return no("malformed:start")
    if not _real_wall_time(start):
        return no("nonexistent_local_time")
    new_start = start.astimezone(timezone.utc)
    new_end = new_start + duration                       # real elapsed time: exact across DST
    if new_start <= now:
        return no("past_time")
    if to_local(new_start).date() != today or to_local(new_end - timedelta(microseconds=1)).date() != today:
        return no("not_today")
    if dl is not None and to_local(new_end - timedelta(microseconds=1)).date().isoformat() > dl:
        return no("past_deadline")
    if any(new_start < e and new_end > s for s, e in spans):
        return no("slot_busy")
    sources = _sources(record, extra=("dayplan",))
    try:
        doc = calq.build(calq.MOVE, [{"block_id": block["block_id"], "start": new_start, "end": new_end}],
                         calendar_id=calendar_id, origin_lane=block["lane"], now=now, seq=0,
                         evidence_sources=list(sources))
    except calq.RequestError:
        return no("malformed:request")
    pre = {"block_id": block["block_id"], "block_start": _iso(b_start), "block_end": _iso(b_end),
           "day": today.isoformat(), "deadline_state": state, "deadline": dl,
           "seen": record.get("fp") if isinstance(record, dict) else None}
    return _make(KIND_BLOCK, ref, block["lane"], doc["params"], pre, sources, now)


def bundle(options) -> dict | Refusal:
    """One numbered choice of several exact options; one task appears at most once (never moved AND re-dated)."""
    options = list(options)
    if not options:
        return Refusal("empty")
    if any(not isinstance(o, Option) for o in options):
        return Refusal("refused_option")
    refs = [o.ref for o in options]
    if len(set(refs)) != len(refs):
        dup = next(r for r in refs if refs.count(r) > 1)
        return Refusal("same_ref_twice", dup)
    return {"v": V, "option_ids": [o.option_id for o in options],
            "choice_sha256": authority.params_sha256([o.params_sha256 for o in options])}


# ---------- persistence ----------

def load_option(doc) -> Option:
    """Re-load a persisted option; raises :class:`ProposalError` (``schema:*`` / ``tampered``) unless every frozen
    field still hashes to its ``option_id`` and ``params_sha256``."""
    if not isinstance(doc, dict) or set(doc) != OPTION_KEYS:
        raise ProposalError("schema:keys")
    if doc["v"] != V or doc["kind"] not in ACTIONS or doc["action_type"] != ACTIONS[doc["kind"]]:
        raise ProposalError("schema:kind")
    if not isinstance(doc["params"], dict) or not isinstance(doc["precondition"], dict) or \
            not isinstance(doc["evidence_sources"], list):
        raise ProposalError("schema:types")
    for k in ("option_id", "ref", "origin_lane", "params_sha256", "taint", "created_at", "expires_at"):
        if not isinstance(doc[k], str):
            raise ProposalError("schema:types")
    try:
        sha = authority.params_sha256(doc["params"])
        fields = {k: doc[k] for k in OPTION_KEYS - {"option_id", "params"}}
        oid = _option_id(fields)
        pre_json, params_json = _canon(doc["precondition"]), _canon(doc["params"])
    except (TypeError, ValueError) as exc:
        raise ProposalError("schema:types") from exc
    cleaned = authority.clean_sources(doc["evidence_sources"])
    if (sha != doc["params_sha256"] or oid != doc["option_id"] or cleaned != doc["evidence_sources"] or
            doc["taint"] != authority.taint_of(cleaned)):
        raise ProposalError("tampered")
    if _instant(doc["created_at"]) is None or _instant(doc["expires_at"]) is None:
        raise ProposalError("schema:times")
    return Option(v=V, option_id=oid, kind=doc["kind"], action_type=doc["action_type"], ref=doc["ref"],
                  origin_lane=doc["origin_lane"], params_json=params_json, params_sha256=sha,
                  precondition_json=pre_json, evidence_sources=tuple(cleaned), taint=doc["taint"],
                  created_at=doc["created_at"], expires_at=doc["expires_at"])


# ---------- consent ----------

def _window(option: Option, now: datetime) -> str | None:
    if now >= _instant(option.expires_at):
        return "expired"
    if now < _instant(option.created_at) - CLOCK_SKEW:
        return "not_yet"
    return None


def check_current(option: Option, *, now: datetime, current: dict | None = None, current_block: dict | None = None,
                  source_ok: bool = True, used=()) -> str:
    """``"ok"`` only when the option is unused, unexpired and its precondition still holds against fresh data
    (``current`` = the task's record from a source that reported ok; ``current_block`` for a block move)."""
    now = _aware(now)
    if option.option_id in set(used):
        return "replayed"
    early = _window(option, now)
    if early:
        return early
    if not source_ok:
        return "source_unavailable"
    if not isinstance(current, dict):
        return "task_gone"
    pre = option.precondition
    try:
        dl_now = deadline_of(current)
    except ProposalError:
        return "deadline_changed"
    if option.kind == KIND_DATE:
        if (current.get("ref") != option.ref or current.get("fp") != pre["seen"] or current.get("due") != pre["due"]
                or current.get("due_has_time") is not False or current.get("recurring") is not False):
            return "drift"
        if dl_now != (pre["deadline_state"], pre["deadline"]):
            return "deadline_changed"
        return "ok"
    if not isinstance(current_block, dict):
        return "block_gone"
    if current_block.get("block_id") != pre["block_id"] or current_block.get("ref") != option.ref:
        return "block_changed"
    if current_block.get("state") != "on":
        return "block_closed"
    if (_instant(current_block.get("start")) != _instant(pre["block_start"]) or
            _instant(current_block.get("end")) != _instant(pre["block_end"])):
        return "block_changed"
    if dl_now != (pre["deadline_state"], pre["deadline"]):
        return "deadline_changed"
    if _instant(option.params["blocks"][0]["start"]) <= now:
        return "slot_passed"
    return "ok"


def request_id_of(option: Option) -> str:
    """Deterministic hands request id: a replayed consent re-uses it, so the executor answers its stored result."""
    return "rs-" + option.option_id[1:]


def to_request(option: Option, *, now: datetime, seq: int = 0) -> dict:
    """The one executor request for ``option``; raises :class:`ProposalError` unless it hashes exactly as offered."""
    now = _aware(now)
    early = _window(option, now)
    if early:
        raise ProposalError(early)
    try:
        if option.kind == KIND_DATE:
            doc = protocol.build_request(option.action_type, option.params["tasks"], request_id=request_id_of(option),
                                         why_ref=f"reschedule:{option.option_id}", origin_lane=option.origin_lane,
                                         level=LEVEL, now=now, evidence_sources=list(option.evidence_sources))
        else:
            p = option.params
            doc = calq.build(option.action_type, p["blocks"], calendar_id=p["calendar_id"],
                             origin_lane=option.origin_lane, now=now, seq=seq,
                             evidence_sources=list(option.evidence_sources))
    except (protocol.ProtocolError, calq.RequestError) as exc:
        raise ProposalError(f"request:{getattr(exc, 'code', None) or exc}") from exc
    if not matches_request(option, doc):
        raise ProposalError("params_mismatch")
    return doc


def matches_request(option: Option, doc) -> bool:
    """True when ``doc`` is exactly this option's action, params hash and provenance."""
    if not isinstance(doc, dict):
        return False
    try:
        sha = authority.params_sha256(doc.get("params"))
    except (TypeError, ValueError):
        return False
    return (doc.get("action_type") == option.action_type and sha == option.params_sha256 and
            doc.get("evidence_sources") == list(option.evidence_sources) and doc.get("taint") == option.taint and
            doc.get("origin_lane") == option.origin_lane)


# ---------- outcome ----------

def verify(option: Option, *, request: dict, response: dict | None, readback: dict | None,
           readback_ok: bool = True) -> Verdict:
    """``verified`` only for executed + an ok read-back showing exactly the proposed value. A mismatch anywhere is
    ``failed``; no response is ``pending``; an executed claim without an ok read-back is ``unverified``."""
    if not matches_request(option, request):
        return Verdict("failed", "request_mismatch")
    if response is None:
        return Verdict("pending", "no_response")
    if not isinstance(response, dict) or response.get("request_id") != request.get("request_id"):
        return Verdict("failed", "response_mismatch")
    if response.get("status") != "executed" or response.get("ok") is not True:
        return Verdict("failed", f"{response.get('status')}:{response.get('code')}")
    if not readback_ok:
        return Verdict("unverified", "readback_unavailable")
    if not isinstance(readback, dict):
        return Verdict("unverified", "readback_missing")
    if option.kind == KIND_DATE:
        want = option.params["tasks"][0]["due_date"]
        if (readback.get("ref") != option.ref or readback.get("due") != want or
                readback.get("due_has_time") is not False or readback.get("recurring") is not False):
            return Verdict("failed", "readback_mismatch")
        try:
            state, dl = deadline_of(readback)
        except ProposalError:
            return Verdict("unverified", "deadline_unknown")
        if state == "unknown":
            return Verdict("unverified", "deadline_unknown")
        if dl is not None and want > dl:
            return Verdict("failed", "deadline_crossed")
        return Verdict("verified", "ok")
    blk = option.params["blocks"][0]
    if (readback.get("block_id") != blk["block_id"] or readback.get("state") != "on" or
            _instant(readback.get("start")) != _instant(blk["start"]) or
            _instant(readback.get("end")) != _instant(blk["end"])):
        return Verdict("failed", "readback_mismatch")
    return Verdict("verified", "ok")
