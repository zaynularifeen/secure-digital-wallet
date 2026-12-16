"""Authentication, session handling and encryption of stored originals.

Browser sessions are opaque tokens delivered in HttpOnly cookies. The API also
returns the token for scripted clients, but the UI never stores it in browser
storage. A non-HttpOnly CSRF cookie carries an HMAC-derived public value that
must be echoed in ``X-CSRF-Token`` for cookie-authenticated writes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from cryptography.fernet import Fernet

from . import config


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def hash_password(password: str, salt: bytes | None = None) -> tuple[str, str]:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
    return base64.b64encode(salt).decode(), base64.b64encode(digest).decode()


def verify_password(password: str, salt_b64: str, digest_b64: str) -> bool:
    try:
        salt = base64.b64decode(salt_b64)
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 210_000)
        return hmac.compare_digest(base64.b64encode(candidate).decode(), digest_b64)
    except Exception:
        return False


def password_is_strong(password: str) -> bool:
    return (
        8 <= len(password) <= 128
        and any(c.islower() for c in password)
        and any(c.isupper() for c in password)
        and any(c.isdigit() for c in password)
    )


def _fernet() -> Fernet:
    key = hashlib.sha256(config.SECRET_KEY.encode("utf-8")).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def encrypt_bytes(data: bytes) -> bytes:
    """Encrypt a private original before it touches the filesystem."""
    return _fernet().encrypt(data)


def decrypt_bytes(blob: bytes) -> bytes:
    return _fernet().decrypt(blob)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def csrf_for_token(token: str) -> str:
    """Public CSRF value derived from the private session token."""
    return hmac.new(
        config.SECRET_KEY.encode("utf-8"), b"csrf:" + token.encode("utf-8"), hashlib.sha256
    ).hexdigest()


def csrf_matches(token: str, provided: str | None) -> bool:
    if not provided:
        return False
    return hmac.compare_digest(csrf_for_token(token), provided)


def create_session(conn: sqlite3.Connection, user_id: int, user_agent: str | None = None) -> str:
    token = secrets.token_urlsafe(32)
    expires = (utc_now() + timedelta(seconds=config.SESSION_TTL_SECONDS)).isoformat()
    conn.execute(
        """INSERT INTO sessions(token_hash, user_id, created_at, expires_at, user_agent, last_seen_at, revoked_at)
           VALUES (?,?,?,?,?,?,NULL)""",
        (hash_token(token), user_id, _now(), expires, (user_agent or "")[:300], _now()),
    )
    conn.commit()
    return token


def user_for_token(conn: sqlite3.Connection, token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    return conn.execute(
        """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
           WHERE s.token_hash = ? AND s.revoked_at IS NULL AND s.expires_at > ?""",
        (hash_token(token), _now()),
    ).fetchone()


def touch_session(conn: sqlite3.Connection, token: str | None) -> None:
    if not token:
        return
    conn.execute("UPDATE sessions SET last_seen_at=? WHERE token_hash=? AND revoked_at IS NULL",
                 (_now(), hash_token(token)))
    conn.commit()


def list_sessions(conn: sqlite3.Connection, user_id: int) -> list[dict]:
    rows = conn.execute(
        """SELECT token_hash, created_at, expires_at, last_seen_at, user_agent
           FROM sessions
           WHERE user_id=? AND revoked_at IS NULL AND expires_at > ?
           ORDER BY created_at DESC""",
        (user_id, _now()),
    ).fetchall()
    return [dict(row) for row in rows]


def revoke_session(conn: sqlite3.Connection, user_id: int, token_hash: str) -> bool:
    cursor = conn.execute(
        "UPDATE sessions SET revoked_at=? WHERE token_hash=? AND user_id=? AND revoked_at IS NULL",
        (_now(), token_hash, user_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def revoke_all_sessions(conn: sqlite3.Connection, user_id: int, keep_hash: str | None = None) -> int:
    if keep_hash:
        cursor = conn.execute(
            """UPDATE sessions SET revoked_at=?
               WHERE user_id=? AND revoked_at IS NULL AND token_hash<>?""",
            (_now(), user_id, keep_hash),
        )
    else:
        cursor = conn.execute(
            "UPDATE sessions SET revoked_at=? WHERE user_id=? AND revoked_at IS NULL",
            (_now(), user_id),
        )
    conn.commit()
    return cursor.rowcount


def delete_session(conn: sqlite3.Connection, token: str | None) -> None:
    if not token:
        return
    conn.execute("UPDATE sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                 (_now(), hash_token(token)))
    conn.commit()


def record_auth_event(
    conn: sqlite3.Connection,
    email: str,
    event: str,
    *,
    user_id: int | None = None,
    detail: str = "",
    ip: str | None = None,
    user_agent: str | None = None,
) -> None:
    conn.execute(
        """INSERT INTO auth_events(user_id,email,event,detail,ip,user_agent,created_at)
           VALUES (?,?,?,?,?,?,?)""",
        (user_id, email.lower(), event, detail[:500], ip, (user_agent or "")[:300], _now()),
    )
    conn.commit()


def login_lock_remaining(row: sqlite3.Row | None) -> int:
    if row is None:
        return 0
    locked_until = _parse_ts(row["locked_until"] if "locked_until" in row.keys() else None)
    if not locked_until:
        return 0
    remaining = int((locked_until - utc_now()).total_seconds())
    return max(0, remaining)


def register_failed_login(conn: sqlite3.Connection, row: sqlite3.Row | None) -> int:
    """Increment the failure counter and return remaining attempts (0 when locked)."""
    email = row["email"] if row is not None else "unknown@example.invalid"
    failures = int(row["failed_attempts"]) + 1 if row is not None else 1
    locked_until = None
    if failures >= config.LOGIN_MAX_FAILURES:
        locked_until = (utc_now() + timedelta(seconds=config.LOGIN_LOCKOUT_SECONDS)).isoformat()
        failures = 0
    if row is not None:
        conn.execute(
            "UPDATE users SET failed_attempts=?, locked_until=? WHERE id=?",
            (failures, locked_until, row["id"]),
        )
    conn.commit()
    remaining = 0 if locked_until else max(0, config.LOGIN_MAX_FAILURES - failures)
    record_auth_event(
        conn, email, "login_failed", user_id=row["id"] if row is not None else None,
        detail=f"failed_attempts={failures}" + ("; account temporarily locked" if locked_until else ""),
    )
    return remaining


def clear_login_failures(conn: sqlite3.Connection, user_id: int) -> None:
    conn.execute(
        "UPDATE users SET failed_attempts=0, locked_until=NULL WHERE id=?", (user_id,)
    )
    conn.commit()
