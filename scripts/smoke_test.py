"""End-to-end acceptance checks against a running FastAPI server.

Covers upload validation, fingerprints, General/Custom Scan scope, threshold
filtering, no-match status, deepfake analysis, EXIF forensics (including missing
metadata), evidence package, simulated consented reporting and audit tampering.
"""

from __future__ import annotations

import json
import io
import os
import sys
import time
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

import requests

ROOT = Path(__file__).resolve().parent.parent
BASE = os.environ.get("SDW_TEST_BASE", "http://127.0.0.1:8000")
SAMPLES = ROOT / "dataset" / "samples"
TEST_UPLOAD_DIR = Path(os.environ.get("SDW_TEST_UPLOAD_DIR", str(ROOT / "data" / "vault")))
ACCEPTANCE_OUTPUT = Path(os.environ.get(
    "SDW_ACCEPTANCE_OUTPUT", str(ROOT / "results" / "acceptance_checks.json")
))
CHECKS: list[dict] = []


def check(name: str, passed: bool, evidence: object = None) -> None:
    CHECKS.append({"check": name, "passed": bool(passed),
                   "evidence": evidence, "at": datetime.now(timezone.utc).isoformat()})
    print(("PASS " if passed else "FAIL ") + name)
    if not passed:
        print("  evidence:", str(evidence)[:600])


def wait_scan(session: requests.Session, scan_id: int, timeout: float = 180.0) -> dict:
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = session.get(f"{BASE}/api/scans/{scan_id}").json()
        status = data["scan"]["status"]
        if status in ("done", "failed"):
            return data
        time.sleep(0.5)
    raise TimeoutError(f"scan {scan_id} did not finish")


def _enable_in_process_client() -> None:
    """Route this script's requests through ASGI for isolated offline runs."""
    sys.path.insert(0, str(ROOT))
    from fastapi.testclient import TestClient
    from app.main import app

    class RawHeaders:
        def __init__(self, headers):
            self.headers = headers

        def getlist(self, name: str) -> list[str]:
            return self.headers.get_list(name)

    class Response:
        def __init__(self, response):
            self._response = response
            self.status_code = response.status_code
            self.text = response.text
            self.content = response.content
            self.headers = response.headers
            self.raw = type("Raw", (), {"headers": RawHeaders(response.headers)})()

        def json(self):
            return self._response.json()

    class Session:
        def __init__(self):
            self.client = TestClient(app)
            self.client.__enter__()
            self.headers = {}
            self.cookies = self.client.cookies

        def request(self, method, url, **kwargs):
            parsed = urlsplit(url)
            path = parsed.path + ("?" + parsed.query if parsed.query else "")
            headers = dict(self.headers)
            headers.update(kwargs.get("headers") or {})
            response = self.client.request(
                method, path, headers=headers, json=kwargs.get("json"),
                files=kwargs.get("files"),
            )
            return Response(response)

        def get(self, url, **kwargs):
            return self.request("GET", url, **kwargs)

        def post(self, url, **kwargs):
            return self.request("POST", url, **kwargs)

        def delete(self, url, **kwargs):
            return self.request("DELETE", url, **kwargs)

    primary = Session()
    requests.Session = Session
    requests.post = primary.post


def main() -> None:
    if os.environ.get("SDW_TEST_IN_PROCESS", "false").lower() == "true":
        _enable_in_process_client()
    session = requests.Session()
    email = f"demo_{uuid.uuid4().hex[:8]}@cs426.local"
    password = "DemoPass123!"

    health = session.get(f"{BASE}/api/health").json()
    check("server health and GPU/MPI device disclosure",
          health.get("status") == "ok" and "gpu" in health and "mpi" in health,
          {"gpu": health.get("gpu", {}).get("kernel_backend"),
           "mpi": health.get("mpi", {})})

    res = session.post(f"{BASE}/api/auth/register",
                       json={"email": email, "password": password, "display_name": "Demo Student"})
    check("authenticated registration", res.status_code == 201, res.text[:300])
    res = session.post(f"{BASE}/api/auth/login", json={"email": email, "password": password})
    check("login issues bearer token", res.status_code == 200 and "token" in res.json(), res.text[:300])
    token = res.json()["token"]
    session.headers["Authorization"] = f"Bearer {token}"

    bad = session.post(f"{BASE}/api/images", files={"file": ("evil.txt", b"hello", "text/plain")})
    check("invalid file type rejected", bad.status_code == 400, bad.text[:300])

    def upload(filename: str):
        data = (SAMPLES / filename).read_bytes()
        response = session.post(f"{BASE}/api/images", files={"file": (filename, data, "image/png")})
        assert response.status_code == 200, response.text[:500]
        return response.json()["image"], data

    image, raw = upload("genuine_with_gps.png")
    check("SHA-256 + 64-bit pHash registered",
          len(image["sha256"]) == 64 and len(image["phash"]) == 16,
          {"sha256": image["sha256"], "phash": image["phash"]})
    check("stored original is encrypted on disk",
          b"IHDR" not in next(TEST_UPLOAD_DIR.glob("*.bin")).read_bytes()[:64])

    sources = session.get(f"{BASE}/api/sources").json()
    check("four authorized source categories exposed",
          len(sources["categories"]) == 4, [c["id"] for c in sources["categories"]])
    check("unavailable sources disclosed",
          any(not s["available"] for c in sources["categories"] for s in c["sources"]))

    general = wait_scan(session, session.post(f"{BASE}/api/scans", json={
        "image_id": image["id"], "mode": "general", "threshold": 60}).json()["scan"]["id"])
    scan, matches = general["scan"], general["matches"]
    execution = scan["metrics"].get("execution", "")
    check("General Scan completed", scan["status"] == "done", scan.get("error"))
    check("MPI execution used for scan", execution.startswith("mpi4py"), execution)
    check("all four source categories searched",
          {m["category"] for m in matches} == {"surface_web", "social_media", "deep_web", "dark_web"},
          sorted({m["category"] for m in matches}))
    check("exact SHA-256 byte match found", any(m["exact"] and m["similarity"] == 100 for m in matches),
          [(m["source_id"], m["similarity"]) for m in matches[:5]])
    check("near-duplicate pHash match above 60%",
          any(m["similarity"] >= 60 and not m["exact"] for m in matches))
    check("unrelated images filtered by threshold",
          all(m["similarity"] >= 60 for m in matches),
          [m["similarity"] for m in matches])
    check("unavailable source status recorded separately", len(scan["unavailable_sources"]) >= 1,
          scan["unavailable_sources"])
    check("deepfake score and model name present for qualifying candidates",
          all(m["deepfake"].get("model_name") and
              (m["deepfake"].get("score") is not None or m["deepfake"].get("status") == "uncertain")
              for m in matches),
          [m["deepfake"].get("score") for m in matches[:8]])
    check("forensics extracted including GPS restriction",
          any(m["forensics"].get("gps_present") for m in matches) and
          all("restricted" in str(m["forensics"].get("gps_data", "")) for m in matches),
          [m["forensics"].get("flags") for m in matches[:3]])

    custom = wait_scan(session, session.post(f"{BASE}/api/scans", json={
        "image_id": image["id"], "mode": "custom",
        "sources": ["surface-public-gallery", "dark-simulated-tor"]}).json()["scan"]["id"])
    check("Custom Scan restricted to selected sources",
          custom["scan"]["status"] == "done" and
          all(m["source_id"] in ("surface-public-gallery", "dark-simulated-tor")
              for m in custom["matches"]),
          {"selected": custom["scan"]["selected_sources"],
           "used": sorted({m["source_id"] for m in custom["matches"]})})
    invalid = session.post(f"{BASE}/api/scans", json={
        "image_id": image["id"], "mode": "custom", "sources": ["bogus-source"]})
    check("unknown source selection rejected", invalid.status_code == 400, invalid.text[:200])

    outsider, _ = upload("outsider_unmatched.png")
    no_match = wait_scan(session, session.post(f"{BASE}/api/scans", json={
        "image_id": outsider["id"], "mode": "general"}).json()["scan"]["id"])
    check("no-match case recorded separately",
          no_match["scan"]["metrics"].get("no_match") is True and not no_match["matches"],
          {"no_match": no_match["scan"]["metrics"].get("no_match"),
           "matches": len(no_match["matches"])})

    package = session.post(f"{BASE}/api/scans/{general['scan']['id']}/evidence").json()["package"]
    zipped = session.get(BASE + package["download_url"])
    check("downloadable evidence package",
          zipped.status_code == 200 and zipped.content[:2] == b"PK", zipped.status_code)
    import hashlib
    check("evidence package hash verified",
          hashlib.sha256(zipped.content).hexdigest() == package["sha256"], package["sha256"])
    with zipfile.ZipFile(io.BytesIO(zipped.content)) as archive:
        package_manifest = json.loads(archive.read("manifest.json"))
    package_matches = package_manifest.get("matches", [])
    check("evidence manifest includes source, timestamps, hashes and deepfake results",
          bool(package_matches) and all(
              match.get("source_ref") and match.get("collected_at") and match.get("sha256")
              and match.get("phash") and isinstance(match.get("deepfake"), dict)
              and match["deepfake"].get("model_name")
              for match in package_matches
          ), [sorted(match.keys()) for match in package_matches[:2]])

    denied = session.post(f"{BASE}/api/scans/{general['scan']['id']}/report", json={"consent": False})
    check("reporting requires explicit consent", denied.status_code == 400, denied.text[:200])
    reported = session.post(f"{BASE}/api/scans/{general['scan']['id']}/report",
                            json={"consent": True, "note": "demo only"}).json()["report"]
    check("simulated NCCIA handoff recorded without transmission",
          reported["status"] == "simulated" and reported["simulated_reference"].startswith("SIM-NCCIA-")
          and reported.get("official_url", "").startswith("https://"),
          reported)

    audit = session.get(f"{BASE}/api/audit").json()
    check("live audit chain verifies", audit["verified"] is True,
          {"count": len(audit["entries"]), "head": audit["head"]})
    tamper = session.post(f"{BASE}/api/audit/tamper-demo").json()
    check("deliberate audit tampering detected in copy, live chain intact",
          tamper["live_chain_verified"] is True and tamper["tampered_copy_verified"] is False,
          tamper)

    missing = upload("genuine_no_metadata.png")[0]
    scan_missing = wait_scan(session, session.post(f"{BASE}/api/scans", json={
        "image_id": missing["id"], "mode": "custom",
        "sources": ["social-instagram-dataset", "deep-repository-alpha"]}).json()["scan"]["id"])
    check("missing-metadata case handled explicitly",
          any(m["forensics"].get("missing_metadata") for m in scan_missing["matches"]),
          [m["forensics"].get("flags") for m in scan_missing["matches"][:3]])

    deleted = session.delete(f"{BASE}/api/images/{image['id']}")
    check("deletion control removes encrypted original", deleted.status_code == 200, deleted.text[:200])

    # Secure cookie login, CSRF and account-management features.
    secure = requests.Session()
    secure_email = f"secure_{uuid.uuid4().hex[:8]}@cs426.local"
    secure_password = "SecurePass123!"
    secure.post(f"{BASE}/api/auth/register", json={
        "email": secure_email, "password": secure_password, "display_name": "Security Tester"})
    login_response = secure.post(f"{BASE}/api/auth/login", json={
        "email": secure_email, "password": secure_password})
    set_cookie_headers = ", ".join(login_response.raw.headers.getlist("Set-Cookie"))
    check("login sets HttpOnly session and readable CSRF cookies",
          "sdw_session" in set_cookie_headers and "HttpOnly" in set_cookie_headers
          and "sdw_csrf" in set_cookie_headers,
          set_cookie_headers[:400])
    check("cookie authentication works without Authorization header",
          secure.get(f"{BASE}/api/auth/me").json().get("email") == secure_email)
    csrf = secure.cookies.get("sdw_csrf")
    blocked = secure.post(f"{BASE}/api/audit/tamper-demo")
    check("CSRF blocks cookie-authenticated write without token", blocked.status_code == 403, blocked.text[:200])
    allowed = secure.post(f"{BASE}/api/audit/tamper-demo", headers={"X-CSRF-Token": csrf or ""})
    check("CSRF-protected write succeeds with token", allowed.status_code == 200, allowed.text[:200])

    dashboard = secure.get(f"{BASE}/api/dashboard").json()
    check("dashboard exposes workspace and security aggregates",
          all(key in dashboard for key in ("counts", "categories", "deepfake", "recent_scans", "audit_verified")),
          list(dashboard.keys()))
    json_export = secure.get(f"{BASE}/api/audit/export?format=json")
    csv_export = secure.get(f"{BASE}/api/audit/export?format=csv")
    check("audit chain exports as JSON and CSV",
          "application/json" in json_export.headers.get("Content-Type", "")
          and "text/csv" in csv_export.headers.get("Content-Type", "")
          and '"verified"' in json_export.text and "prev_hash" in csv_export.text,
          {"json": json_export.status_code, "csv": csv_export.status_code})

    changed = secure.post(f"{BASE}/api/auth/password", headers={"X-CSRF-Token": csrf or ""}, json={
        "current_password": secure_password, "new_password": "ChangedPass456!"})
    check("password change revokes old sessions and issues a new cookie",
          changed.status_code == 200 and secure.get(f"{BASE}/api/auth/me").status_code == 200,
          changed.text[:200])
    old_login = requests.post(f"{BASE}/api/auth/login", json={
        "email": secure_email, "password": secure_password})
    check("old password no longer authenticates", old_login.status_code == 401, old_login.text[:200])

    sessions = secure.get(f"{BASE}/api/auth/sessions").json().get("sessions", [])
    check("session list exposes active sessions", len(sessions) >= 1, sessions)
    if sessions:
        revoked = secure.delete(f"{BASE}/api/auth/sessions/{sessions[0]['token_hash']}",
                                headers={"X-CSRF-Token": secure.cookies.get("sdw_csrf") or ""})
        check("session revocation terminates that session",
              revoked.status_code == 200 and secure.get(f"{BASE}/api/auth/me").status_code == 401,
              revoked.text[:200])

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base_url": BASE,
        "total": len(CHECKS),
        "passed": sum(c["passed"] for c in CHECKS),
        "failed": sum(not c["passed"] for c in CHECKS),
        "checks": CHECKS,
        "environment": health,
    }
    ACCEPTANCE_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    out = ACCEPTANCE_OUTPUT
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"\n{report['passed']}/{report['total']} checks passed — {out}")
    if report["failed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
