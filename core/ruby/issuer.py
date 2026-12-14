"""S17 grant issuer — the only Ruby code that writes grants (plan Phase 1.4).

A grant is the user's exact, expiring, single-use consent for one request. It is issued only on an authenticated
Telegram update handled by code (``ruby_feedback`` → ``feedback.record_text_feedback`` → ``acting`` / the Day Driver),
with the update's ``source`` (home chat, the user's own message id, the user's id). A tick, the judge, the dream
cycle and every other model-bearing path have no ``source`` and therefore can never produce one; the executors refuse
any write without a grant. Honest limit: the issuer and the model processes run as the same Unix user, so this rests
on Phase 0 (no model process has file / shell / code tools).

Order: the grant is written first, then the request, so an executor never sees the request without its grant.
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from . import clock as _clock
from . import store
from .hands import authority


class IssueError(RuntimeError):
    pass


def _pointer(raw: str) -> str:
    import hashlib
    return "imsg:" + hashlib.sha256(str(raw).encode()).hexdigest()[:32]


def channel_source(chat_id, message_id, user_id) -> dict | None:
    """The grant / control source for one authenticated inbound message. Telegram ids pass through unchanged; an
    1:1 iMessage chat id (exactly ``iMessage;-;...`` or the service-neutral ``any;-;...``) becomes pointer-only provenance (no handle in any grant or HOLD file). An
    inbound GUID that is not a plain GUID gives no source (no grant)."""
    if chat_id is None or message_id is None or user_id is None:
        return None
    chat, mid, user = str(chat_id), str(message_id), str(user_id)
    if not chat.startswith(("iMessage;-;", "any;-;")):
        return {"chat_id": chat, "message_id": mid, "user_id": user}
    src = {"chat_id": _pointer(chat), "message_id": "imsg:" + mid, "user_id": _pointer(user)}
    return src if authority.check_source(src) else None


def valid_source(source) -> dict | None:
    if not isinstance(source, dict):
        return None
    src = {k: (str(source[k]) if source.get(k) is not None else None) for k in authority.SOURCE_KEYS}
    return src if authority.check_source(src) else None


def issue(conn, root: Path, doc: dict, *, source: dict, now: datetime, queue: str, plan: bool = False) -> str:
    """Write the grant for ``doc`` (exact request id, action type and params) into ``<root>/grants`` and record it
    in ``grants_issued``. Raises :class:`IssueError` (nothing written) when the source or the directory is unusable."""
    src = valid_source(source)
    if src is None:
        raise IssueError("no_grant_source")
    expires = authority.plan_grant_expiry(now, tz=_clock.RUNTIME_TZ) if plan else now + authority.GRANT_TTL
    try:
        grant = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"],
                                      params=doc["params"], source=src, now=now, expires_at=expires)
        authority.write_grant(root, grant)
    except (authority.GrantError, ValueError, KeyError, OSError) as exc:
        raise IssueError("grants_unavailable") from exc
    conn.execute("INSERT INTO grants_issued(grant_id, request_id, action_type, queue, issued_at, expires_at, chat_id, "
                 "message_id, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                 (grant["grant_id"], grant["request_id"], grant["action_type"], queue, store.iso(now),
                  store.iso(expires), src["chat_id"], src["message_id"], src["user_id"]))
    return grant["grant_id"]


# S18 behavior-r2: the transactional outbox split of ``issue`` (used by the reset reply). ``prepare`` builds the
# grant and records it in ``grants_issued`` inside the caller's transaction WITHOUT any file; the caller stores the
# grant document with the request and, only after COMMIT, ``publish`` writes the grant file (idempotent, so a crash
# and a replayed publication never duplicate or lose it). ``issue`` above is unchanged for every other caller.

def prepare(conn, doc: dict, *, source: dict, now: datetime, queue: str) -> dict:
    src = valid_source(source)
    if src is None:
        raise IssueError("no_grant_source")
    try:
        grant = authority.build_grant(request_id=doc["request_id"], action_type=doc["action_type"],
                                      params=doc["params"], source=src, now=now, expires_at=now + authority.GRANT_TTL)
    except (ValueError, KeyError) as exc:
        raise IssueError("grants_unavailable") from exc
    conn.execute("INSERT INTO grants_issued(grant_id, request_id, action_type, queue, issued_at, expires_at, chat_id, "
                 "message_id, user_id) VALUES (?,?,?,?,?,?,?,?,?)",
                 (grant["grant_id"], grant["request_id"], grant["action_type"], queue, store.iso(now),
                  store.iso(now + authority.GRANT_TTL), src["chat_id"], src["message_id"], src["user_id"]))
    return grant


def published(root: Path, grant: dict) -> bool:
    """The grant file exists (still unused, already consumed by the executor, or voided)."""
    name = f"{grant['grant_id']}.json"
    return any((Path(root) / area / name).exists() for area in ("grants", "grants/used", "grants/voided"))


def publish(root: Path, grant: dict) -> None:
    """Write a prepared grant file once (no-op when it was already written or consumed)."""
    if published(root, grant):
        return
    try:
        authority.write_grant(root, grant)
    except authority.GrantError as exc:
        if not published(root, grant):
            raise IssueError("grants_unavailable") from exc
