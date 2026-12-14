"""S18 Max support (FR01 / FR08): the temporary, bounded higher support budget. Pure policy, no I/O.

Contract: ``docs/design/controls-contract-v2.md`` (``ruby-controls/v2``; v1 stays frozen). The numbers below are a
**staged recommendation**: nothing is live until a human previews and commits a boost in Ruby Controls.

- A saved support level never raises caps (``close`` stays exactly the installed 12 / 6 / 3). Only an explicit,
  previewed and digest-bound ``support_boost = {level: "max", set_at, expires_at}`` does, for 15 min - 8 h, inside one
  local day and never past :data:`QUIET_START` (22:00 local). Expiry is evaluated against the clock; a STOP after
  ``set_at`` voids it for good; any HOLD suspends it; a v1 save drops it. Every one of these only lowers caps.
- While active: counted texts :data:`NUDGES` (16 weekday / 8 weekend / 4 per rolling hour, 20 min gap between
  unsolicited texts). :data:`HARD_CEILING` (18 / 9 / 4 / >= 20 min) is asserted at import (over every saved level and the
  installed S17 budget) and applied as a ``min`` to the boost at runtime, so no level and no boost can exceed it.
- Daily Max hours (``ruby-controls/v3``, design decision 2026-12-04): an explicit, previewed and digest-bound
  ``support_schedule = {level: "max", start: "HH:MM", end: "HH:MM"}`` turns the same Max budget on every local day
  between ``start`` and ``end`` (Ruby's runtime clock wall clock, DST-safe). It must sit inside
  :data:`SCHEDULE_ALLOWED` (08:00-22:00): it never reaches quiet hours. Same caps as a boost, no permission change;
  HOLD suspends it, an active override supersedes it, a STOP voids it for the rest of that local day.
- One aggregate budget: unsolicited texts (interrupt offers, Day Driver pings, rhythm, digest items, ``reset``),
  agreed ``checkin`` texts and ``conversation`` replies are all counted rows in ``send_ledger`` on every channel.
  Agreed kinds skip only the unsolicited gap; they keep the day / hour caps, their own :data:`KIND_LIMITS`, DND, busy,
  quiet hours and HOLD. ``conversation`` is allowed only <= 20 min after the user's bound reply.
- Never changed by support intensity: check cadence, quiet hours, bands, DND, busy suppression, HOLD / STOP,
  grants, executor / action levels, sources, taint / privacy policy and command authorization (:data:`UNCHANGED`).
  R6: the interrupt day cap and spacing now follow the Controls level in force (``caps.offer_limits``); the legacy
  ramp (``caps.RAMP_CAPS`` / ``MIN_SPACING``) is only the fallback without Controls settings.
"""
from __future__ import annotations

import re
from datetime import datetime, time, timedelta

from .schedule import to_local, to_utc
from . import clock as _clock
from . import hours as _h

SCHEMA = "ruby-support-budget/v1"
BEHAVIOR_SCHEMA = "ruby-controls-behavior/v1"
LEVEL = "max"
MIN_DURATION, MAX_DURATION = timedelta(minutes=15), timedelta(hours=8)
QUIET_START = _h.MAX_QUIET_START                         # a boost never runs past this local wall time
START_SKEW = timedelta(minutes=2)             # set_at may be at most this far in the future at save time
NUDGES = {"weekday": 16, "weekend": 8, "hour": 4, "gap_min": 20}
HARD_CEILING = {"weekday": 18, "weekend": 9, "per_hour": 4, "min_gap_min": 20}
DAYPLAN = {"weekday": 14, "weekend": 6, "per_hour": 3, "min_spacing_min": 20}
KIND_LIMITS = {"reset": {"day": 2, "min_gap_min": 180}, "checkin": {"day": 4},
               "conversation": {"day": 8, "hour": 3, "window_min": 20}}
SUPPORT_KINDS = ("reset", "checkin", "conversation")
AGREED_KINDS = ("checkin", "conversation")    # requested / agreed by the user: exempt from the unsolicited gap only
SUPPORT_QUIET = _h.SUPPORT_QUIET            # support kinds never go out in this local window (Day Driver quiet)
CHANNELS = ("telegram", "imessage")
STATES = ("none", "active", "expired", "held", "stopped", "superseded")
# ---- daily Max hours (support_schedule, ruby-controls/v3) ----
# design decision 2026-12-04: Max support hours are set once in Ruby Controls as a daily schedule that
# repeats every local day (his: 08:00-22:00), and quiet hours are kept (no Max messages 22:00-08:00). The 8 h and
# "must start now" limits above stay for the one-off ``support_boost``; the schedule path is bounded instead by
# SCHEDULE_ALLOWED (never outside 08:00-22:00 local), start < end, at least MIN_DURATION long.
SCHEDULE_ALLOWED = (_h.MAX_ALLOWED[0], QUIET_START)       # earliest start / latest end, local wall clock
SCHEDULE_DEFAULT = {"level": LEVEL, "start": _h.MAX_ALLOWED[0], "end": _h.MAX_ALLOWED[1]}
SCHEDULE_STATES = ("none", "active", "off_hours", "held", "stopped", "superseded")
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")
# Frozen: part of the byte-identical v2 / v3 ``describe`` (tests/test_controls_v4_sameness.py). R6 note: the
# interrupt day cap / spacing now follow the Controls level in force (``caps.offer_limits``); this frozen list keeps its
# historical S18 meaning ("a support boost alone does not change them") and is not read by any gate.
UNCHANGED = ("checks", "interrupt_ramp", "interrupt_spacing", "quiet_hours", "bands", "dnd", "busy_suppression",
             "hold", "stop", "grants", "action_levels", "sources", "privacy", "command_authorization")
# R6 r2: what a v4 settings change leaves unchanged. Not the interrupt ramp / spacing: under v4 the Controls level in
# force sets the nudge day cap and gap (``caps.offer_limits``). Used by the v4 preview only (v1-v3 bytes frozen).
UNCHANGED_V4 = tuple(k for k in UNCHANGED if k not in ("interrupt_ramp", "interrupt_spacing"))

# Hard invariants (import time, as controls.py does for the v1 envelope).
assert NUDGES["weekday"] <= HARD_CEILING["weekday"] and NUDGES["weekend"] <= HARD_CEILING["weekend"]
assert NUDGES["hour"] <= HARD_CEILING["per_hour"] and NUDGES["gap_min"] >= HARD_CEILING["min_gap_min"]
assert DAYPLAN["weekday"] <= NUDGES["weekday"] and DAYPLAN["weekend"] <= NUDGES["weekend"]
assert DAYPLAN["per_hour"] <= NUDGES["hour"] and DAYPLAN["min_spacing_min"] >= 20
assert all(v["day"] <= HARD_CEILING["weekday"] for v in KIND_LIMITS.values())
assert KIND_LIMITS["conversation"]["hour"] <= HARD_CEILING["per_hour"]
# One-off boost only: at most 8 h, at least 15 min. The daily schedule (``support_schedule``) is deliberately NOT bound
# by MAX_DURATION (the 2026-12-04 design decision: 08:00-22:00 every day = 14 h); its bound is SCHEDULE_ALLOWED, which
# must stay inside the end of SUPPORT_QUIET (08:00) and QUIET_START (22:00) so it can never reach quiet hours.
assert MAX_DURATION <= timedelta(hours=8) and MIN_DURATION >= timedelta(minutes=15)
assert SCHEDULE_ALLOWED[0] >= SUPPORT_QUIET[1] and SCHEDULE_ALLOWED[1] <= QUIET_START <= SUPPORT_QUIET[0]
assert SCHEDULE_ALLOWED[0] <= SCHEDULE_DEFAULT["start"] < SCHEDULE_DEFAULT["end"] <= SCHEDULE_ALLOWED[1]


class BudgetError(ValueError):
    def __init__(self, code: str = "invalid:support_boost"):
        super().__init__(code)
        self.code = code


def _hm(s: str) -> time:
    h, m = s.split(":")
    return time(int(h), int(m))


def _ts(v) -> datetime:
    if not isinstance(v, str) or len(v) > 40:
        raise BudgetError()
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        raise BudgetError() from None
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise BudgetError()
    return dt


def validate(boost) -> dict | None:
    """Normalized ``support_boost`` or ``None``; raises :class:`BudgetError` (``invalid:support_boost``)."""
    if boost is None:
        return None
    if not isinstance(boost, dict) or set(boost) != {"level", "set_at", "expires_at"} or boost["level"] != LEVEL:
        raise BudgetError()
    s_at, e_at = _ts(boost["set_at"]), _ts(boost["expires_at"])
    if not (MIN_DURATION <= to_utc(e_at) - to_utc(s_at) <= MAX_DURATION):
        raise BudgetError()
    ls, le = to_local(s_at), to_local(e_at)
    if ls.date() != le.date() or le.time().replace(tzinfo=None) > _hm(QUIET_START):
        raise BudgetError()          # one local day, never past 22:00 (no quiet-hour reach, no overnight boost)
    return {"level": LEVEL, "set_at": boost["set_at"], "expires_at": boost["expires_at"]}


def check_save(boost: dict | None, now: datetime) -> None:
    """Clock rules at commit: not set in the future, not already over, at most 8 h from now."""
    if boost is None:
        return
    s_at, e_at = to_utc(_ts(boost["set_at"])), to_utc(_ts(boost["expires_at"]))
    n = to_utc(now)
    if s_at > n + START_SKEW or e_at <= n or e_at - n > MAX_DURATION:
        raise BudgetError()


def state(boost: dict | None, now: datetime, *, held: bool, stopped_at: datetime | None,
          override_active: bool) -> str:
    """One of :data:`STATES`. Only ``active`` raises caps."""
    if boost is None:
        return "none"
    s_at, e_at = to_utc(_ts(boost["set_at"])), to_utc(_ts(boost["expires_at"]))
    if stopped_at is not None and to_utc(stopped_at) >= s_at:
        return "stopped"
    if to_utc(now) >= e_at:
        return "expired"
    if held:
        return "held"
    if override_active:
        return "superseded"
    return "active"


def restored_at(boost: dict | None, st: str, stopped_at: datetime | None) -> str | None:
    if boost is None:
        return None
    if st == "expired":
        return boost["expires_at"]
    if st == "stopped" and stopped_at is not None:
        return stopped_at.isoformat(timespec="seconds")
    return None


# ---------- daily Max hours (support_schedule) ----------

def _mins(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def validate_schedule(sched) -> dict | None:
    """Normalized ``support_schedule`` or ``None``; raises :class:`BudgetError` (``invalid:support_schedule``) for
    an unknown shape, start >= end, shorter than :data:`MIN_DURATION`, or any part outside :data:`SCHEDULE_ALLOWED`
    (quiet hours are refused, never silently clamped)."""
    if sched is None:
        return None
    code = "invalid:support_schedule"
    if not isinstance(sched, dict) or set(sched) != {"level", "start", "end"} or sched["level"] != LEVEL:
        raise BudgetError(code)
    s, e = sched["start"], sched["end"]
    if not (isinstance(s, str) and isinstance(e, str) and _HHMM.fullmatch(s) and _HHMM.fullmatch(e)):
        raise BudgetError(code)
    if _mins(s) < _mins(SCHEDULE_ALLOWED[0]) or _mins(e) > _mins(SCHEDULE_ALLOWED[1]):
        raise BudgetError(code)                      # would reach quiet hours (22:00-08:00)
    if _mins(e) - _mins(s) < MIN_DURATION.total_seconds() // 60:
        raise BudgetError(code)                      # start >= end, or shorter than 15 min
    return {"level": LEVEL, "start": s, "end": e}


def _at(day, hhmm: str) -> datetime:
    """The aware instant at local wall time ``hhmm`` on local date ``day`` (Ruby's runtime clock; 08:00-22:00 never
    falls in a DST gap or fold there, transitions are at 00:00-03:00)."""
    from .schedule import TZ
    h, m = hhmm.split(":")
    return datetime(day.year, day.month, day.day, int(h), int(m), tzinfo=TZ)


def schedule_window(sched: dict, now: datetime) -> tuple[datetime, datetime]:
    """Today's (local date of ``now``) window [start, end) as aware local datetimes."""
    day = to_local(now).date()
    return _at(day, sched["start"]), _at(day, sched["end"])


def schedule_next_start(sched: dict, now: datetime) -> datetime:
    """The next window start strictly after ``now`` (today's if still ahead, else tomorrow's)."""
    s, _ = schedule_window(sched, now)
    if to_utc(now) < to_utc(s):
        return s
    return _at(to_local(now).date() + timedelta(days=1), sched["start"])


def schedule_state(sched: dict | None, now: datetime, *, held: bool, stopped_at: datetime | None,
                   override_active: bool) -> str:
    """One of :data:`SCHEDULE_STATES`; only ``active`` raises caps. Order: outside today's window -> ``off_hours``; a
    STOP on this local day -> ``stopped`` (until the next local day); HOLD -> ``held``; override -> ``superseded``."""
    if sched is None:
        return "none"
    s, e = schedule_window(sched, now)
    n = to_utc(now)
    if not (to_utc(s) <= n < to_utc(e)):
        return "off_hours"
    if stopped_at is not None and to_local(stopped_at).date() == to_local(now).date():
        return "stopped"
    if held:
        return "held"
    if override_active:
        return "superseded"
    return "active"


def schedule_view(sched: dict | None, st: str, now: datetime) -> dict | None:
    """Status / preview view: whether Max is on now, until when, and the next window start."""
    if sched is None:
        return None
    s, e = schedule_window(sched, now)
    iso = lambda d: d.isoformat(timespec="seconds")  # noqa: E731
    return {"saved": dict(sched), "state": st, "active_now": st == "active",
            "until": iso(e) if st == "active" else None,
            "today": {"start": iso(s), "end": iso(e)},
            "next_start": iso(schedule_next_start(sched, now)),
            "timezone": _clock.RUNTIME_TZ, "repeats": "daily"}


def preview_schedule(sched: dict | None, now: datetime, *, base_level: str, base_nudges: dict) -> dict | None:
    if sched is None:
        return None
    st = "active" if schedule_state(sched, now, held=False, stopped_at=None, override_active=False) == "active" \
        else "off_hours"
    return {"level": LEVEL, "start": sched["start"], "end": sched["end"], "repeats": "daily",
            "nudges": dict(NUDGES), "dayplan": dict(DAYPLAN), "kind_limits": KIND_LIMITS,
            "restores_to": {"nudges_level": base_level, "nudges": dict(base_nudges)},
            "window": schedule_view(sched, st, now), "allowed": list(SCHEDULE_ALLOWED),
            "hard_ceiling": dict(HARD_CEILING), "permissions_change": False, "quiet_override": False,
            "checks_change": False, "unchanged": list(UNCHANGED)}


def clamp(n: dict) -> dict:
    return {"weekday": min(n["weekday"], HARD_CEILING["weekday"]), "weekend": min(n["weekend"],
                                                                               HARD_CEILING["weekend"]),
            "hour": min(n["hour"], HARD_CEILING["per_hour"]), "gap_min": max(n["gap_min"],
                                                                             HARD_CEILING["min_gap_min"])}


def dayplan_caps(caps: dict, active: bool) -> dict:
    """Day Driver ping caps under an active boost: only keys still at the installed default are raised (to
    :data:`DAYPLAN`); a cap the owner tightened stays tightened; quiet hours never move."""
    from .dayplan.cadence import DEFAULT_CAPS
    out = dict(caps)
    if not active:
        return out
    for k, v in DAYPLAN.items():
        if k == "min_spacing_min":
            continue                                   # spacing is never loosened
        if out.get(k) == DEFAULT_CAPS[k]:
            out[k] = v
    return out


OWNER_UNREADABLE = "unreadable"              # the user's quiet window could not be read: everything is quiet


def in_support_quiet(now: datetime, owner=None) -> bool:
    """Support kinds are quiet in the UNION of :data:`SUPPORT_QUIET` and the user's configured Day Driver quiet
    window ``owner`` (``(start, end)`` ``HH:MM``; ``None`` = none given; :data:`OWNER_UNREADABLE` = fail closed).
    No support level or boost ever narrows either window (S18 repair r1)."""
    wall = to_local(now).time().replace(tzinfo=None)
    qs, qe = _hm(SUPPORT_QUIET[0]), _hm(SUPPORT_QUIET[1])
    if wall >= qs or wall < qe:
        return True
    if owner is None:
        return False
    if owner == OWNER_UNREADABLE:
        return True
    os_, oe = _hm(owner[0]), _hm(owner[1])
    return (wall >= os_ or wall < oe) if os_ > oe else (os_ <= wall < oe)


def preview(boost: dict | None, *, base_level: str, base_nudges: dict) -> dict | None:
    if boost is None:
        return None
    return {"level": LEVEL, "nudges": dict(NUDGES), "dayplan": dict(DAYPLAN), "kind_limits": KIND_LIMITS,
            "set_at": boost["set_at"], "expires_at": boost["expires_at"],
            "restores_to": {"nudges_level": base_level, "nudges": dict(base_nudges)},
            "hard_ceiling": dict(HARD_CEILING), "permissions_change": False, "quiet_override": False,
            "checks_change": False, "unchanged": list(UNCHANGED)}


def describe() -> dict:
    return {"schema": SCHEMA, "level": LEVEL, "nudges": NUDGES, "dayplan": DAYPLAN, "hard_ceiling": HARD_CEILING,
            "kind_limits": KIND_LIMITS, "support_kinds": list(SUPPORT_KINDS), "agreed_kinds": list(AGREED_KINDS),
            "channels": list(CHANNELS), "duration_minutes": {"min": 15, "max": 8 * 60}, "quiet_start": QUIET_START,
            "support_quiet": list(SUPPORT_QUIET), "states": list(STATES), "unchanged": list(UNCHANGED),
            "recommendation_only": True}


def describe_schedule() -> dict:
    return {"allowed": list(SCHEDULE_ALLOWED), "default": dict(SCHEDULE_DEFAULT), "min_minutes": 15,
            "states": list(SCHEDULE_STATES), "repeats": "daily", "timezone": _clock.RUNTIME_TZ}


# ---------- frozen optional behavior / suppression / next check-in view (ruby-controls-behavior/v1) ----------

_CODE = re.compile(r"[a-z][a-z0-9_:]{0,39}")
NEXT_STATES = ("scheduled", "none", "unknown")
PROMISE_KINDS = ("checkin", "reminder")
PROMISE_STATES = ("agreed", "due", "sent", "deferred")
MAX_ITEMS = 10


def behavior_unknown(code: str | None = None) -> dict:
    out = {"schema": BEHAVIOR_SCHEMA,
           "next_checkin": {"state": "unknown", "at": None, "due_at": None, "kind": None},
           "promises": {"state": "unknown", "open": None, "items": []},
           "suppression": {"state": "unknown", "last": []}}
    if code:
        out["code"] = code
    return out


def _iso(v, *, null: bool) -> str | None:
    if v is None and null:
        return None
    if not isinstance(v, str):
        raise BudgetError("invalid")
    try:
        dt = datetime.fromisoformat(v)
    except ValueError:
        raise BudgetError("invalid") from None
    if dt.tzinfo is None:
        raise BudgetError("invalid")
    return dt.isoformat(timespec="seconds")


def _keys(d, keys) -> dict:
    if not isinstance(d, dict) or set(d) != set(keys):
        raise BudgetError("invalid")
    return d


def _next(raw) -> dict:
    d = _keys(raw, ("state", "at", "due_at", "kind"))
    st = d["state"]
    if st not in NEXT_STATES:
        raise BudgetError("invalid")
    if st == "scheduled":
        if d["kind"] not in PROMISE_KINDS:
            raise BudgetError("invalid")
        return {"state": st, "at": _iso(d["at"], null=False), "due_at": _iso(d["due_at"], null=True),
                "kind": d["kind"]}
    if d["at"] is not None or d["due_at"] is not None or d["kind"] is not None:
        raise BudgetError("invalid")
    return {"state": st, "at": None, "due_at": None, "kind": None}


def _promises(raw) -> dict:
    d = _keys(raw, ("state", "open", "items"))
    if d["state"] != "ok" or type(d["open"]) is not int or not (0 <= d["open"] <= 1000):
        raise BudgetError("invalid")
    items = d["items"]
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise BudgetError("invalid")
    out = []
    for it in items:
        it = _keys(it, ("due_at", "will_send_at", "kind", "state"))
        if it["kind"] not in PROMISE_KINDS or it["state"] not in PROMISE_STATES:
            raise BudgetError("invalid")
        out.append({"due_at": _iso(it["due_at"], null=False), "will_send_at": _iso(it["will_send_at"], null=True),
                    "kind": it["kind"], "state": it["state"]})
    return {"state": "ok", "open": d["open"], "items": out}


def _suppression(raw) -> dict:
    d = _keys(raw, ("state", "last"))
    if d["state"] != "ok" or not isinstance(d["last"], list) or len(d["last"]) > MAX_ITEMS:
        raise BudgetError("invalid")
    out = []
    for it in d["last"]:
        it = _keys(it, ("at", "kind", "reason"))
        if not (isinstance(it["kind"], str) and _CODE.fullmatch(it["kind"]) and isinstance(it["reason"], str)
                and _CODE.fullmatch(it["reason"])):
            raise BudgetError("invalid")     # fixed codes only: never free text (titles, message bodies)
        out.append({"at": _iso(it["at"], null=False), "kind": it["kind"], "reason": it["reason"]})
    return {"state": "ok", "last": out}


def normalize_behavior(raw) -> dict:
    """Provider output -> the frozen view. Absent sections are ``unknown``; an invalid section is ``unknown`` with
    ``code: invalid_provider`` (never partially trusted, never passed through)."""
    out = behavior_unknown()
    if not isinstance(raw, dict) or set(raw) - {"next_checkin", "promises", "suppression"}:
        out["code"] = "invalid_provider"
        return out
    for key, fn in (("next_checkin", _next), ("promises", _promises), ("suppression", _suppression)):
        if key in raw:
            try:
                out[key] = fn(raw[key])
            except BudgetError:
                out["code"] = "invalid_provider"
    return out
