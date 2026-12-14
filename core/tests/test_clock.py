"""The runtime clock is configurable (``ruby.clock``): ``RUBY_TZ`` -> ``<data dir>/clock.json`` -> the default.

The default is unchanged (America/New_York), so every existing band, slot and job literal keeps its meaning; what moves
is only the zone those wall-clock values are read in. Nothing here weakens a validator: ``hours.validate`` still
refuses a block written for another zone — that zone is simply the *resolved* one now.
"""
from __future__ import annotations

import contextlib
import importlib
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

from conftest import et
from ruby import clock, hours, schedule, support_budget
from ruby.hands import authority

UTC = timezone.utc
PT = "America/Los_Angeles"
# 2026 in America/Los_Angeles: spring forward Sun 2026-03-08 02:00 PST -> 03:00 PDT; fall back Sun 2026-11-01
# 02:00 PDT -> 01:00 PST. Same dates as New York, three hours behind it.
SPRING, FALL = (2026, 3, 8), (2026, 11, 1)


@contextlib.contextmanager
def runtime_clock(tz=None, clock_json=None, data_dir=None):
    """Re-resolve the clock for one test: set ``RUBY_TZ`` / ``clock.json``, reload the three modules that capture the
    zone at import, and restore the default chain afterwards so no other test sees this zone."""
    saved = {k: os.environ.get(k) for k in ("RUBY_TZ", "RUBY_DATA")}
    try:
        for var in ("RUBY_TZ", "RUBY_DATA"):
            os.environ.pop(var, None)
        if tz is not None:
            os.environ["RUBY_TZ"] = tz
        if data_dir is not None:
            os.environ["RUBY_DATA"] = str(data_dir)
        if clock_json is not None:
            (data_dir / clock.FILE_NAME).write_text(json.dumps(clock_json))
        yield reload_chain()
    finally:
        for var, value in saved.items():
            if value is None:
                os.environ.pop(var, None)
            else:
                os.environ[var] = value
        reload_chain()


def reload_chain():
    """Reload the modules that read the clock at import; ``importlib.reload`` mutates the module in place, so every
    ``from . import hours`` reference elsewhere sees the new values."""
    importlib.reload(clock)
    importlib.reload(hours)
    importlib.reload(schedule)
    importlib.reload(support_budget)
    return clock


# ---------- the default is unchanged ----------

def test_default_clock_is_new_york_when_nothing_is_set(tmp_path):
    resolved = clock.resolve({}, tmp_path)
    assert (resolved.timezone, resolved.source) == ("America/New_York", clock.DEFAULT)
    assert resolved.zone.key == "America/New_York"
    assert "New_York" in clock.DEFAULT_TZ


def test_running_clock_follows_the_default_here(data_dir):
    # This suite runs with a disposable data dir and no RUBY_TZ: the resolved clock is the documented default.
    assert clock.RUNTIME_TZ == "America/New_York" and clock.ZONE.key == clock.RUNTIME_TZ
    assert clock.SOURCE == clock.DEFAULT
    assert schedule.TZ_NAME == clock.RUNTIME_TZ and schedule.TZ is clock.ZONE
    assert hours.RUNTIME_TZ == hours.LEGACY_TZ == clock.RUNTIME_TZ
    assert hours.DEFAULT["timezone"] == clock.RUNTIME_TZ
    assert hours.legacy_hours()["timezone"] == clock.RUNTIME_TZ
    assert support_budget.describe_schedule()["timezone"] == clock.RUNTIME_TZ
    # default zones: the demo output and the 54 existing NY assertions depend on this
    assert to_local(et(2026, 11, 23, 8, 0)).hour == 8


def to_local(dt):
    return dt.astimezone(schedule.TZ)


# ---------- precedence: env, then clock.json, then the default ----------

def test_clock_json_override(tmp_path):
    resolved = clock.resolve({}, tmp_path)
    assert resolved.source == clock.DEFAULT
    (tmp_path / clock.FILE_NAME).write_text(json.dumps({"timezone": PT}))
    resolved = clock.resolve({}, tmp_path)
    assert (resolved.timezone, resolved.source) == (PT, clock.FILE)
    assert resolved.detail.endswith("clock.json")


def test_env_beats_the_file(tmp_path):
    (tmp_path / clock.FILE_NAME).write_text(json.dumps({"timezone": PT}))
    resolved = clock.resolve({clock.ENV_VAR: "Europe/London"}, tmp_path)
    assert (resolved.timezone, resolved.source) == ("Europe/London", clock.ENV)


def test_blank_env_falls_through_to_the_file(tmp_path):
    (tmp_path / clock.FILE_NAME).write_text(json.dumps({"timezone": PT}))
    assert clock.resolve({clock.ENV_VAR: "   "}, tmp_path).timezone == PT
    assert clock.resolve({clock.ENV_VAR: ""}, tmp_path).timezone == PT


# ---------- refusals (fixed code, fail closed) ----------

@pytest.mark.parametrize("bad", ["Mars/Olympus", "not a zone", "../etc/passwd", "/etc/localtime", "Mars/", 7])
def test_unusable_zone_refuses_with_fixed_code(tmp_path, bad):
    with pytest.raises(clock.ClockError) as exc:
        clock.resolve({clock.ENV_VAR: bad}, tmp_path)
    assert exc.value.code == "invalid:clock_timezone"


@pytest.mark.parametrize("body", ['{"timezone": "Mars/Olympus"}', "not json", "[]", '{"tz": "Europe/London"}',
                                  '{"timezone": 7}'])
def test_unusable_clock_json_refuses_with_fixed_code(tmp_path, body):
    (tmp_path / clock.FILE_NAME).write_text(body)
    with pytest.raises(clock.ClockError) as exc:
        clock.resolve({}, tmp_path)
    assert exc.value.code == "invalid:clock_timezone"


def test_unreadable_clock_json_refuses(tmp_path):
    (tmp_path / clock.FILE_NAME).mkdir()          # a directory where the file should be: read_text() fails
    with pytest.raises(clock.ClockError) as exc:
        clock.resolve({}, tmp_path)
    assert exc.value.code == "invalid:clock_timezone"


def test_every_definition_site_moves_and_the_bands_do_not():
    with runtime_clock(tz=PT) as c:
        assert c.RUNTIME_TZ == PT and (c.SOURCE, c.SOURCE_DETAIL) == (c.ENV, "RUBY_TZ")
        assert schedule.TZ_NAME == PT and schedule.TZ.key == PT
        assert hours.RUNTIME_TZ == hours.LEGACY_TZ == PT and hours.DEFAULT["timezone"] == PT
        assert support_budget.describe_schedule()["timezone"] == PT
        # wall-clock literals are untouched: only the zone they are read in changed
        assert hours.RHYTHM_SLOTS["brief"] == {"weekday": "08:00", "weekend": "09:00"}
        assert hours.DIGEST_TIME == "21:00" and hours.SUPPORT_QUIET == ("22:30", "08:00")
        assert [b.name for b in schedule.BANDS] == ["weekday", "evening", "weekend"]
        assert schedule.BANDS[0].start == hours.WEEKDAY_BAND[0] == hours.time(8, 0)


def test_clock_json_moves_the_chain_too(tmp_path):
    with runtime_clock(clock_json={"timezone": PT}, data_dir=tmp_path) as c:
        assert (c.RUNTIME_TZ, c.SOURCE) == (PT, c.FILE)
        assert schedule.TZ_NAME == PT and hours.RUNTIME_TZ == PT


# ---------- the rhythm brief slot, in Pacific time ----------

def test_brief_slot_instant_moves_three_hours_and_stays_0800_local():
    with runtime_clock() as ny:
        assert ny.RUNTIME_TZ == "America/New_York"
        slot_ny = schedule.slot_at(datetime(2026, 11, 23, 8, 0, tzinfo=schedule.TZ), 30)
        assert slot_ny.start.timetz() == hours.time(8, 0, tzinfo=ny.ZONE)
        assert slot_ny.start.astimezone(UTC) == datetime(2026, 11, 23, 13, 0, tzinfo=UTC)   # 08:00 EST
    with runtime_clock(tz=PT) as pt:
        slot_pt = schedule.slot_at(datetime(2026, 11, 23, 8, 0, tzinfo=schedule.TZ), 30)
        assert slot_pt.start.timetz() == hours.time(8, 0, tzinfo=pt.ZONE)                    # same wall clock
        assert slot_pt.start.astimezone(UTC) == datetime(2026, 11, 23, 16, 0, tzinfo=UTC)   # 08:00 PST
        assert slot_pt.start.utcoffset() == timedelta(hours=-8)
        assert slot_pt.band.name == "weekday" and slot_pt.key == "2026-11-23/weekday/0"
    # three hours apart, exactly
    assert datetime(2026, 11, 23, 16, 0, tzinfo=UTC) - datetime(2026, 11, 23, 13, 0, tzinfo=UTC) == timedelta(hours=3)


@pytest.mark.parametrize("day, before, after, real_hours, gap_wall, gap_offset", [
    # Both transitions fall on a Sunday, so the weekend brief slot (09:00 local) is the one on both sides.
    # spring forward: Sat 09:00 PST -> Sun 09:00 PDT is 23 real hours, the wall clock still says 09:00
    (SPRING, datetime(2026, 3, 7, 17, 0, tzinfo=UTC), datetime(2026, 3, 8, 16, 0, tzinfo=UTC), 23,
     3 * 60, -7),       # 02:30 does not exist that day: the first minute after the gap is 03:00 PDT
    # fall back: Sat 09:00 PDT -> Sun 09:00 PST is 25 real hours
    (FALL, datetime(2026, 10, 31, 16, 0, tzinfo=UTC), datetime(2026, 11, 1, 17, 0, tzinfo=UTC), 25,
     2 * 60 + 30, -8),  # 02:30 exists once, after the fold back to PST
])
def test_pacific_brief_slot_across_both_dst_transitions(day, before, after, real_hours, gap_wall, gap_offset):
    y, m, d = day
    local_day = hours.date(y, m, d)
    with runtime_clock(tz=PT) as pt:
        prev = hours.instant(pt.RUNTIME_TZ, local_day - timedelta(days=1), 9 * 60)
        cur = hours.instant(pt.RUNTIME_TZ, local_day, 9 * 60)
        assert cur.hour * 60 + cur.minute == 9 * 60                 # still 09:00 local on both sides
        assert prev.utcoffset() != cur.utcoffset()                  # the transition happened in between
        assert prev.astimezone(UTC) == before and cur.astimezone(UTC) == after
        # real elapsed time across the transition (schedule.to_utc is the rule every expiry uses)
        assert schedule.to_utc(cur) - schedule.to_utc(prev) == timedelta(hours=real_hours)
        # the DST gap and fold sit at 02:00 local, as in New York, so no band or slot moves by an hour
        gap = hours.instant(pt.RUNTIME_TZ, local_day, 2 * 60 + 30)
        assert (gap.hour * 60 + gap.minute, gap.utcoffset() // timedelta(hours=1)) == (gap_wall, gap_offset)
        assert schedule.band_at(prev).name == "weekend" and schedule.band_at(cur).name == "weekend"
        assert schedule.slot_at(prev).key == f"{local_day - timedelta(days=1)}/weekend/0"
        assert schedule.slot_at(cur).key == f"{local_day}/weekend/0"


def test_pacific_hours_floor_is_wall_clock_local():
    h = {"timezone": PT, "days": {dd: {"start": "08:00", "end": "22:30"} for dd in hours.DAYS},
         "evening_from": "19:00", "quiet_extra": [], "busy_suppression": False}
    # 2026-11-23 is a Monday. 07:59 PST is still closed, 08:00 PST open; the same UTC instants are 15:59Z / 16:00Z.
    assert hours.is_open(h, datetime(2026, 11, 23, 15, 59, tzinfo=UTC)) is False
    assert hours.is_open(h, datetime(2026, 11, 23, 16, 0, tzinfo=UTC)) is True
    assert hours.floor_allows(h, datetime(2026, 11, 23, 16, 0, tzinfo=UTC)) is True
    # in New York the same wall-clock block opens three hours earlier
    h_ny = {**h, "timezone": "America/New_York"}
    assert hours.is_open(h_ny, datetime(2026, 11, 23, 12, 59, tzinfo=UTC)) is False
    assert hours.is_open(h_ny, datetime(2026, 11, 23, 13, 0, tzinfo=UTC)) is True


# ---------- the validators still refuse ----------

def test_saved_hours_block_for_another_zone_is_still_refused():
    with runtime_clock(tz=PT):
        block = dict(hours.DEFAULT)                             # what Ruby Controls saves here
        assert block["timezone"] == PT
        assert hours.validate(block)["timezone"] == PT          # accepted: it matches the resolved clock
    with runtime_clock():                                       # resolved back to New York
        with pytest.raises(hours.HoursError) as exc:
            hours.validate({**block, "timezone": PT})           # the Pacific block is now the foreign one
        assert exc.value.code == "invalid:hours_timezone"
        assert hours.validate({**block, "timezone": "America/New_York"})["timezone"] == "America/New_York"


def test_unknown_zone_still_refuses_with_the_hours_code():
    with pytest.raises(hours.HoursError) as exc:
        hours.zone("Mars/Olympus")
    assert exc.value.code == "invalid:hours_timezone"


def test_plan_grant_expires_at_the_resolved_local_midnight():
    # 2026-11-24T04:00Z = 20:00 PST on the 23rd, but 23:00 EST: two hours later New York has crossed local midnight
    # and Pacific has not, so the same instant gets a different cap from the same code.
    now = datetime(2026, 11, 24, 4, 0, tzinfo=UTC)
    with runtime_clock(tz=PT) as pt:
        assert authority.plan_grant_expiry(now, tz=pt.RUNTIME_TZ) == now + authority.GRANT_TTL
    with runtime_clock() as ny:
        assert authority.plan_grant_expiry(now, tz=ny.RUNTIME_TZ) == datetime(2026, 11, 24, 5, 0, tzinfo=UTC)
    # a standalone caller with no zone gets the module's documented fallback (the beta default)
    assert authority.plan_grant_expiry(now) == datetime(2026, 11, 24, 0, 0, tzinfo=authority._local_tz())
    # +2 h may never pass the local midnight of the resolved zone
    late = datetime(2026, 11, 24, 7, 30, tzinfo=UTC)     # 23:30 PST on the 23rd
    with runtime_clock(tz=PT) as pt:
        assert authority.plan_grant_expiry(late, tz=pt.RUNTIME_TZ) == datetime(2026, 11, 24, 8, 0, tzinfo=UTC)
        assert authority.plan_grant_expiry(late, tz=pt.RUNTIME_TZ) < late + authority.GRANT_TTL


def test_clock_line_says_where_it_came_from(tmp_path):
    with runtime_clock(clock_json={"timezone": PT}, data_dir=tmp_path):
        assert clock.line() == f"clock {PT} (from {tmp_path / clock.FILE_NAME})"
    assert clock.line() == "clock America/New_York (from built-in default)"
