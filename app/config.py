"""Central configuration for SecureDigitalWallet.

All paths are relative to the project root so the app can be started from
any working directory. Secrets are read from the environment; the development
default is intentionally obvious and must be overridden for real deployments.
"""

from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("SDW_DATA_DIR", str(BASE_DIR / "data"))).expanduser().resolve()
DB_PATH = Path(os.environ.get("SDW_DB_PATH", str(DATA_DIR / "wallet.db"))).expanduser().resolve()
SOURCE_DIR = Path(os.environ.get("SDW_SOURCE_DIR", str(BASE_DIR / "data" / "sources"))).expanduser().resolve()
UPLOAD_DIR = Path(os.environ.get("SDW_UPLOAD_DIR", str(DATA_DIR / "vault"))).expanduser().resolve()
EVIDENCE_DIR = Path(os.environ.get("SDW_EVIDENCE_DIR", str(DATA_DIR / "evidence"))).expanduser().resolve()
MODEL_DIR = BASE_DIR / "models"
RESULTS_DIR = BASE_DIR / "results"
DOCS_DIR = BASE_DIR / "docs"
STATIC_DIR = BASE_DIR / "static"

for _directory in (DATA_DIR, DB_PATH.parent, SOURCE_DIR, UPLOAD_DIR, EVIDENCE_DIR, MODEL_DIR, RESULTS_DIR):
    _directory.mkdir(parents=True, exist_ok=True)

SECRET_KEY = os.environ.get("SDW_SECRET_KEY", "CS426-DEMO-KEY-change-me-before-real-use")
ENVIRONMENT = os.environ.get("SDW_ENVIRONMENT", "development").lower()
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp"}
MAX_UPLOAD_BYTES = int(os.environ.get("SDW_MAX_UPLOAD_BYTES", 10 * 1024 * 1024))
MATCH_THRESHOLD = float(os.environ.get("SDW_MATCH_THRESHOLD", "60.0"))
SESSION_TTL_SECONDS = int(os.environ.get("SDW_SESSION_TTL", str(8 * 3600)))

# Browser session cookies replace the legacy localStorage bearer token in the UI.
SESSION_COOKIE = "sdw_session"
CSRF_COOKIE = "sdw_csrf"
COOKIE_SECURE = os.environ.get("SDW_COOKIE_SECURE", "false").lower() == "true"
COOKIE_SAMESITE = os.environ.get("SDW_COOKIE_SAMESITE", "lax")
LOGIN_MAX_FAILURES = int(os.environ.get("SDW_LOGIN_MAX_FAILURES", "5"))
LOGIN_LOCKOUT_SECONDS = int(os.environ.get("SDW_LOGIN_LOCKOUT_SECONDS", "900"))
DEMO_MODE = os.environ.get("SDW_DEMO_MODE", "false").lower() == "true"

# Number of MPI ranks used by interactive scans. Benchmarks explicitly override this.
MPI_RANKS = int(os.environ.get("SDW_MPI_RANKS", "4"))
MPIEXEC = os.environ.get("SDW_MPIEXEC", "mpiexec")

GPU_INFERENCE_THRESHOLD = float(os.environ.get("SDW_DEEPFAKE_THRESHOLD", "55.0"))
ALLOW_GPS_IN_EVIDENCE = os.environ.get("SDW_ALLOW_GPS_IN_EVIDENCE", "false").lower() == "true"
NCCIA_OFFICIAL_URL = os.environ.get("SDW_NCCIA_URL", "https://www.nccia.gov.pk/")

GENESIS_HASH = "0" * 64


def validate_runtime_config() -> None:
    """Fail closed when production is started with development credentials."""
    if ENVIRONMENT == "production":
        if len(SECRET_KEY) < 32 or SECRET_KEY == "CS426-DEMO-KEY-change-me-before-real-use":
            raise RuntimeError("Set SDW_SECRET_KEY to a generated secret of at least 32 characters")
        if not COOKIE_SECURE:
            raise RuntimeError("Set SDW_COOKIE_SECURE=true for production HTTPS deployments")
