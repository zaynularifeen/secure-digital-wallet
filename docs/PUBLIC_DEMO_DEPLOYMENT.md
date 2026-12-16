# Temporary public evaluation link

This procedure exposes the actual FastAPI application (including its server-side account creation, SQLite, encrypted uploads, MPI scans and CPU inference) through a temporary Cloudflare Quick Tunnel. It does not run the browser fixture mode. The app and its database stay on the project owner's computer, so keep the computer, API process and tunnel process running while the instructor evaluates it.

Cloudflare Quick Tunnels use a random `trycloudflare.com` hostname, have no uptime guarantee, and stop working when the tunnel process exits. Start a fresh tunnel and share its new URL after a restart. A short first request can take time while the model downloads from Hugging Face. The project runs on CPU if no NVIDIA GPU is detected.

## Start the real API

In PowerShell:

```powershell
cd "D:\Github Projects\secure-digital-wallet"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/generate_dataset.py
$env:SDW_ENVIRONMENT = "production"
$env:SDW_SECRET_KEY = python -c "import secrets; print(secrets.token_urlsafe(48))"
$env:SDW_COOKIE_SECURE = "true"
$env:SDW_DATA_DIR = "$PWD\data\live-demo"
$env:SDW_DB_PATH = "$PWD\data\live-demo\wallet.db"
$env:SDW_UPLOAD_DIR = "$PWD\data\live-demo\vault"
$env:SDW_EVIDENCE_DIR = "$PWD\data\live-demo\evidence"
$env:SDW_SOURCE_DIR = "$PWD\data\sources"
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --workers 1
```

The secret is generated each time the terminal opens. Keep the same terminal open for the whole session; restarting with a different secret invalidates existing sessions. Runtime data is written under `data/live-demo/`, which is excluded from Git.

## Start the temporary public URL

In a second PowerShell window, after `cloudflared` is installed from the official Cloudflare source:

```powershell
cloudflared tunnel --url http://127.0.0.1:8000
```

Open the `https://...trycloudflare.com` URL printed by the command and share that URL with the instructor. Anyone who receives the URL can reach the app and create accounts or upload images. Stop the tunnel after the evaluation. Cloudflare documents that Quick Tunnels are for testing, have no uptime guarantee, and use temporary hostnames: <https://developers.cloudflare.com/tunnel/get-started/quick-tunnels/>.

## Check the live app

1. Open the tunnel URL and confirm the page is the FastAPI app, not the Public Demo fixture.
2. Create a new account with a valid email and a password containing at least eight characters, an uppercase letter, a lowercase letter, and a number.
3. Upload one of the synthetic files from `dataset/samples/`.
4. Run General Scan and then Custom Scan. The local MPI runtime must be installed for distributed rank execution.
5. Use the evidence and audit panels. NCCIA reporting remains explicitly simulated and does not send data externally.

This is a temporary evaluation endpoint, not an always-on production service. The Vercel static demo URL does not become the full application through this process; use the generated tunnel URL for the live backend demo.
