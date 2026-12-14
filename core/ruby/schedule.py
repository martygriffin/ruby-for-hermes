"""Proactivity bands (spec §10) on Ruby's runtime clock (``ruby.clock``; America/New_York unless ``RUBY_TZ`` or
``<data dir>/clock.json`` says otherwise).

Bands are defined on the local wall clock. No band spans the 02:00 DST change (all bands lie
between 08:00 and 23:00), so wall-clock slot math inside a band is unambiguous.

Elapsed-time rules (spacing, lease/GPU-lease expiry, TTL arithmetic) must use real time: Python
subtracts, adds and compares aware datetimes that share a tzinfo by *wall clock*, ignoring
``fold``, which is wrong across DST. Every such computation converts with :func:`to_utc` first.

Cron coverage: the job fires ``*/30 8-22 * * *`` (every 30 minutes, 08:00-22:30 local). That grid
contains every slot start of every band (weekday 30 min from 08:00, evening 60 min from 19:00,
weekend 90 min from 09:00 -> 09:00, 10:30, ... 18:00); code decides whether a fire is due. Weekend
08:00/08:30 fires record ``gated_off_band``. Overnight has no fires at all.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from . import clock as _clock
from . import hours as _h

TZ_NAME = _clock.RUNTIME_TZ          # Ruby's resolved runtime clock (``ruby.clock``), not a second literal
TZ = _clock.ZONE
CRON_SCHEDULE = _h.CRON_TICK_V4             # v4 full-day grid; the hours gate decides (was _h.CRON_TICK_LEGACY)

WEEKDAYS = frozenset(range(0, 5))  # Mon-Fri (datetime.weekday)
WEEKEND = frozenset((5, 6))
ALL_DAYS = frozenset(range(7))


@dataclass(frozen=True)
class Band:
    name: str
    days: frozenset
    start: time
    end: time  # exclusive
    interval_min: int
    ceiling: int


BANDS = (
    Band("weekday", WEEKDAYS, *_h.WEEKDAY_BAND, 30, 10),
    Band("evening", ALL_DAYS, *_h.EVENING_BAND, 60, 2),
    Band("weekend", WEEKEND, *_h.WEEKEND_BAND, 90, 5),
)
BAND_NAMES = tuple(b.name for b in BANDS)
# S14.1: work-lane items (business, work) belong to the weekday band only (§10). One definition, used by the prompt's
# profile scoping, the candidate query and the delivery gate.
WEEKDAY_LANES = ("business", "work")
WEEKDAY_BANDS = ("weekday",)


def weekday_lane_ok(band_name: str | None) -> bool:
    """True when work-lane items may be offered in this band."""
    return band_name in WEEKDAY_BANDS


@dataclass(frozen=True)
class Slot:
    band: Band
    index: int
    start: datetime  # aware, local
    key: str          # "<local date>/<band>/<index>"


def to_utc(dt: datetime) -> datetime:
    """Aware datetime -> the same instant in UTC (fixed offset), for real elapsed-time math."""
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("naive datetime: pass an aware datetime")
    return dt.astimezone(timezone.utc)


def to_local(now: datetime) -> datetime:
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("naive datetime: pass an aware datetime")
    return now.astimezone(TZ)


# Controls v4 (P1.4): while a v4 settings file is in force the day shape is derived from its ``hours`` (one tick
# process = one profile; set by ``controls.begin_tick`` and cleared by ``end_tick``). ``None`` = the legacy BANDS.
_SHAPE: dict = {"hours": None}
_BY_NAME = {b.name: b for b in BANDS}


def set_shape(hours: dict | None) -> None:
    _SHAPE["hours"] = hours


def get_shape() -> dict | None:
    return _SHAPE["hours"]


def _band_v4(h: dict, now: datetime) -> Band | None:
    local = to_local(now)
    t = local.hour * 60 + local.minute
    for name, s, e in _h.bands_for(h, local.date()):
        if s <= t < e:
            proto = _BY_NAME[name]
            end = _h.END_OF_DAY if e >= 1440 else time(e // 60, e % 60)
            return Band(name, frozenset((local.weekday(),)), time(s // 60, s % 60), end, proto.interval_min,
                        proto.ceiling)
    return None


def band_at(now: datetime) -> Band | None:
    if _SHAPE["hours"] is not None:
        return _band_v4(_SHAPE["hours"], now)
    local = to_local(now)
    wall = local.time().replace(tzinfo=None)
    for band in BANDS:
        if local.weekday() in band.days and band.start <= wall < band.end:
            return band
    return None


def slot_at(now: datetime, interval_min: int | None = None) -> Slot | None:
    """Controls v0.1: ``interval_min`` (a Ruby Controls checks level) replaces the band's cadence; the installed
    cadence keeps the original slot key, any other cadence gets ``<date>/<band>@<min>/<index>`` so a cadence change
    mid-day never collides with slots already evaluated at another cadence."""
    band = band_at(now)
    if band is None:
        return None
    step = int(interval_min or band.interval_min)
    if step < 30 or step % 30:
        raise ValueError("interval must be a positive multiple of 30 minutes")
    local = to_local(now)
    minutes = (local.hour * 60 + local.minute) - (band.start.hour * 60 + band.start.minute)
    index = minutes // step
    start_min = band.start.hour * 60 + band.start.minute + index * step
    start = datetime.combine(local.date(), time(start_min // 60, start_min % 60), tzinfo=TZ)
    name = band.name if step == band.interval_min else f"{band.name}@{step}"
    return Slot(band, index, start, f"{local.date().isoformat()}/{name}/{index}")


def local_day_bounds(now: datetime) -> tuple[datetime, datetime]:
    """[start, end) of the local calendar day containing ``now``, as aware datetimes."""
    local = to_local(now)
    start = datetime.combine(local.date(), time(0, 0), tzinfo=TZ)
    end = datetime.combine(local.date() + timedelta(days=1), time(0, 0), tzinfo=TZ)
    return start, end
