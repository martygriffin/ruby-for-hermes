"""Ruby's runtime clock: the one place the timezone every hour, band and job is evaluated in comes from.

Precedence, first match wins:

1. ``RUBY_TZ`` — an IANA zone name in the environment (``RUBY_TZ=America/Los_Angeles``);
2. ``<ruby data dir>/clock.json`` — ``{"timezone": "America/Los_Angeles"}``;
3. the built-in default, ``America/New_York`` — unchanged for every existing install.

The zone is validated with :mod:`zoneinfo` and resolved once, at import: :data:`RUNTIME_TZ` (the name) and
:data:`ZONE` (a ``ZoneInfo``) are the package's only copies of it. An unknown zone, or a ``clock.json`` that cannot be
read or carries no usable ``timezone``, raises :class:`ClockError` with the fixed code ``invalid:clock_timezone``:
Ruby refuses to guess a clock rather than run every hour in the wrong zone.

Only the zone moves. Every band, slot, quiet window and job literal in :mod:`ruby.hours` is a wall-clock value and
stays exactly as it was, so an install that sets nothing behaves as before.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import paths

DEFAULT_TZ = "America/New_York"
ENV_VAR = "RUBY_TZ"
FILE_NAME = "clock.json"
CODE = "invalid:clock_timezone"
ENV, FILE, DEFAULT = "env", "file", "default"
# Same shape ``ruby.hours`` accepted before the clock was configurable (and the same one Ruby Controls uses for DND).
_TZ_RE = re.compile(r"[A-Za-z][A-Za-z0-9_+\-]{0,30}(/[A-Za-z0-9_+\-]{1,30}){0,2}")


class ClockError(ValueError):
    """An unusable clock setting; ``code`` is always :data:`CODE` (a fixed code, never a message)."""

    def __init__(self, detail: str = ""):
        super().__init__(f"{CODE}: {detail}" if detail else CODE)
        self.code = CODE
        self.detail = detail


@dataclass(frozen=True)
class Setting:
    """One resolved clock: the zone name, its ``ZoneInfo``, and where the name came from."""

    timezone: str
    zone: ZoneInfo
    source: str      # "env" | "file" | "default"
    detail: str      # what the source is, for `rubyctl.py status`


def zone(name) -> ZoneInfo:
    """``name`` -> ``ZoneInfo``; :class:`ClockError` for anything that is not a known IANA zone."""
    if not isinstance(name, str) or not (name == "UTC" or _TZ_RE.fullmatch(name)) or ".." in name:
        raise ClockError(f"not an IANA zone name: {name!r}")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ClockError(f"unknown zone: {name!r}") from None


def file_path(data_dir=None) -> Path:
    """``clock.json`` in Ruby's data dir (``paths.data_dir()`` unless one is supplied)."""
    return (Path(data_dir) if data_dir is not None else paths.data_dir()) / FILE_NAME


def _from_file(path: Path) -> str:
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ClockError(f"{path} unreadable: {type(exc).__name__}") from None
    name = raw.get("timezone") if isinstance(raw, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ClockError(f"{path} needs a \"timezone\" string")
    return name.strip()


def resolve(env=None, data_dir=None) -> Setting:
    """Resolve the clock from the environment, then ``clock.json``, then the default. Raises :class:`ClockError`."""
    env = os.environ if env is None else env
    name = str(env.get(ENV_VAR) or "").strip()
    if name:
        return Setting(name, zone(name), ENV, ENV_VAR)
    path = file_path(data_dir)
    if path.exists():
        name = _from_file(path)
        return Setting(name, zone(name), FILE, str(path))
    try:
        default = ZoneInfo(DEFAULT_TZ)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise ClockError(f"the system timezone database has no {DEFAULT_TZ} (install tzdata)") from None
    return Setting(DEFAULT_TZ, default, DEFAULT, "built-in default")


_RESOLVED = resolve()
RUNTIME_TZ = _RESOLVED.timezone        # the zone name; the one copy of it in the package
ZONE = _RESOLVED.zone                  # ZoneInfo(RUNTIME_TZ)
SOURCE = _RESOLVED.source              # "env" | "file" | "default"
SOURCE_DETAIL = _RESOLVED.detail       # "RUBY_TZ" | "<path>/clock.json" | "built-in default"


def describe() -> dict:
    """What ``rubyctl.py status`` shows: the resolved zone and its source (read-only)."""
    return {"timezone": RUNTIME_TZ, "source": SOURCE, "detail": SOURCE_DETAIL}


def line() -> str:
    return f"clock {RUNTIME_TZ} (from {SOURCE_DETAIL})"
