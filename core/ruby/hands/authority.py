"""S17 authority contract shared by Ruby (issuer) and the agent-free executors (``ruby-hands``; the calendar executor
implements the same contract: docs/design/s17-authority-contract.md, fixtures ``tests/fixtures/grants``).

- **Grants** (``ruby-grants/v1``): ``<queue>/grants/<grant_id>.json``, mode 0600, exactly the keys
  ``grant_id, request_id, action_type, params_sha256, issued_at, expires_at, source{chat_id, message_id, user_id}``.
  ``params_sha256`` = SHA-256 of the UTF-8 JSON of the request ``params`` with ``sort_keys=True``,
  ``separators=(",", ":")``, ``ensure_ascii=False``, ``allow_nan=False``. A grant is valid only for the exact request
  id, action type and params, from the configured authorized chat/user, unexpired (lifetime <= 2 h), issued after the
  last STOP, and only once: consumption is an atomic ``link`` into ``grants/used/`` (a second consumer, or a replayed
  file, finds the name taken). Anything malformed, duplicated, missing, expired or reused fails closed.
- **HOLD** (``<ruby workspace>/HOLD``): any file = held, except a well-formed phone HOLD whose ``expires_at`` has passed.
  A missing / unreadable control directory = held (fail closed).
- **STOP** (``<ruby workspace>/STOP``): ``{v, stop_id, at, by, command}``; persistent epoch. Executors void pending work
  once per ``stop_id`` and refuse any request created, or grant issued, at or before ``at``. Unreadable = held.
- **Taint**: ``taint_of(evidence_sources)`` is ``none`` only when every source is on the closed internal list;
  ``mail`` / ``web`` / ``notes*`` and anything unknown or missing are ``external``.

Stdlib only; no Ruby imports (the executor runs from its own profile without Ruby's sources).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
from datetime import datetime, time, timedelta
from pathlib import Path

CONTRACT = "ruby-grants/v1"
GRANT_KEYS = frozenset({"grant_id", "request_id", "action_type", "params_sha256", "issued_at", "expires_at",
                        "source"})
SOURCE_KEYS = frozenset({"chat_id", "message_id", "user_id"})
GRANT_ID_RE = re.compile(r"g[0-9a-f]{32}", re.ASCII)
REQUEST_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{7,63}", re.ASCII)
ACTION_RE = re.compile(r"[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,3}", re.ASCII)
SHA_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
TG_ID_RE = re.compile(r"-?[0-9]{1,20}", re.ASCII)
# iMessage provenance is pointer-only: ``imsg:`` + a SHA-256 prefix of the bound chat GUID / sender handle, and
# ``imsg:`` + the inbound message GUID. One grant source never mixes channels.
IMSG_ID_RE = re.compile(r"imsg:[A-Za-z0-9-]{8,64}", re.ASCII)
MAX_SOURCES = 2
STOP_ID_RE = re.compile(r"s[0-9a-f]{16}", re.ASCII)
GRANT_TTL = timedelta(hours=2)
CLOCK_SKEW = timedelta(seconds=300)
MAX_GRANT_BYTES = 4096
MAX_GRANT_FILES = 512
HOLD, STOP = "HOLD", "STOP"
LOCAL_TZ = "America/New_York"   # plan grants never outlive the local day. This module is copied into the agent-free
                               # ``ruby-hands`` profile with no Ruby sources, so it cannot import ``ruby.clock``: Ruby
                               # passes its resolved clock (``issuer`` / ``reschedule``) and this is only the fallback
                               # for a standalone copy (the same zone ``ruby.clock`` defaults to).

INTERNAL_SOURCES = frozenset({"todoist", "calendar", "reminders", "weather", "travel", "almanac", "dayplan",
                              "user"})
EXTERNAL_SOURCES = frozenset({"mail", "web", "notes"})
SOURCE_RE = re.compile(r"[a-z][a-z0-9_]{0,23}", re.ASCII)
MAX_SOURCES = 16


class GrantError(RuntimeError):
    """The grants directory is unavailable or a grant cannot be written."""


# ---------- canonical JSON ----------

def canonical_json(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                      allow_nan=False).encode("utf-8")


def params_sha256(params) -> str:
    return hashlib.sha256(canonical_json(params)).hexdigest()


def parse_ts(value) -> datetime | None:
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        parsed = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
    except ValueError:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed


def _iso(value: datetime) -> str:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("aware datetime required")
    return value.isoformat(timespec="seconds")


# ---------- taint ----------

def clean_sources(sources) -> list[str] | None:
    """Sorted unique evidence sources, or None when the value is not a valid non-empty list."""
    if not isinstance(sources, (list, tuple)) or not sources or len(sources) > MAX_SOURCES:
        return None
    out = set()
    for s in sources:
        if not isinstance(s, str) or SOURCE_RE.fullmatch(s) is None:
            return None
        out.add(s)
    return sorted(out)


def is_external(source: str) -> bool:
    """mail / web / notes* and anything not on the closed internal list."""
    return source not in INTERNAL_SOURCES or source in EXTERNAL_SOURCES


def taint_of(sources) -> str:
    """``none`` only for a valid list of known internal sources; everything else (mail / web / notes, unknown,
    missing, malformed) is ``external`` — provenance can only be lost toward the safe side."""
    cleaned = clean_sources(sources)
    if cleaned is None:
        return "external"
    return "external" if any(is_external(s) for s in cleaned) else "none"


# ---------- issuing (Ruby side; agent-free callers only) ----------

def _local_tz(tz: str | None = None):
    from zoneinfo import ZoneInfo
    return ZoneInfo(tz or LOCAL_TZ)


def plan_grant_expiry(now: datetime, *, tz: str | None = None) -> datetime:
    """A plan grant expires at min(now + 2 h, the next local midnight). ``tz`` is Ruby's resolved clock zone
    (``ruby.clock.RUNTIME_TZ``); omitted, a standalone caller gets :data:`LOCAL_TZ`."""
    tzinfo = _local_tz(tz)
    local = now.astimezone(tzinfo)
    midnight = datetime.combine(local.date() + timedelta(days=1), time(0, 0), tzinfo=tzinfo)
    return min(now + GRANT_TTL, midnight)


def id_ok(value) -> bool:
    return isinstance(value, str) and (TG_ID_RE.fullmatch(value) is not None or IMSG_ID_RE.fullmatch(value) is not None)


def check_source(source) -> bool:
    if not (isinstance(source, dict) and set(source) == SOURCE_KEYS and all(id_ok(source[k]) for k in SOURCE_KEYS)):
        return False
    kinds = {source[k].startswith("imsg:") for k in SOURCE_KEYS}
    return len(kinds) == 1                      # all Telegram ids or all iMessage pointers, never mixed


def source_configs(source_cfg) -> list:
    """The executor's configured grant sources: one ``{chat_id, user_ids}`` (Telegram, as before) or a list of up to
    two (Telegram + iMessage pointers)."""
    items = source_cfg if isinstance(source_cfg, list) else [source_cfg]
    return [c for c in items[:MAX_SOURCES] if isinstance(c, dict)]


def build_grant(*, request_id: str, action_type: str, params, source: dict, now: datetime,
                expires_at: datetime | None = None) -> dict:
    if not isinstance(request_id, str) or REQUEST_ID_RE.fullmatch(request_id) is None:
        raise ValueError("invalid request_id")
    if not isinstance(action_type, str) or ACTION_RE.fullmatch(action_type) is None:
        raise ValueError("invalid action_type")
    src = {k: str(source.get(k)) if isinstance(source, dict) and source.get(k) is not None else None
           for k in SOURCE_KEYS}
    if not check_source(src):
        raise ValueError("invalid grant source")
    expires = expires_at or (now + GRANT_TTL)
    if not timedelta(0) < expires - now <= GRANT_TTL:
        raise ValueError("grant lifetime must be within 2 h")
    return {"grant_id": "g" + secrets.token_hex(16), "request_id": request_id, "action_type": action_type,
            "params_sha256": params_sha256(params), "issued_at": _iso(now), "expires_at": _iso(expires),
            "source": src}


def _real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode)
    except OSError:
        return False


def write_grant(root, grant: dict) -> Path:
    """Atomically publish one grant (0600) into ``<root>/grants``; never creates the directory."""
    directory = Path(root) / "grants"
    if not _real_dir(directory):
        raise GrantError("grants directory unavailable")
    if not isinstance(grant, dict) or set(grant) != GRANT_KEYS or not GRANT_ID_RE.fullmatch(str(grant["grant_id"])):
        raise GrantError("malformed grant")
    final = directory / f"{grant['grant_id']}.json"
    temp = directory / f".{grant['grant_id']}.{secrets.token_hex(6)}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(canonical_json(grant))
            fh.flush()
            os.fsync(fh.fileno())
        os.link(temp, final)                 # never replaces an existing grant
    except FileExistsError as exc:
        raise GrantError("grant id collision") from exc
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
    return final


# ---------- HOLD / STOP (read side, shared with every executor) ----------

def _read_small(path: Path, limit=4096) -> str | None:
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        data = os.read(fd, limit + 1)
    except OSError:
        return None
    finally:
        os.close(fd)
    if len(data) > limit:
        return None
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return None


def read_json(path: Path):
    text = _read_small(path)
    if text is None:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return None


def phone_hold_expired(doc, now: datetime) -> bool:
    """True only for a well-formed user (phone / Controls UI) HOLD with an ``expires_at`` at or before ``now``."""
    if not isinstance(doc, dict) or doc.get("by") not in ("phone", "ui") or doc.get("v") != 1:
        return False
    expires = parse_ts(doc.get("expires_at"))
    return expires is not None and now >= expires


def hold_state(control_dir, now: datetime) -> tuple[bool, str]:
    """``(held, reason)``. Held when the control dir is missing (``control_unavailable``), when HOLD exists (unless an
    expired phone HOLD) or when STOP is present but unreadable (``stop_invalid``)."""
    if control_dir is None or not _real_dir(Path(control_dir)):
        return True, "control_unavailable"
    d = Path(control_dir)
    hold = d / HOLD
    if os.path.lexists(hold):
        if not phone_hold_expired(read_json(hold), now):
            return True, "held"
    if os.path.lexists(d / STOP) and read_stop(d) is None:
        return True, "stop_invalid"
    return False, ""


def read_stop(control_dir) -> dict | None:
    """The STOP marker ``{stop_id, at}`` or None (absent *or* malformed: callers check presence separately)."""
    doc = read_json(Path(control_dir) / STOP)
    if not isinstance(doc, dict) or doc.get("v") != 1 or not isinstance(doc.get("stop_id"), str) or \
            STOP_ID_RE.fullmatch(doc["stop_id"]) is None:
        return None
    at = parse_ts(doc.get("at"))
    if at is None:
        return None
    return {"stop_id": doc["stop_id"], "at": at}


# ---------- executor side: find, validate, consume ----------

def _load_grant(path: Path):
    try:
        info = path.lstat()
    except OSError:
        return None
    if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_GRANT_BYTES:
        return None
    return read_json(path)


def _candidates(directory: Path, request_id: str) -> list:
    """Grant files naming ``request_id`` (by content; bounded scan). Unreadable files match nothing."""
    out, seen = [], 0
    try:
        names = sorted(os.listdir(directory))
    except OSError:
        return []
    for name in names:
        if name.startswith(".") or not name.endswith(".json"):
            continue
        seen += 1
        if seen > MAX_GRANT_FILES:
            break
        path = directory / name
        doc = _load_grant(path)
        if isinstance(doc, dict) and doc.get("request_id") == request_id:
            out.append((path, doc))
    return out


def validate_grant(path: Path, grant, doc: dict, now: datetime, *, source_cfg, stop) -> str:
    """The stable refusal code for one grant against one request, or ``ok``."""
    if not isinstance(grant, dict) or set(grant) != GRANT_KEYS:
        return "grant:malformed"
    gid = grant.get("grant_id")
    if not isinstance(gid, str) or GRANT_ID_RE.fullmatch(gid) is None or path.name != f"{gid}.json":
        return "grant:malformed"
    if not isinstance(grant.get("params_sha256"), str) or SHA_RE.fullmatch(grant["params_sha256"]) is None:
        return "grant:malformed"
    if not check_source(grant.get("source")):
        return "grant:malformed"
    issued, expires = parse_ts(grant.get("issued_at")), parse_ts(grant.get("expires_at"))
    if issued is None or expires is None or not timedelta(0) < expires - issued <= GRANT_TTL:
        return "grant:malformed"
    if issued > now + CLOCK_SKEW:
        return "grant:malformed"
    if grant.get("action_type") != doc.get("action_type"):
        return "grant:mismatch"
    try:
        if grant["params_sha256"] != params_sha256(doc.get("params")):
            return "grant:mismatch"
    except (TypeError, ValueError):
        return "grant:mismatch"
    if now >= expires:
        return "grant:expired"
    if stop is not None and issued <= stop["at"]:
        return "grant:stopped"
    for cfg in source_configs(source_cfg):
        users = cfg.get("user_ids")
        if (isinstance(cfg.get("chat_id"), str) and isinstance(users, list) and users and
                grant["source"]["chat_id"] == cfg["chat_id"] and grant["source"]["user_id"] in users):
            return "ok"
    return "grant:source"


def consume(root, path: Path) -> bool:
    """Atomic single use: ``link`` into ``grants/used`` (fails when the name is already used), then unlink."""
    used = Path(root) / "grants" / "used"
    if not _real_dir(used):
        return False
    try:
        os.link(path, used / path.name)
    except (FileExistsError, FileNotFoundError):
        return False
    except OSError:
        return False
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass
    return True


def authorize(root, doc: dict, now: datetime, *, source_cfg, stop) -> tuple[bool, str]:
    """Find, validate and consume the one grant for ``doc``. ``(True, "ok")`` exactly once per grant."""
    directory = Path(root) / "grants"
    if not _real_dir(directory):
        return False, "no_grant"
    rid = doc.get("request_id") if isinstance(doc, dict) else None
    if not isinstance(rid, str):
        return False, "no_grant"
    found = _candidates(directory, rid)
    if not found:
        return False, "no_grant"
    if len(found) > 1:
        return False, "grant:duplicate"
    path, grant = found[0]
    code = validate_grant(path, grant, doc, now, source_cfg=source_cfg, stop=stop)
    if code != "ok":
        return False, code
    if os.path.lexists(directory / "used" / path.name):
        return False, "grant:used"
    if not consume(root, path):
        return False, "grant:used"
    return True, "ok"


def void_grants(root) -> int:
    """STOP: move every pending grant to ``grants/voided``."""
    directory = Path(root) / "grants"
    target = directory / "voided"
    if not _real_dir(directory) or not _real_dir(target):
        return 0
    n = 0
    for name in sorted(os.listdir(directory)):
        if name.startswith(".") or not name.endswith(".json"):
            continue
        try:
            os.replace(directory / name, target / name)
            n += 1
        except OSError:
            continue
    return n
