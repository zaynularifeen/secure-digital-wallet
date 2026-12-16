# Running and hosting without paid services

## Complete no-cost setup

The assignment implementation runs as one local FastAPI application. The same process serves the browser interface and the real API; SQLite, encrypted originals and evidence packages remain on the machine. This is the no-cost path for the complete feature set.

```powershell
cd "D:\Github Projects\secure-digital-wallet"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
$env:SDW_SECRET_KEY = [guid]::NewGuid().ToString('N') + [guid]::NewGuid().ToString('N')
python scripts/generate_dataset.py
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. Install Microsoft MPI on Windows (or Open MPI on Linux) to run distributed scans. For the mandatory GPU component, run the supplied Colab notebook on a T4 session; local CPU fallback is explicitly identified in the app.

## Vercel limitation

Vercel can serve the static interface and proxy API requests to an HTTPS backend through `vercel.mjs`, but a Vercel-only static deployment does not supply persistent SQLite/file storage or a durable MPI worker. Do not treat the static URL as a fully functional deployment. The current no-cost full-stack workflow is local; making it publicly available with persistent storage needs a suitable backend host and may incur charges.

## NCCIA workflow required by the assignment

The PDF asks for a downloadable evidence package and a user-reviewed, consent-gated NCCIA reporting flow. It explicitly directs the demonstration to use simulated submission and forbids automatic transmission of real complaints or private evidence. The app therefore creates a clearly labeled local simulated record and then links to the official channel. It does not integrate a real NCCIA API or maintain an NCCIA deepfake registry/list. That external integration is neither required by this PDF nor available in the authorized test corpus.
