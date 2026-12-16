"""Downloadable forensic evidence package and simulated NCCIA handoff."""

from __future__ import annotations

import hashlib
import io
import json
import sqlite3
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from . import audit, config, forensics, security


def _manifest_entry(conn: sqlite3.Connection, path: Path) -> dict:
    return {
        "path": str(path.relative_to(path.parent.parent)).replace("\\", "/") if False else path.name,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "size": path.stat().st_size,
    }


def build_package(conn: sqlite3.Connection, user_id: int, scan_id: int) -> dict:
    """Create a self-contained ZIP with images, metadata, audit trail and limitations."""
    scan = conn.execute("SELECT * FROM scans WHERE id=? AND user_id=?", (scan_id, user_id)).fetchone()
    if not scan:
        raise LookupError("Scan not found")
    image = conn.execute("SELECT * FROM images WHERE id=? AND user_id=?",
                         (scan["image_id"], user_id)).fetchone()
    matches = conn.execute("SELECT * FROM matches WHERE scan_id=? ORDER BY similarity DESC",
                           (scan_id,)).fetchall()
    audit_rows = conn.execute("SELECT * FROM audit ORDER BY id").fetchall()

    package_id = conn.execute(
        "INSERT INTO evidence_packages(scan_id,user_id,path,sha256,file_count,manifest,created_at) "
        "VALUES (?,?,?,?,?,?,?)", (scan_id, user_id, "pending", "", 0, "{}",
                                  datetime.now(timezone.utc).isoformat())
    ).lastrowid
    target = config.EVIDENCE_DIR / f"evidence_{user_id}_{scan_id}_{package_id}.zip"
    files: list[dict] = []
    match_summaries = []

    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        def add_bytes(name: str, data: bytes) -> dict:
            zf.writestr(name, data)
            return {"path": name, "sha256": hashlib.sha256(data).hexdigest(), "size": len(data)}

        if image:
            original = security.decrypt_bytes(Path(image["enc_path"]).read_bytes())
            files.append(add_bytes(f"images/registered_{image['id']}_{Path(image['filename']).name}", original))

        for match in matches:
            candidate = {
                "url": match["url"], "source_ref": match["source_ref"],
                "collected_at": match["collected_at"], "sha256": match["sha256"],
                "candidate_path": match["candidate_path"],
                "public_post_ref": json.loads(match["forensics"] or "{}").get("public_post_reference", ""),
            }
            meta = forensics.extract(candidate, include_gps=config.ALLOW_GPS_IN_EVIDENCE)
            meta["match"] = {
                "similarity": match["similarity"], "exact": bool(match["exact"]),
                "category": match["category"], "source_name": match["source_name"],
                "deepfake": json.loads(match["deepfake"] or "{}"),
            }
            slug = f"{match['id']}_{Path(match['candidate_path']).name}"
            path = Path(match["candidate_path"] or "")
            if path.exists():
                files.append(add_bytes(f"images/candidates/{slug}", path.read_bytes()))
            files.append(add_bytes(f"metadata/{match['id']}.json",
                                   json.dumps(meta, indent=2, ensure_ascii=False).encode("utf-8")))
            match_summaries.append({
                "id": match["id"], "category": match["category"], "source_id": match["source_id"],
                "source_ref": match["source_ref"], "url": match["url"],
                "collected_at": match["collected_at"], "created_at": match["created_at"],
                "similarity": match["similarity"], "exact": bool(match["exact"]),
                "sha256": match["sha256"], "phash": match["phash"],
                "deepfake": json.loads(match["deepfake"] or "{}"), "forensics": meta,
            })

        chain = [{
            "id": r["id"], "ts": r["ts"], "actor": r["actor"], "action": r["action"],
            "entity": r["entity"], "details": r["details"],
            "prev_hash": r["prev_hash"], "record_hash": r["record_hash"],
        } for r in audit_rows]
        verification = audit.verify(conn)
        files.append(add_bytes("audit/audit_chain.json", json.dumps(
            {"records": chain, "verification": verification}, indent=2).encode("utf-8")))

        manifest = {
            "package_id": package_id,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "scan": {
                "id": scan["id"], "image_id": scan["image_id"], "mode": scan["mode"],
                "selected_sources": json.loads(scan["selected_sources"]),
                "unavailable_sources": json.loads(scan["unavailable"] or "[]"),
                "threshold": scan["threshold"], "metrics": json.loads(scan["metrics"] or "{}"),
            },
            "registered_image": {
                "id": image["id"], "filename": image["filename"], "sha256": image["sha256"],
                "phash": image["phash"], "created_at": image["created_at"],
            } if image else None,
            "match_count": len(matches),
            "matches": match_summaries,
            "audit_verified": verification["verified"],
            "files": files,
            "limitations": [
                "All sources are authorized/simulated; coverage is not exhaustive.",
                "pHash 60% threshold is a project rule, not identity verification.",
                "Deepfake scores are model outputs, not proof of manipulation or authenticity.",
                "EXIF cannot identify an uploader or current location; GPS is restricted by default.",
                "No complaint is transmitted automatically; reporting requires user consent.",
            ],
            "nccia_note": "Draft only. Review manually and file through the official NCCIA channel.",
        }
        files.append(add_bytes("manifest.json", json.dumps(manifest, indent=2, ensure_ascii=False).encode("utf-8")))
        files.append(add_bytes("README.txt", (
            "SecureDigitalWallet evidence package (CS426 Assignment 3)\n"
            "========================================================\n"
            "Handled locally. Verify every SHA-256 before use. This package contains\n"
            "authorized/simulated source material and model outputs with known limitations.\n"
            "Do not upload it to third parties without explicit consent and legal review.\n"
        ).encode("utf-8")))
        files.append(add_bytes("complaint_draft.txt", (
            f"Complaint draft (NOT SUBMITTED)\nScan #{scan_id}, image #{scan['image_id']}\n"
            f"Qualifying matches: {len(matches)}\n"
            "Attach this package when filing through the official NCCIA channel after review.\n"
        ).encode("utf-8")))

    digest = hashlib.sha256(target.read_bytes()).hexdigest()
    manifest["package_sha256"] = digest
    target.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    conn.execute("UPDATE evidence_packages SET path=?,sha256=?,file_count=?,manifest=? WHERE id=?",
                 (str(target), digest, len(files), json.dumps(manifest), package_id))
    audit.append(conn, f"user:{user_id}", "evidence_package_created",
                 f"scan:{scan_id}", {"package_id": package_id, "sha256": digest})
    conn.commit()
    return {
        "id": package_id,
        "download_url": f"/api/evidence/{package_id}/download",
        "sha256": digest,
        "file_count": len(files),
        "created_at": manifest["created_at"],
    }


def simulate_report(conn: sqlite3.Connection, user_id: int, scan_id: int,
                    consent: bool, note: str = "") -> dict:
    """Simulated NCCIA handoff. Nothing leaves the machine; review/consent is mandatory."""
    if not consent:
        raise ValueError("Explicit user consent is required before a complaint handoff")
    scan = conn.execute("SELECT id FROM scans WHERE id=? AND user_id=?", (scan_id, user_id)).fetchone()
    if not scan:
        raise LookupError("Scan not found")
    reference = f"SIM-NCCIA-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{scan_id}"
    created_at = datetime.now(timezone.utc).isoformat()
    report_id = conn.execute(
        "INSERT INTO reports(scan_id,user_id,consent,note,simulated_reference,official_url,status,created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (scan_id, user_id, 1, note[:2000], reference, config.NCCIA_OFFICIAL_URL, "simulated", created_at),
    ).lastrowid
    audit.append(conn, f"user:{user_id}", "nccia_report_reviewed_simulated",
                 f"scan:{scan_id}", {"report_id": report_id, "reference": reference})
    conn.commit()
    return {
        "id": report_id, "simulated_reference": reference,
        "official_url": config.NCCIA_OFFICIAL_URL, "status": "simulated",
        "created_at": created_at,
        "notice": "Simulated only. No complaint or private evidence was transmitted.",
    }
