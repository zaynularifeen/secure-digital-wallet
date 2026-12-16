# SecureDigitalWallet — CS426 Assignment 3

A secure, web-based digital image vault implementing SHA-256 + 64-bit pHash fingerprints, MPI-distributed candidate search over an authorized/simulated corpus representing four categories (surface web, social media, deep web, dark web), PyTorch deepfake detection with CUDA kernel preprocessing, EXIF forensics, hash-linked audit trail, evidence ZIP packaging, and a simulated, consent-gated NCCIA handoff.

The system is built with **FastAPI** + **HTML/CSS** (no native mobile/desktop wrapper). The fully functional, no-cost setup runs the UI and API together on the local machine. Vercel can host the static interface, but a fully functional public deployment also needs an always-on backend with persistent storage; Vercel static hosting alone is not the whole application. CUDA runs where a supported NVIDIA runtime is available; the included Colab run supplies assignment evidence, not a live service GPU.

---

## Table of Contents

1. [Quick Start](#quick-start)
2. [Features](#features)
3. [Requirements](#requirements)
4. [Installation](#installation)
5. [Configuration](#configuration)
6. [Running the API locally](#running-the-api-locally)
7. [Building the Vercel interface locally](#building-the-vercel-interface-locally)
8. [Temporary public evaluation link](#temporary-public-evaluation-link)
9. [Deployment without a paid service](#deployment-without-a-paid-service)
10. [Acceptance Tests](#acceptance-tests)
11. [Project Structure](#project-structure)
12. [Security and Privacy](#security-and-privacy)
13. [Known Limitations](#known-limitations)

---

## Quick Start (Windows PowerShell)

```powershell
cd "D:\Github Projects\secure-digital-wallet"
python -m venv .venv
\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Generate the deterministic synthetic corpus
python scripts/generate_dataset.py

# Start the FastAPI server
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000

# Open http://127.0.0.1:8000
# API docs: http://127.0.0.1:8000/docs
```

Linux/macOS: replace `Activate.ps1` with `source .venv/bin/activate`.

---

## Features

- **Secure email/password login** with HttpOnly `sdw_session` cookie + readable `sdw_csrf` cookie, `X-CSRF-Token` on all cookie-authenticated writes, login throttling (5 failures → 900s lockout), session listing/revocation, and password change with session revocation
- **Workspace dashboard** with image/scan counts, category charts, deepfake score bands, recent scans feed, and account-activity security events
- **Installable PWA** — web app manifest, 192/512 icons, service worker with offline shell, install prompt via browser menu
- **MPI distributed search** — `mpi4py`, `MPI_Bcast`/`Scatterv`/`Gatherv`/`MPI_Wtime` over four authorized source categories
- **SHA-256 + 64-bit pHash** fingerprints with Hamming similarity threshold (60%)
- **General/Custom Scan** — General searches all authorized categories; Custom restricts to user-selected sources; unavailable sources reported separately
- **PyTorch deepfake detection** — fine-tuned ViT real/fake image classifier (`shivani1511/deepfake-image-detector-new-latest-v2`); strict checkpoint loading; custom CUDA preprocessing kernel with CPU fallback label (`cpu-fallback`)
- **EXIF forensics** — GPS restriction (redacted by default), missing/metadata inconsistency flags, camera model/software extraction
- **Evidence ZIP** — Bundles decrypted original, matched candidates, per-match metadata, audit chain, manifest, and a simulated NCCIA complaint draft (no network submission)
- **Hash-linked audit trail** — `verify()` detects broken links; `tamper_demo()` modifies a temporary copy only; live chain stays valid
- **Simulated, consent-gated NCCIA handoff** — Explicit consent flag produces `SIM-NCCIA-...` reference; nothing is transmitted externally
- **Audit JSON/CSV export** — `/api/audit/export?format=json|csv` with proper content types
- **Production interface** — the same HTML/CSS/JS UI uses the real FastAPI API locally; Vercel static hosting can proxy to an external backend but is not a standalone full-stack deployment.

---

## Features Summary (New in this Assignment)

| Feature | Implementation |
|---|---|
| HttpOnly cookie sessions | `sdw_session` set on login, `sdw_csrf` returned to UI, `X-CSRF-Token` required for writes |
| Login throttling + lockout | 5 failures → 900s lockout via `SDW_LOGIN_MAX_FAILURES` / `SDW_LOGIN_LOCKOUT_SECONDS` |
| Dashboard & Security UI | Counts, category/deepfake charts, recent scans, security events, session listing/revocation, password change |
| PWA packaging | Manifest, icons (192/512), service worker `sdw-static-v3`, install prompt |
| Live deployment | Vercel frontend reverse-proxies to FastAPI; persistent SQLite, encrypted files, MPI, and CPU inference run on the Docker service |
| Audit JSON/CSV export | `/api/audit/export?format=json|csv` with proper `Content-Type` headers |
| `/api/dashboard` endpoint | Workspace aggregates + security events + audit verification |
| `/api/auth/sessions` + `DELETE /api/auth/sessions/{hash}` | List and revoke specific sessions |
| `/api/auth/password` | Change password, revoke all other sessions, issue new cookie |

---

## Requirements

- **Python** 3.11+ (3.12 confirmed working)
- **Microsoft MPI** (Windows) or **OpenMPI** (Linux) — required for MPI ranks
- **NVIDIA GPU + CUDA toolkit** — optional; the code falls back to CPU and labels accordingly
- The first deepfake analysis downloads the published model and processor from Hugging Face Hub; an Internet connection is needed until they are cached locally.
- **Git** — for version control
- **Web browser** — modern Chromium/Firefox/Edge for the UI

Python dependencies (see `requirements.txt`):
`fastapi`, `uvicorn[standard]`, `python-multipart`, `pydantic`, `Pillow`, `numpy`, `cryptography`, `mpi4py`, `torch>=2.1`, `torchvision`, `transformers`, `safetensors`, `matplotlib`, `pytest`, `httpx`

---

## Installation

```powershell
cd "D:\Github Projects\secure-digital-wallet"
python -m venv .venv
\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

**Optional** — install Microsoft MPI before running MPI benchmarks:

- Windows: download and install the Microsoft MPI redistributable, then ensure `mpiexec` is on `PATH`
- Linux: `sudo apt-get install openmpi-bin openmpi-common` (or equivalent)

---

## Configuration

All environment variables are **optional**. The development defaults are intentionally obvious and must be overridden for real use.

| Variable | Purpose | Default |
|---|---|---|
| `SDW_SECRET_KEY` | Session/encryption key derivation | `CS426-DEMO-KEY-change-me-before-real-use` |
| `SDW_MPI_RANKS` | Ranks for interactive scans | `4` |
| `SDW_MPIEXEC` | MPI launcher | `mpiexec` |
| `SDW_MATCH_THRESHOLD` | pHash qualification threshold | `60.0` |
| `SDW_DEEPFAKE_THRESHOLD` | Model classification threshold | `55.0` |
| `SDW_ALLOW_GPS_IN_EVIDENCE` | Include GPS values in evidence ZIP only | `false` |
| `SDW_NCCIA_URL` | Official channel link shown after review | `https://www.nccia.gov.pk/` |
| `SDW_SESSION_TTL` | Session lifetime (seconds) | `28800` |
| `SDW_COOKIE_SECURE` | Send session cookies only over HTTPS | `false` locally; set `true` behind HTTPS |
| `SDW_DATA_DIR` | Persistent application data root | `data/` |
| `SDW_DB_PATH` | SQLite database file path | `$SDW_DATA_DIR/wallet.db` |
| `SDW_UPLOAD_DIR` | Encrypted original image storage | `$SDW_DATA_DIR/vault/` |
| `SDW_EVIDENCE_DIR` | Generated evidence package storage | `$SDW_DATA_DIR/evidence/` |
| `SDW_SOURCE_DIR` | Read-only candidate corpus directory | `data/sources/` |
| `SDW_COOKIE_SAMESITE` | Cookie SameSite policy | `lax` |
| `SDW_LOGIN_MAX_FAILURES` | Failed logins before temporary lockout | `5` |
| `SDW_LOGIN_LOCKOUT_SECONDS` | Lockout duration | `900` |

**Example (PowerShell):**

```powershell
$env:SDW_SECRET_KEY = "my-super-secret-key-change-me"
$env:SDW_MATCH_THRESHOLD = "60.0"
```

---

## Running the API Locally

```powershell
cd "D:\Github Projects\secure-digital-wallet"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open **http://127.0.0.1:8000** — the interactive web UI loads.

**API Documentation:** http://127.0.0.1:8000/docs (Swagger UI)

**Health check:** http://127.0.0.1:8000/health

---

## Building the Vercel Interface Locally

The production UI build does not enable simulated API responses. API requests need a running FastAPI backend or a configured Vercel reverse proxy.

```powershell
# Build the production interface assets:
python scripts/build_vercel_demo.py

# Serve the built folder:
python -m http.server 8001 --directory vercel/public

# Open http://127.0.0.1:8001/
```

The static preview does not include API proxying; use the FastAPI app directly for a complete local setup.

---

## Temporary public evaluation link

For a real API-backed evaluation without a paid host, follow [docs/PUBLIC_DEMO_DEPLOYMENT.md](docs/PUBLIC_DEMO_DEPLOYMENT.md). It starts the FastAPI service locally and exposes it through a temporary Cloudflare Quick Tunnel. Account registration, encrypted uploads, scans and evidence then use the real backend. The computer and both processes must remain online; the generated URL changes and has no uptime guarantee. Do not submit the Vercel static-demo URL as the full backend.

---

## Deployment without a paid service

Run the complete app locally using the steps in [Running the API Locally](#running-the-api-locally). Vercel static hosting alone cannot run the required MPI jobs or persist SQLite, encrypted uploads, and evidence files. The current Vercel URL remains a browser-fixture demo; use the temporary tunnel procedure above when the instructor needs to exercise the real FastAPI routes.

---

## Acceptance Tests

Run the full end-to-end check suite:

```powershell
python scripts/smoke_test.py
```

**Expected output:** `39/39 checks passed` with evidence stored in `results/acceptance_checks.json`.

The 39 checks cover: registration/login with HttpOnly cookies + CSRF, login throttling/lockout, session listing/revocation, password change, dashboard aggregates, audit JSON/CSV export, SHA-256/pHash registration, encrypted storage, four-category source disclosure, General Scan, 60% threshold filtering, unavailable-source status, deepfake score, GPS restriction, Custom Scan, no-match status, evidence ZIP contents and hash verification, consent requirement, simulated report, live audit verification, tamper detection on a copy, missing-metadata handling, and deletion control.

**Benchmark MPI runs** (optional):

```powershell
python scripts/benchmark_mpi.py
```

**Benchmark GPU runs** (requires NVIDIA GPU + CUDA):

```powershell
python scripts/benchmark_gpu.py
```

Outputs land in `results/`:
- `acceptance_checks.json` — every check with pass/fail and evidence
- `mpi_benchmark.json`, `mpi_summary.csv`, `mpi_trials.csv`, `mpi_benchmark.png`
- `gpu_benchmark.json`, `gpu_summary.csv`, `gpu_benchmark.png`

---

## Project Structure

```
secure-digital-wallet/
├── app/                        # FastAPI backend
│   ├── main.py                 # Routes, scan orchestration, static UI, new auth routes
│   ├── config.py               # Paths, limits, thresholds, environment overrides
│   ├── db.py                   # SQLite schema, migrations, auth events
│   ├── security.py             # PBKDF2 auth, HttpOnly cookie sessions, CSRF, throttling
│   ├── fingerprints.py         # SHA-256, 64-bit pHash, DCT, Hamming similarity
│   ├── mpi_search.py           # MPI workers, Scatterv/Gatherv, MPI_Wtime, serial fallback
│   ├── gpu_detect.py           # CUDA kernel loading, PyTorch inference, CPU fallback
│   ├── forensics.py            # EXIF extraction, flags, GPS restriction
│   ├── evidence.py             # ZIP evidence package, simulated NCCIA handoff
│   ├── audit.py                # Hash-linked log, verification, tamper demo
│   ├── sources.py              # Authorized source registry, scan scope validation
│   └── ...
├── cuda/                       # CUDA preprocessing kernel (optional)
├── static/                     # Front-end (no build step)
│   ├── index.html              # UI (dashboard default, security panel, PWA meta)
│   ├── app.js                  # Front-end logic, demo mode, cookie auth, PWA prompts
│   ├── styles.css              # Dark theme, dashboard/stats/security styling
│   ├── manifest.webmanifest    # PWA manifest (icons 192/512, theme_color)
│   ├── sw.js                   # Service worker sdw-static-v2, offline shell
│   ├── icon-192.png
│   └── icon-512.png
├── scripts/                    # Dataset, training, benchmarks, smoke test
│   └── build_supervisor_report.py # Regenerate the supervisor-ready PDF report
├── vercel/                     # Vercel production build output
│   └── public/                 # Static assets for Vercel deployment
├── data/                       # SQLite DB, vault, source corpus (generated)
├── models/                     # optional local model cache; detector weights download from Hugging Face
├── results/                    # Benchmarks, acceptance evidence, graphs
├── docs/                       # Technical report, architecture, deployment docs, screenshots
│   ├── TECHNICAL_REPORT.md
│   ├── SUPERVISOR_COMPLIANCE_REPORT.md
│   ├── ARCHITECTURE.md
│   ├── VERCEL_DEPLOYMENT.md
│   └── screenshots/            # 01_login.png–08_security.png
├── requirements.txt
├── vercel.mjs                  # Vercel build, frontend and API proxy configuration
├── Dockerfile                  # Persistent FastAPI/MPI service image
├── output/pdf/                 # Generated supervisor submission report
└── README.md                   # This file
```

---

## Security and Privacy

- **Password hashing**: PBKDF2-HMAC-SHA256, 210k iterations, per-user salt
- **Uploaded originals**: Fernet-encrypted before storage; private files live outside the web root and are never placed in a ledger
- **All SQL is parameterised** and scoped to the authenticated `user_id`; deletion cascades related rows
- **File type/size checked twice** (browser and server), including magic-byte validation and Pillow decode
- **GPS coordinates redacted in the UI**; full values enter evidence only with `SDW_ALLOW_GPS_IN_EVIDENCE=true` and are still labelled restricted
- **Audit records** link `prev_hash` and `record_hash = SHA256(prev_hash | canonical_json(fields))`. The tamper demo mutates a temporary copy only
- **NCCIA handoff** requires explicit consent flag, produces a `SIM-...` reference, and performs **no network submission**
- **No live crawling, no private profiles, no deanonymisation, no automatic complaint submission** — all sources are authorized/simulated
- **Public deployment still needs operational safeguards** such as account verification, broader request rate limits, monitoring, backups, and independent security/privacy review. HTTPS is terminated by the hosting provider; app-level login lockout is enabled.

---

## Known Limitations

1. **Source catalogue is a mock corpus** — demonstrates partitioning and scope control, not exhaustive web coverage
2. **pHash similarity produces false positives/negatives** — synthetic images with shared structure can exceed 60%; treat matches as leads and report false positives/negatives during demonstration
3. **Detector is a pretrained ViT deepfake classifier** — first inference downloads the MIT-licensed publisher checkpoint from Hugging Face. Its model card reports a small test set (172 images); treat output as advisory and validate independently.
4. **CUDA evidence requires NVIDIA hardware** — on CPU-only machines the backend explicitly reports `cpu-fallback`
5. **EXIF is optional, forgeable and cannot identify an uploader or current location** — missing/inconsistent metadata is flagged, not resolved
6. **No rate limiting, TLS termination, or external identity provider** — this is a course assignment demonstration

---

## Contact / Owner

This project was developed for **CS426 — Parallel and Distributed Computing**, Air University, Islamabad. Instructor: Muhammad Jalal Shah.

Assignment PDF: `CS426_SecureDigitalWallet_Assignment_3.pdf`

For questions about the codebase, deployment, or assignment requirements, refer to the documentation in `docs/` or contact the repository owner.
