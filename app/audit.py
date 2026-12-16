"""Hash-linked audit trail with tamper detection.

Each record stores prev_hash and record_hash = SHA256(prev_hash | canonical_json(fields)).
A modified record breaks the chain at that point. No blockchain is required.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config


def canonical_json(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def record_digest(prev_hash: str, payload: dict) -> str:
    return hashlib.sha256((prev_hash + "|" + canonical_json(payload)).encode("utf-8")).hexdigest()


def _payload(row: sqlite3.Row | dict) -> dict:
    get = row.__getitem__
    return {
        "ts": get("ts"),
        "actor": get("actor"),
        "action": get("action"),
        "entity": get("entity"),
        "details": get("details"),
        "prev_hash": get("prev_hash"),
    }


def append(conn: sqlite3.Connection, actor: str, action: str, entity: str,
           details: dict | str | None = None) -> str:
    last = conn.execute("SELECT record_hash FROM audit ORDER BY id DESC LIMIT 1").fetchone()
    prev = last["record_hash"] if last else config.GENESIS_HASH
    payload = {
        "ts": datetime.now(timezone.utc).isoformat(),
        "actor": str(actor),
        "action": str(action),
        "entity": str(entity),
        "details": canonical_json(details or {}),
        "prev_hash": prev,
    }
    digest = record_digest(prev, payload)
    conn.execute(
        "INSERT INTO audit(ts,actor,action,entity,details,prev_hash,record_hash) VALUES (?,?,?,?,?,?,?)",
        (payload["ts"], payload["actor"], payload["action"], payload["entity"],
         payload["details"], prev, digest),
    )
    conn.commit()
    return digest


def verify(conn: sqlite3.Connection) -> dict:
    rows = conn.execute("SELECT * FROM audit ORDER BY id").fetchall()
    expected_prev = config.GENESIS_HASH
    broken_at = None
    broken_reason = None
    for row in rows:
        payload = _payload(row)
        if row["prev_hash"] != expected_prev:
            broken_at, broken_reason = row["id"], "prev_hash does not match preceding record"
            break
        if record_digest(expected_prev, payload) != row["record_hash"]:
            broken_at, broken_reason = row["id"], "record_hash does not match payload"
            break
        expected_prev = row["record_hash"]
    return {
        "verified": broken_at is None,
        "count": len(rows),
        "broken_at": broken_at,
        "reason": broken_reason,
        "head": expected_prev,
    }


def tamper_demo(conn: sqlite3.Connection) -> dict:
    """Tamper with a COPY of the database, prove the copy fails, leave live chain intact."""
    from tempfile import NamedTemporaryFile

    live = verify(conn)
    rows = conn.execute("SELECT id FROM audit ORDER BY id").fetchall()
    if not rows:
        return {"live_chain_verified": live["verified"], "tampered_copy_verified": None,
                "broken_at": None, "details": "No audit records to tamper with yet"}

    target_id = rows[len(rows) // 2]["id"] if len(rows) > 1 else rows[0]["id"]
    tmp_path = Path(config.DATA_DIR) / "audit_tamper_demo.db"
    if tmp_path.exists():
        tmp_path.unlink()
    backup = sqlite3.connect(tmp_path)
    backup.row_factory = sqlite3.Row
    conn.backup(backup)
    backup.execute("UPDATE audit SET details = ? WHERE id = ?",
                   (canonical_json({"demo": "deliberately modified record"}), target_id))
    backup.commit()
    tampered = verify(backup)
    backup.close()
    tmp_path.unlink(missing_ok=True)

    return {
        "live_chain_verified": live["verified"],
        "tampered_copy_verified": tampered["verified"],
        "broken_at": tampered["broken_at"],
        "reason": tampered["reason"],
        "details": (
            f"Modified audit row #{target_id} in a temporary copy. "
            f"Chain verification failed at row #{tampered['broken_at']}: {tampered['reason']}. "
            "The live chain was not modified."
        ),
    }
