"""Build the production browser interface for Vercel.

API requests are reverse-proxied by Vercel to the persistent FastAPI service.
This script intentionally does not enable the browser fixture/demo mode.
"""

from __future__ import annotations

import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "static"
OUT = ROOT / "vercel" / "public"

APP_SCRIPT = '<script src="/static/app.js" defer></script>'


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "static").mkdir(parents=True)

    for item in SOURCE.iterdir():
        if item.is_file():
            shutil.copy2(item, OUT / "static" / item.name)

    index_source = (SOURCE / "index.html").read_text(encoding="utf-8")
    if APP_SCRIPT not in index_source:
        raise RuntimeError("Could not find app.js script tag in index.html")
    (OUT / "index.html").write_text(index_source, encoding="utf-8")

    # Root scope lets the service worker control the whole application.
    shutil.copy2(SOURCE / "sw.js", OUT / "sw.js")
    shutil.copy2(SOURCE / "manifest.webmanifest", OUT / "manifest.webmanifest")
    (OUT / "robots.txt").write_text("User-agent: *\nAllow: /\n", encoding="utf-8")

    print(f"Vercel production interface written to {OUT.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
