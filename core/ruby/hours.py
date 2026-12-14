"""Ruby's day shape in one place (Controls v4, review P0.1) and the v4 ``hours`` model (P1.1 / P1.4).

Part 1 — the LEGACY day shape. Every number below used to be a literal in its own module (bands, cron grid, support
quiet, Max bounds, follow-up ticks, Day Driver quiet and planning window, reset offers, rhythm band and slots, digest
window, dream window bounds, stop-for-today, scan times). The values are unchanged; the modules import them from here
(``tests/test_hours_literals.py`` keeps it that way). They are what Ruby does for settings files of schema v1-v3 and
for installs without settings.

Part 2 — the v4 ``hours`` block (``ruby-controls/v4``): one timezone, a ``{start, end}`` or ``"off"`` per weekday,
``evening_from``, extra quiet windows and busy suppression. design decisions (2026-12-04): one end time per day
(Ruby is fully quiet after it) and no fixed minimum overnight quiet (the user's off-hours ARE the quiet period).
Two independent enforcements read it: :func:`is_open` (the tick gate, wall-clock comparison) and
:func:`floor_allows` (the send boundary, separately written, fails closed). Neither imports the other.
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import clock as _rclock     # ``_clock`` is taken: it is the HH:MM parser below

# ---------------------------------------------------------------- part 1: legacy day shape (values unchanged)
LEGACY_TZ = _rclock.RUNTIME_TZ          # Ruby's resolved runtime clock (``ruby.clock``); never a second literal here
CRON_TICK_LEGACY = "*/30 8-22 * * *"          # installed tick grid before v4 (fires 08:00-22:30)
WEEKDAY_BAND = (time(8, 0), time(19, 0))
EVENING_BAND = (time(19, 0), time(23, 0))
WEEKEND_BAND = (time(9, 0), time(19, 0))
MAX_QUIET_START = "22:00"                      # a v2 boost / v3 schedule never runs past this
SUPPORT_QUIET = ("22:30", "08:00")             # support kinds quiet window (v1-v3)
MAX_ALLOWED = ("08:00", "22:00")               # v3 support_schedule bounds
FOLLOWUP_TICKS = (time(8, 0), time(22, 0))     # support-eligible ticks
DAYPLAN_QUIET = ("22:30", "08:00")             # Day Driver default quiet
DAYPLAN_QUIET_LIMITS = (("quiet_start", "18:00", "22:30"), ("quiet_end", "08:00", "12:00"))   # may only widen
PLACER_WEEKDAY = (time(8, 0), time(18, 0))     # Day Driver planning window
PLACER_WEEKEND = (time(9, 0), time(14, 0))
RESET_DAY_END = time(18, 0)
RESET_WINDOW = (time(8, 0), time(17, 0))
RHYTHM_BAND_START = {"weekday": time(8, 0), "weekend": time(9, 0)}
RHYTHM_BAND_END = time(19, 0)
RHYTHM_SLOTS = {"brief": {"weekday": "08:00", "weekend": "09:00"},
                "midday": {"weekday": "11:30", "weekend": "11:30"},
                "wrap": {"weekday": "14:30", "weekend": None}}
DIGEST_BAND = (time(19, 0), time(23, 0))
DIGEST_TIME = "21:00"
DREAM_WINDOW = {"start": "23:30", "end": "07:00"}
DREAM_OPEN_BOUNDS = (time(22, 0), time(23, 59))
DREAM_CLOSE_LATEST = time(8, 0)
STOP_TODAY_END = time(4, 0)
DREAM_EVENING = (time(18, 0), time(22, 0))     # dream connect: what counts as an evening slot
NOON = time(12, 0)
END_OF_DAY = time(23, 59, 59, 999999)          # a band ending at 24:00                             # dream: a fire before noon belongs to the previous night
SCAN_TIMES = ("09:00", "18:00")
# Legacy hours as a v4-shaped block (internal only; the cron grid 08:00-22:30 = open [08:00, 23:00) every day).
LEGACY_OPEN = ("08:00", "23:00")

# ---------------------------------------------------------------- part 2: v4 hours
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
WEEKDAY_KEYS, WEEKEND_KEYS = DAYS[:5], DAYS[5:]
STEP_MIN = 30                       # hours sit on the 30-minute tick grid
MIN_OPEN_MIN = 30
MAX_QUIET_EXTRA = 8
RUNTIME_TZ = LEGACY_TZ              # Ruby's runtime clock (``ruby.clock``: RUBY_TZ, then clock.json, then the default)
CRON_TICK_V4 = "*/30 * * * *"       # P1.4: full-day grid, gated in code (early exit + send floor)
CRON_HANDS_V4 = "* * * * *"
CRON_DIGEST_V4 = "*/30 * * * *"
HOURS_KEYS = {"timezone", "days", "evening_from", "quiet_extra", "busy_suppression"}
DEFAULT = {"timezone": RUNTIME_TZ,
           "days": {d: {"start": "08:00" if d in WEEKDAY_KEYS else "09:00", "end": "22:30"} for d in DAYS},
           "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}
_HHMM = re.compile(r"([01][0-9]|2[0-3]):([0-5][0-9])")


class HoursError(ValueError):
    def __init__(self, code: str = "invalid:hours"):
        super().__init__(code)
        self.code = code


def mins(hhmm: str) -> int:
    """``HH:MM`` (or ``24:00``) -> minutes after local midnight."""
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def hhmm(m: int) -> str:
    return f"{m // 60:02d}:{m % 60:02d}"


def _clock(v, *, end: bool = False) -> int:
    if not isinstance(v, str) or not (_HHMM.fullmatch(v) or (end and v == "24:00")):
        raise HoursError()
    m = mins(v)
    if m % STEP_MIN:
        raise HoursError()
    return m


def zone(name) -> ZoneInfo:
    """A validated ``ZoneInfo``; ``invalid:hours_timezone`` for anything that is not a known IANA zone. The rule
    itself lives in :func:`ruby.clock.zone` — one validator, two codes (``invalid:clock_timezone`` at the clock)."""
    try:
        return _rclock.zone(name)
    except _rclock.ClockError:
        raise HoursError("invalid:hours_timezone") from None


def validate(h, *, runtime_tz: str | None = RUNTIME_TZ) -> dict:
    """Strict ``hours`` block -> normalized copy, or :class:`HoursError`. ``runtime_tz=None`` (tests / DST matrix)
    accepts any IANA zone; the runtime accepts only its own resolved clock zone, so a settings file written under a
    different zone is still refused and the owner has to re-save it here."""
    if not isinstance(h, dict) or set(h) != HOURS_KEYS:
        raise HoursError()
    zone(h["timezone"])
    if runtime_tz is not None and h["timezone"] != runtime_tz:
        raise HoursError("invalid:hours_timezone")
    days = h["days"]
    if not isinstance(days, dict) or set(days) != set(DAYS):
        raise HoursError()
    out_days = {}
    for d in DAYS:
        v = days[d]
        if v == "off":
            out_days[d] = "off"
            continue
        if not isinstance(v, dict) or set(v) != {"start", "end"}:
            raise HoursError()
        s, e = _clock(v["start"]), _clock(v["end"], end=True)
        if e - s < MIN_OPEN_MIN:
            raise HoursError()
        out_days[d] = {"start": v["start"], "end": v["end"]}
    _clock(h["evening_from"])
    qx = h["quiet_extra"]
    if not isinstance(qx, list) or len(qx) > MAX_QUIET_EXTRA:
        raise HoursError()
    out_q = []
    for w in qx:
        if not isinstance(w, dict) or set(w) != {"days", "start", "end"}:
            raise HoursError()
        ds = w["days"]
        if not isinstance(ds, list) or not ds or len(set(ds)) != len(ds) or any(x not in DAYS for x in ds):
            raise HoursError()
        if _clock(w["start"]) == _clock(w["end"]):
            raise HoursError()
        out_q.append({"days": [d for d in DAYS if d in ds], "start": w["start"], "end": w["end"]})
    if type(h["busy_suppression"]) is not bool:
        raise HoursError()
    return {"timezone": h["timezone"], "days": out_days, "evening_from": h["evening_from"], "quiet_extra": out_q,
            "busy_suppression": h["busy_suppression"]}


def day_key(d: date) -> str:
    return DAYS[d.weekday()]


def day_window(h: dict, d: date) -> tuple[int, int] | None:
    """(start, end) minutes of local date ``d``, or ``None`` for an off day."""
    v = h["days"][day_key(d)]
    return None if v == "off" else (mins(v["start"]), mins(v["end"]))


def local(h: dict, now: datetime) -> datetime:
    return now.astimezone(ZoneInfo(h["timezone"]))


def is_open(h: dict, now: datetime) -> bool:
    """TICK GATE: is ``now`` inside the day's hours (wall clock in the hours zone)? A spring-forward start that does
    not exist opens at the next existing minute; a repeated fall-back hour is open both times (slot keys de-dup)."""
    loc = local(h, now)
    w = day_window(h, loc.date())
    t = loc.hour * 60 + loc.minute
    return w is not None and w[0] <= t < w[1]


def floor_allows(h, now, off_rules=()) -> bool:
    """SEND FLOOR (``caps.global_claim`` via ``controls.send_block``): written independently of :func:`is_open` so
    one broken gate cannot open the other. Converts the UTC instant itself, re-parses the day's strings and fails
    CLOSED on anything unexpected (missing block, bad zone, bad value)."""
    try:
        u = now.astimezone(timezone.utc)
        tz = ZoneInfo(h["timezone"])
        wall = tz.fromutc(u.replace(tzinfo=tz))
        spec = h["days"][("mon", "tue", "wed", "thu", "fri", "sat", "sun")[wall.weekday()]]
        if not isinstance(spec, dict):
            return False
        sh, sm = (int(x) for x in spec["start"].split(":"))
        eh, em = (int(x) for x in spec["end"].split(":"))
        cur = wall.hour * 60 + wall.minute
        if not sh * 60 + sm <= cur < eh * 60 + em:
            return False
        dk = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")[wall.weekday()]
        for r in off_rules:            # an hour stepped down to Off in the strip is quiet like off-hours
            rs = [int(x) for x in r["start"].split(":")]
            re_ = [int(x) for x in r["end"].split(":")]
            if dk in r["days"] and rs[0] * 60 + rs[1] <= cur < re_[0] * 60 + re_[1]:
                return False
        return True
    except Exception:  # noqa: BLE001 — the floor fails closed
        return False


def in_quiet_extra(h: dict, now: datetime) -> bool:
    """Extra do-not-disturb windows (v4 home of v1-v3 DND): a window belongs to the local day it starts in."""
    loc = local(h, now)
    t = loc.hour * 60 + loc.minute
    today, yday = day_key(loc.date()), day_key(loc.date() - timedelta(days=1))
    for w in h.get("quiet_extra") or ():
        s, e = mins(w["start"]), mins(w["end"])
        if s < e and today in w["days"] and s <= t < e:
            return True
        if s > e and ((today in w["days"] and t >= s) or (yday in w["days"] and t < e)):
            return True
    return False


def instant(tz_name: str, d: date, m: int) -> datetime:
    """Aware instant of wall minute ``m`` (0..1440) on local date ``d``; a non-existent (spring-forward) wall time
    maps to the first existing minute after it; an ambiguous one to its first occurrence."""
    tz = ZoneInfo(tz_name)
    if m >= 1440:
        return instant(tz_name, d + timedelta(days=1), m - 1440)
    want = datetime(d.year, d.month, d.day, m // 60, m % 60)
    t = want.replace(tzinfo=tz).astimezone(timezone.utc)
    if t.astimezone(tz).replace(tzinfo=None) == want:
        return t.astimezone(tz)
    c = t - timedelta(hours=3)
    while c.astimezone(tz).replace(tzinfo=None) < want:
        c += timedelta(minutes=1)
    return c.astimezone(tz)


def window_instants(h: dict, d: date) -> tuple[datetime, datetime] | None:
    w = day_window(h, d)
    if w is None:
        return None
    return instant(h["timezone"], d, w[0]), instant(h["timezone"], d, w[1])


def today_end(h: dict, now: datetime) -> datetime | None:
    w = window_instants(h, local(h, now).date())
    return None if w is None else w[1]


def next_start(h: dict, now: datetime, *, next_day: bool = False) -> datetime | None:
    """The next start of hours strictly after ``now`` (``next_day``: on a later local date — stop-for-today)."""
    d0 = local(h, now).date()
    for k in range(0, 8):
        d = d0 + timedelta(days=k)
        if next_day and k == 0:
            continue
        w = window_instants(h, d)
        if w and w[0] > now:
            return w[0]
    return None


def gap(h: dict, now: datetime) -> tuple[datetime, datetime] | None:
    """The off-hours gap containing ``now`` (or the one after today's end when ``now`` is inside hours): from the
    previous end to the next start. ``None`` when no start exists within a week."""
    loc = local(h, now)
    if is_open(h, now):
        end = today_end(h, now)
        nxt = next_start(h, end - timedelta(minutes=1) if end else now)
        return (end, nxt) if end and nxt else None
    nxt = next_start(h, now)
    prev_end = None
    for k in range(0, 8):
        w = window_instants(h, loc.date() - timedelta(days=k))
        if w and w[1] <= now:
            prev_end = w[1]
            break
    return (prev_end, nxt) if prev_end and nxt else None


def legacy_hours(busy: bool = False) -> dict:
    """v1-v3 files as an hours block: every day [08:00, 23:00) on Ruby's clock (= the installed cron grid)."""
    return {"timezone": LEGACY_TZ, "days": {d: {"start": LEGACY_OPEN[0], "end": LEGACY_OPEN[1]} for d in DAYS},
            "evening_from": "19:00", "quiet_extra": [], "busy_suppression": busy}


def bands_for(h: dict, d: date):
    """v4 bands of local date ``d`` derived from hours: weekday / weekend band ``[start, evening_from)`` and the
    evening band ``[max(start, evening_from), end)``. Returns ``(name, start_min, end_min)`` tuples."""
    w = day_window(h, d)
    if w is None:
        return ()
    s, e = w
    ev = mins(h["evening_from"])
    day_name = "weekend" if d.weekday() >= 5 else "weekday"
    out = []
    if s < min(ev, e):
        out.append((day_name, s, min(ev, e)))
    if max(s, ev) < e:
        out.append(("evening", max(s, ev), e))
    return tuple(out)
