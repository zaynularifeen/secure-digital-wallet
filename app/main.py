"""FastAPI application: secure vault, distributed scan orchestration and reporting."""

from __future__ import annotations

import csv
import hmac
import io
import json
import shutil
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__, audit, config, db, evidence, fingerprints, forensics, gpu_detect, mpi_search, security, sources

app = FastAPI(title="SecureDigitalWallet", version=__version__,
              description="CS426 Assignment 3 — MPI search, CUDA deepfake analysis and hash-linked audit")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


@app.on_event("startup")
def startup() -> None:
    config.validate_runtime_config()
    db.init_db()


# --------------------------------------------------------------------------- helpers
def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.client.host if request.client else "unknown"


def _auth_token(request: Request) -> tuple[str | None, str]:
    """Return (token, source). Bearer tokens keep scripted API clients working."""
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        return header[7:].strip(), "bearer"
    cookie = request.cookies.get(config.SESSION_COOKIE)
    if cookie:
        return cookie, "cookie"
    return None, "none"


def _require_csrf(request: Request, token_source: str) -> None:
    """Cookie-authenticated writes must echo the HMAC-derived CSRF cookie."""
    if token_source != "cookie":
        return
    token = request.cookies.get(config.SESSION_COOKIE, "")
    provided = request.headers.get("x-csrf-token") or request.headers.get("x-csrftoken")
    if not security.csrf_matches(token, provided):
        raise HTTPException(403, "CSRF token missing or invalid")


def _set_session_cookies(response: Response, token: str) -> None:
    common = {
        "max_age": config.SESSION_TTL_SECONDS,
        "path": "/",
        "secure": config.COOKIE_SECURE,
        "samesite": config.COOKIE_SAMESITE,
    }
    response.set_cookie(config.SESSION_COOKIE, token, httponly=True, **common)
    response.set_cookie(config.CSRF_COOKIE, security.csrf_for_token(token), httponly=False, **common)


def _clear_session_cookies(response: Response) -> None:
    response.delete_cookie(config.SESSION_COOKIE, path="/")
    response.delete_cookie(config.CSRF_COOKIE, path="/")


def _user(request: Request):
    token, source = _auth_token(request)
    with db.db() as conn:
        user = security.user_for_token(conn, token)
        if not user:
            raise HTTPException(401, "Authentication required")
        security.touch_session(conn, token)
        result = dict(user)
        result["_auth_source"] = source
        return result


def _scan_out(row) -> dict:
    return {
        "id": row["id"], "image_id": row["image_id"], "mode": row["mode"],
        "selected_sources": json.loads(row["selected_sources"]),
        "unavailable_sources": json.loads(row["unavailable"] or "[]"),
        "threshold": row["threshold"], "status": row["status"], "progress": row["progress"],
        "mpi_ranks": row["mpi_ranks"], "metrics": json.loads(row["metrics"] or "{}"),
        "error": row["error"], "started_at": row["started_at"], "finished_at": row["finished_at"],
    }


def _image_out(row) -> dict:
    return {
        "id": row["id"], "filename": row["filename"], "content_type": row["content_type"],
        "sha256": row["sha256"], "phash": row["phash"], "size": row["size"],
        "format": row["format"], "width": row["width"], "height": row["height"],
        "created_at": row["created_at"],
    }


def _match_out(row) -> dict:
    return {
        "id": row["id"], "source_id": row["source_id"], "category": row["category"],
        "source_name": row["source_name"], "source_ref": row["source_ref"], "url": row["url"],
        "similarity": row["similarity"], "exact": bool(row["exact"]),
        "sha256": row["sha256"], "phash": row["phash"],
        "collected_at": row["collected_at"], "created_at": row["created_at"],
        "label": row["label"] if "label" in row.keys() else None,
        "deepfake": json.loads(row["deepfake"] or "{}"),
        "forensics": json.loads(row["forensics"] or "{}"),
    }


# --------------------------------------------------------------------------- schemas
class RegisterIn(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    display_name: str | None = None


class LoginIn(BaseModel):
    email: str
    password: str


class ScanIn(BaseModel):
    image_id: int
    mode: str = "general"
    sources: list[str] | None = None
    threshold: float | None = None
    mpi_ranks: int | None = Field(default=None, ge=1, le=8)


class EvidenceIn(BaseModel):
    pass


class ReportIn(BaseModel):
    consent: bool = False
    note: str = ""


class PasswordChangeIn(BaseModel):
    current_password: str
    new_password: str = Field(min_length=8, max_length=128)


# --------------------------------------------------------------------------- auth
@app.post("/api/auth/register", status_code=201)
def register(payload: RegisterIn, request: Request):
    email = payload.email.strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise HTTPException(400, "A valid email address is required")
    if not security.password_is_strong(payload.password):
        raise HTTPException(400, "Password must be 8+ characters with upper, lower and numeric characters")
    salt, digest = security.hash_password(payload.password)
    with db.db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise HTTPException(409, "Email already registered")
        user_id = conn.execute(
            """INSERT INTO users(email,display_name,salt,password_hash,created_at,password_changed_at)
               VALUES (?,?,?,?,?,?)""",
            (email, payload.display_name or email.split("@")[0], salt, digest, _now(), _now()),
        ).lastrowid
        security.record_auth_event(conn, email, "registered", user_id=user_id,
                                   ip=_client_ip(request), user_agent=request.headers.get("user-agent"))
        audit.append(conn, email, "user_registered", f"user:{user_id}", {"email": email})
        conn.commit()
    return {"user_id": user_id, "email": email, "password_policy": "8+ chars, upper/lower/numeric"}


@app.post("/api/auth/login")
def login(payload: LoginIn, request: Request):
    email = payload.email.strip().lower()
    user_agent = request.headers.get("user-agent", "")
    with db.db() as conn:
        row = conn.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
        remaining = security.login_lock_remaining(row)
        if remaining:
            security.record_auth_event(conn, email, "login_blocked", user_id=row["id"],
                                       detail=f"locked_for={remaining}s", ip=_client_ip(request),
                                       user_agent=user_agent)
            raise HTTPException(429, f"Too many failed attempts. Try again in {remaining} seconds")
        if not row or not security.verify_password(payload.password, row["salt"], row["password_hash"]):
            left = security.register_failed_login(conn, row)
            detail = f"{left} attempt(s) remaining" if left else "account temporarily locked"
            raise HTTPException(401, f"Invalid email or password. {detail}")
        security.clear_login_failures(conn, row["id"])
        token = security.create_session(conn, row["id"], user_agent)
        security.record_auth_event(conn, email, "login_succeeded", user_id=row["id"],
                                   ip=_client_ip(request), user_agent=user_agent)
        audit.append(conn, row["email"], "user_login", f"user:{row['id']}",
                     {"method": "httpOnly-cookie + bearer-for-api"})
        user = {"id": row["id"], "email": row["email"], "display_name": row["display_name"]}
    response = JSONResponse({"token": token, "user": user, "auth_method": "cookie+ bearer-compatible"})
    _set_session_cookies(response, token)
    return response


@app.get("/api/auth/me")
def me(request: Request):
    user = _user(request)
    return {"id": user["id"], "email": user["email"], "display_name": user["display_name"],
            "auth_method": user.get("_auth_source", "none")}


@app.post("/api/auth/logout")
def logout(request: Request):
    token, source = _auth_token(request)
    _require_csrf(request, source)
    with db.db() as conn:
        user = security.user_for_token(conn, token)
        security.delete_session(conn, token)
        if user:
            security.record_auth_event(conn, user["email"], "logout", user_id=user["id"])
    response = JSONResponse({"ok": True})
    _clear_session_cookies(response)
    return response


@app.get("/api/auth/sessions")
def list_sessions(request: Request):
    user = _user(request)
    with db.db() as conn:
        sessions = security.list_sessions(conn, user["id"])
    return {"sessions": sessions, "policy": {
        "ttl_seconds": config.SESSION_TTL_SECONDS,
        "max_failed_logins": config.LOGIN_MAX_FAILURES,
        "lockout_seconds": config.LOGIN_LOCKOUT_SECONDS,
    }}


@app.delete("/api/auth/sessions/{token_hash}")
def revoke_session(token_hash: str, request: Request):
    user = _user(request)
    token, source = _auth_token(request)
    _require_csrf(request, source)
    with db.db() as conn:
        if not security.revoke_session(conn, user["id"], token_hash):
            raise HTTPException(404, "Session not found")
        security.record_auth_event(conn, user["email"], "session_revoked", user_id=user["id"],
                                   detail=token_hash[:12])
        audit.append(conn, user["email"], "session_revoked", f"session:{token_hash[:12]}", {})
    return {"ok": True, "revoked": token_hash[:12]}


@app.post("/api/auth/password")
def change_password(payload: PasswordChangeIn, request: Request):
    user = _user(request)
    token, source = _auth_token(request)
    _require_csrf(request, source)
    if not security.password_is_strong(payload.new_password):
        raise HTTPException(400, "New password must be 8+ characters with upper, lower and numeric characters")
    with db.db() as conn:
        row = conn.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        if not security.verify_password(payload.current_password, row["salt"], row["password_hash"]):
            security.register_failed_login(conn, row)
            raise HTTPException(401, "Current password is incorrect")
        salt, digest = security.hash_password(payload.new_password)
        conn.execute("UPDATE users SET salt=?, password_hash=?, password_changed_at=?, failed_attempts=0, locked_until=NULL WHERE id=?",
                     (salt, digest, _now(), user["id"]))
        security.revoke_all_sessions(conn, user["id"])
        new_token = security.create_session(conn, user["id"], request.headers.get("user-agent", ""))
        security.record_auth_event(conn, user["email"], "password_changed", user_id=user["id"])
        audit.append(conn, user["email"], "password_changed", f"user:{user['id']}", {})
    response = JSONResponse({"ok": True, "message": "Password changed; other sessions were revoked."})
    _set_session_cookies(response, new_token)
    return response


# --------------------------------------------------------------------------- system
@app.get("/health", include_in_schema=False)
@app.get("/api/health")
def health():
    with db.db() as conn:
        audit_ok = audit.verify(conn)["verified"]
    return {
        "status": "ok", "version": __version__,
        "mpi": {
            "available": mpi_search.MPI_AVAILABLE and shutil.which(config.MPIEXEC) is not None,
            "executable": config.MPIEXEC,
            "configured_ranks": config.MPI_RANKS,
        },
        "gpu": gpu_detect.device_info(),
        "audit_verified": audit_ok,
        "match_threshold": config.MATCH_THRESHOLD,
        "demo_mode": config.DEMO_MODE,
        "login_policy": {
            "cookie_auth": True,
            "csrf_protected": True,
            "max_failed_logins": config.LOGIN_MAX_FAILURES,
            "lockout_seconds": config.LOGIN_LOCKOUT_SECONDS,
        },
        "note": "Authorized/simulated sources only; coverage is not exhaustive.",
    }


@app.get("/api/sources")
def list_sources(request: Request):
    _user(request)
    return sources.registry()


# --------------------------------------------------------------------------- vault
@app.post("/api/images")
async def upload_image(request: Request, file: UploadFile = File(...)):
    user = _user(request)
    _require_csrf(request, user.get("_auth_source", "none"))
    data = await file.read()
    try:
        fingerprints.validate_upload(file.filename or "upload", file.content_type, data)
        fp = fingerprints.fingerprints_from_bytes(data)
    except ValueError as exc:
        raise HTTPException(400, str(exc))

    blob_path = config.UPLOAD_DIR / f"{uuid.uuid4().hex}.bin"
    blob_path.write_bytes(security.encrypt_bytes(data))
    with db.db() as conn:
        image_id = conn.execute(
            """INSERT INTO images(user_id,filename,content_type,size,sha256,phash,width,height,format,enc_path,created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (user["id"], Path(file.filename or "upload").name[:200], file.content_type or "application/octet-stream",
             fp.size, fp.sha256, fp.phash, fp.width, fp.height, fp.format, str(blob_path), _now()),
        ).lastrowid
        audit.append(conn, user["email"], "image_registered", f"image:{image_id}",
                     {"sha256": fp.sha256, "phash": fp.phash, "size": fp.size})
        conn.commit()
        row = conn.execute("SELECT * FROM images WHERE id=?", (image_id,)).fetchone()
    return {"image": _image_out(row)}


@app.get("/api/images")
def list_images(request: Request):
    user = _user(request)
    with db.db() as conn:
        rows = conn.execute("SELECT * FROM images WHERE user_id=? ORDER BY id DESC", (user["id"],)).fetchall()
    return {"images": [_image_out(r) for r in rows]}


@app.delete("/api/images/{image_id}")
def delete_image(image_id: int, request: Request):
    user = _user(request)
    _require_csrf(request, user.get("_auth_source", "none"))
    with db.db() as conn:
        row = conn.execute("SELECT * FROM images WHERE id=? AND user_id=?", (image_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(404, "Image not found")
        Path(row["enc_path"]).unlink(missing_ok=True)
        conn.execute("DELETE FROM images WHERE id=?", (image_id,))
        audit.append(conn, user["email"], "image_deleted", f"image:{image_id}", {})
        conn.commit()
    return {"ok": True}


@app.get("/api/images/{image_id}/download")
def download_original(image_id: int, request: Request):
    user = _user(request)
    with db.db() as conn:
        row = conn.execute("SELECT * FROM images WHERE id=? AND user_id=?", (image_id, user["id"])).fetchone()
    if not row:
        raise HTTPException(404, "Image not found")
    data = security.decrypt_bytes(Path(row["enc_path"]).read_bytes())
    return JSONResponse({"filename": row["filename"], "size": len(data),
                         "base64": __import__("base64").b64encode(data).decode()})


# --------------------------------------------------------------------------- scans
def _process_scan(scan_id: int, job: dict, ranks: int) -> None:
    """Background worker: MPI search -> CUDA/CPU analysis -> EXIF -> persistence."""
    try:
        with db.db() as conn:
            conn.execute("UPDATE scans SET progress=10 WHERE id=?", (scan_id,))
            conn.commit()
        result = mpi_search.run_job(job, ranks)
        with db.db() as conn:
            conn.execute("UPDATE scans SET progress=55, unavailable=?, metrics=? WHERE id=?",
                         (json.dumps(result.get("unavailable_sources", [])),
                          json.dumps(result.get("metrics", {})), scan_id))
            conn.commit()

        matches = result.get("matches", [])
        total = max(1, len(matches))
        for index, match in enumerate(matches):
            deepfake = {"status": "pending"}
            path = Path(match.get("candidate_path", ""))
            try:
                if path.exists():
                    deepfake = gpu_detect.detect_image(path.read_bytes())
                else:
                    deepfake = {"status": "unsupported", "score": None, "label": "file unavailable",
                                "uncertain": True, "model_name": gpu_detect.MODEL_NAME}
            except Exception as exc:
                deepfake = {"status": "uncertain", "score": None, "label": "analysis failed",
                            "uncertain": True, "error": str(exc)[:300],
                            "model_name": gpu_detect.MODEL_NAME}
            fore = forensics.extract(match)
            with db.db() as conn:
                conn.execute(
                    """INSERT INTO matches(scan_id,source_id,category,source_name,source_ref,url,candidate_path,
                       sha256,phash,similarity,exact,collected_at,created_at,deepfake,forensics,label)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (scan_id, match["source_id"], match["category"], match["source_name"],
                     match["source_ref"], match["url"], match.get("candidate_path", ""),
                     match["sha256"], match["phash"], match["similarity"], int(match["exact"]),
                     match.get("collected_at", ""), match.get("created_at", _now()),
                     json.dumps(deepfake), json.dumps(fore), match.get("label", "")),
                )
                conn.commit()
            with db.db() as conn:
                conn.execute("UPDATE scans SET progress=? WHERE id=?",
                             (55 + int(40 * (index + 1) / total), scan_id))
                conn.commit()

        with db.db() as conn:
            metrics = json.loads(conn.execute("SELECT metrics FROM scans WHERE id=?", (scan_id,)).fetchone()["metrics"])
            metrics["deepfake_analysed"] = len(matches)
            metrics["no_match"] = result.get("no_match", False)
            metrics["disclaimer"] = result.get("disclaimer", "")
            conn.execute(
                "UPDATE scans SET status='done', progress=100, metrics=?, finished_at=? WHERE id=?",
                (json.dumps(metrics), _now(), scan_id),
            )
            audit.append(conn, "system", "scan_completed", f"scan:{scan_id}",
                         {"mode": job["mode"], "selected_sources": job["selected_sources"],
                          "matches": len(matches), "mpi_ranks": ranks,
                          "execution": result.get("metrics", {}).get("execution")})
            conn.commit()
    except Exception as exc:
        with db.db() as conn:
            conn.execute("UPDATE scans SET status='failed', progress=100, error=?, finished_at=? WHERE id=?",
                         (str(exc)[:1000], _now(), scan_id))
            audit.append(conn, "system", "scan_failed", f"scan:{scan_id}", {"error": str(exc)[:500]})
            conn.commit()


@app.post("/api/scans")
def start_scan(payload: ScanIn, request: Request):
    user = _user(request)
    _require_csrf(request, user.get("_auth_source", "none"))
    with db.db() as conn:
        image = conn.execute("SELECT * FROM images WHERE id=? AND user_id=?",
                             (payload.image_id, user["id"])).fetchone()
        if not image:
            raise HTTPException(404, "Registered image not found")
    threshold = config.MATCH_THRESHOLD if payload.threshold is None else float(payload.threshold)
    if not 0 <= threshold <= 100:
        raise HTTPException(400, "threshold must be between 0 and 100")
    ranks = payload.mpi_ranks or config.MPI_RANKS
    query = {"sha256": image["sha256"], "phash": image["phash"], "threshold": threshold}
    try:
        job = sources.prepare_job(payload.mode, payload.sources, query, ranks)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    with db.db() as conn:
        scan_id = conn.execute(
            """INSERT INTO scans(user_id,image_id,mode,selected_sources,unavailable,threshold,status,progress,
               mpi_ranks,metrics,started_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (user["id"], image["id"], payload.mode, json.dumps(job["selected_sources"]),
             json.dumps(job["unavailable_sources"]), threshold, "running", 0, ranks, "{}", _now()),
        ).lastrowid
        audit.append(conn, user["email"], "scan_started", f"scan:{scan_id}",
                     {"mode": payload.mode, "sources": job["selected_sources"], "threshold": threshold})
        conn.commit()
        row = conn.execute("SELECT * FROM scans WHERE id=?", (scan_id,)).fetchone()
    threading.Thread(target=_process_scan, args=(scan_id, job, ranks), daemon=True).start()
    return {"scan": _scan_out(row)}


@app.get("/api/scans")
def list_scans(request: Request):
    user = _user(request)
    with db.db() as conn:
        rows = conn.execute("SELECT * FROM scans WHERE user_id=? ORDER BY id DESC", (user["id"],)).fetchall()
    return {"scans": [_scan_out(r) for r in rows]}


@app.get("/api/scans/{scan_id}")
def get_scan(scan_id: int, request: Request):
    user = _user(request)
    with db.db() as conn:
        row = conn.execute("SELECT * FROM scans WHERE id=? AND user_id=?", (scan_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(404, "Scan not found")
        matches = conn.execute("SELECT * FROM matches WHERE scan_id=? ORDER BY similarity DESC",
                               (scan_id,)).fetchall()
    return {"scan": _scan_out(row), "matches": [_match_out(m) for m in matches]}


# --------------------------------------------------------------------------- evidence & reporting
@app.post("/api/scans/{scan_id}/evidence")
def create_evidence(scan_id: int, request: Request):
    user = _user(request)
    _require_csrf(request, user.get("_auth_source", "none"))
    with db.db() as conn:
        return {"package": evidence.build_package(conn, user["id"], scan_id)}


@app.get("/api/evidence/{package_id}/download")
def download_evidence(package_id: int, request: Request):
    user = _user(request)
    with db.db() as conn:
        row = conn.execute("SELECT * FROM evidence_packages WHERE id=? AND user_id=?",
                           (package_id, user["id"])).fetchone()
    if not row or not Path(row["path"]).exists():
        raise HTTPException(404, "Evidence package not found")
    return FileResponse(row["path"], filename=Path(row["path"]).name,
                        media_type="application/zip")


@app.post("/api/scans/{scan_id}/report")
def create_report(scan_id: int, payload: ReportIn, request: Request):
    user = _user(request)
    _require_csrf(request, user.get("_auth_source", "none"))
    try:
        with db.db() as conn:
            return {"report": evidence.simulate_report(conn, user["id"], scan_id,
                                                       payload.consent, payload.note)}
    except (ValueError, LookupError) as exc:
        raise HTTPException(400, str(exc))


# --------------------------------------------------------------------------- integrity
@app.get("/api/audit")
def get_audit(request: Request):
    _user(request)
    with db.db() as conn:
        result = audit.verify(conn)
        rows = conn.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 200").fetchall()
    return {
        "verified": result["verified"], "broken_at": result["broken_at"],
        "reason": result["reason"], "head": result["head"],
        "entries": [{"id": r["id"], "ts": r["ts"], "actor": r["actor"], "action": r["action"],
                     "entity": r["entity"], "details": r["details"],
                     "prev_hash": r["prev_hash"], "record_hash": r["record_hash"]} for r in rows],
    }


@app.post("/api/audit/tamper-demo")
def audit_tamper_demo(request: Request):
    user = _user(request)
    _require_csrf(request, user.get("_auth_source", "none"))
    with db.db() as conn:
        return audit.tamper_demo(conn)


# --------------------------------------------------------------------------- dashboard
@app.get("/api/dashboard")
def dashboard(request: Request):
    user = _user(request)
    with db.db() as conn:
        images = conn.execute("SELECT COUNT(*) AS n FROM images WHERE user_id=?", (user["id"],)).fetchone()["n"]
        scans = conn.execute("SELECT COUNT(*) AS n FROM scans WHERE user_id=?", (user["id"],)).fetchone()["n"]
        completed = conn.execute(
            "SELECT COUNT(*) AS n FROM scans WHERE user_id=? AND status='done'", (user["id"],)
        ).fetchone()["n"]
        match_rows = conn.execute(
            """SELECT m.category, m.similarity, m.exact, m.deepfake FROM matches m
               JOIN scans s ON s.id=m.scan_id WHERE s.user_id=?""", (user["id"],)
        ).fetchall()
        recent = conn.execute(
            "SELECT * FROM scans WHERE user_id=? ORDER BY id DESC LIMIT 6", (user["id"],)
        ).fetchall()
        events = conn.execute(
            """SELECT event, detail, created_at FROM auth_events
               WHERE user_id=? ORDER BY id DESC LIMIT 6""", (user["id"],)
        ).fetchall()
        audit_state = audit.verify(conn)
        sessions = security.list_sessions(conn, user["id"])

    categories: dict[str, int] = {}
    scores: list[float] = []
    for row in match_rows:
        categories[row["category"]] = categories.get(row["category"], 0) + 1
        try:
            score = json.loads(row["deepfake"] or "{}").get("score")
            if isinstance(score, (int, float)):
                scores.append(float(score))
        except (TypeError, ValueError):
            pass
    bands = {
        "low": sum(1 for s in scores if s < 45),
        "uncertain": sum(1 for s in scores if 45 <= s < 60),
        "elevated": sum(1 for s in scores if s >= 60),
    }
    average = round(sum(scores) / len(scores), 1) if scores else None
    return {
        "counts": {
            "images": images, "scans": scans, "completed_scans": completed,
            "matches": len(match_rows), "exact_matches": sum(1 for r in match_rows if r["exact"]),
            "active_sessions": len(sessions),
        },
        "categories": [{"category": key, "count": value} for key, value in sorted(categories.items())],
        "deepfake": {"average_score": average, "bands": bands, "sample_size": len(scores)},
        "recent_scans": [{"id": r["id"], "mode": r["mode"], "status": r["status"],
                          "created_at": r["started_at"]} for r in recent],
        "security_events": [{"event": r["event"], "detail": r["detail"],
                             "created_at": r["created_at"]} for r in events],
        "audit_verified": audit_state["verified"],
    }


def _csv_safe(value: Any) -> str:
    text = "" if value is None else str(value)
    if text[:1] in ("=", "+", "-", "@"):
        text = "'" + text
    return text


@app.get("/api/audit/export")
def export_audit(request: Request, format: str = Query("json", pattern="^(json|csv)$")):
    _user(request)
    with db.db() as conn:
        result = audit.verify(conn)
        rows = conn.execute("SELECT * FROM audit ORDER BY id").fetchall()
    if format == "csv":
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["id", "timestamp", "actor", "action", "entity", "details", "prev_hash", "record_hash"])
        for row in rows:
            writer.writerow([_csv_safe(row[key]) for key in
                             ("id", "ts", "actor", "action", "entity", "details", "prev_hash", "record_hash")])
        return Response(
            buffer.getvalue(), media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="sdw-audit-chain.csv"'},
        )
    payload = {
        "verified": result["verified"], "broken_at": result["broken_at"],
        "reason": result["reason"], "head": result["head"],
        "entries": [dict(row) for row in rows],
    }
    return Response(
        json.dumps(payload, indent=2), media_type="application/json",
        headers={"Content-Disposition": 'attachment; filename="sdw-audit-chain.json"'},
    )


# --------------------------------------------------------------------------- static UI
app.mount("/static", StaticFiles(directory=config.STATIC_DIR), name="static")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return FileResponse(config.STATIC_DIR / "sw.js", media_type="application/javascript")


@app.get("/manifest.webmanifest", include_in_schema=False)
def web_manifest():
    return FileResponse(config.STATIC_DIR / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(config.STATIC_DIR / "index.html")
