"""Authorized source registry and mock-source manifest handling.

The demo never crawls live sites. Every entry is either an approved API/dataset
placeholder or an instructor-approved simulated resource. Coverage is explicitly
NOT exhaustive.
"""

from __future__ import annotations

import json
from pathlib import Path

from . import config

CATEGORIES = [
    {
        "id": "surface_web",
        "name": "Surface Web",
        "description": "Public, authorized websites and mock pages (no scraping of private content).",
    },
    {
        "id": "social_media",
        "name": "Social Media",
        "description": "Approved Facebook/Instagram API or dataset snapshots; simulated here.",
    },
    {
        "id": "deep_web",
        "name": "Deep Web",
        "description": "Authorized non-indexed repositories supplied for this assignment.",
    },
    {
        "id": "dark_web",
        "name": "Dark Web",
        "description": "Approved threat-intelligence datasets / simulated Tor resources only.",
    },
]

SOURCES = [
    {"id": "surface-public-gallery", "category": "surface_web", "name": "Public image gallery (mock)",
     "url_or_dataset": "https://example.org/authorized-gallery", "detail": "Simulated public-site corpus"},
    {"id": "surface-news-archive", "category": "surface_web", "name": "Public news archive (mock)",
     "url_or_dataset": "https://example.org/authorized-archive", "detail": "Simulated licensed archive"},
    {"id": "social-facebook-dataset", "category": "social_media", "name": "Facebook approved dataset",
     "url_or_dataset": "dataset://approved/facebook-snapshot", "detail": "Approved API/dataset snapshot, simulated"},
    {"id": "social-instagram-dataset", "category": "social_media", "name": "Instagram approved dataset",
     "url_or_dataset": "dataset://approved/instagram-snapshot", "detail": "Approved API/dataset snapshot, simulated"},
    {"id": "deep-repository-alpha", "category": "deep_web", "name": "Authorized repository Alpha",
     "url_or_dataset": "dataset://authorized/deep-repo-alpha", "detail": "Non-indexed repository, simulated"},
    {"id": "deep-repository-beta", "category": "deep_web", "name": "Authorized repository Beta",
     "url_or_dataset": "dataset://authorized/deep-repo-beta", "detail": "Non-indexed repository, simulated"},
    {"id": "dark-ti-feed", "category": "dark_web", "name": "Approved threat-intel feed",
     "url_or_dataset": "dataset://approved/threat-intel-feed", "detail": "Instructor-approved TI dataset, simulated"},
    {"id": "dark-simulated-tor", "category": "dark_web", "name": "Simulated Tor resource",
     "url_or_dataset": "sim://tor/mock-onion", "detail": "Simulated resource; no live Tor access"},
]

SOURCE_BY_ID = {item["id"]: item for item in SOURCES}
CATEGORY_BY_ID = {item["id"]: item for item in CATEGORIES}


def manifest_path() -> Path:
    return config.SOURCE_DIR / "manifest.json"


def load_manifest() -> dict:
    path = manifest_path()
    if not path.exists():
        return {
            "generated_at": None,
            "disclaimer": "No dataset generated yet — run scripts/generate_dataset.py",
            "candidates": [],
            "unavailable_sources": [],
        }
    return json.loads(path.read_text(encoding="utf-8"))


def registry() -> dict:
    manifest = load_manifest()
    unavailable = {item["source_id"] for item in manifest.get("unavailable_sources", [])}
    reasons = {item["source_id"]: item.get("reason", "unavailable")
               for item in manifest.get("unavailable_sources", [])}
    known = {c["id"] for c in manifest.get("candidates", [])}
    categories = []
    for category in CATEGORIES:
        sources = []
        for source in SOURCES:
            if source["category"] != category["id"]:
                continue
            available = source["id"] not in unavailable
            item = dict(source)
            item["available"] = available
            item["detail"] = reasons.get(source["id"], source["detail"]) if not available else source["detail"]
            item["candidate_count"] = sum(1 for c in manifest.get("candidates", [])
                                          if c["source_id"] == source["id"] and c.get("available", True))
            sources.append(item)
        categories.append({**category, "sources": sources})
    known.update(SOURCE_BY_ID)
    return {
        "categories": categories,
        "disclaimer": manifest.get("disclaimer", "Simulated / authorized coverage only"),
        "generated_at": manifest.get("generated_at"),
        "total_candidates": len(manifest.get("candidates", [])),
    }


def validate_selection(mode: str, source_ids: list[str] | None) -> tuple[list[str], str | None]:
    """Return (selected source ids, error). Custom scans are restricted to the selection."""
    if mode not in ("general", "custom"):
        return [], "mode must be 'general' or 'custom'"
    if mode == "general":
        return [s["id"] for s in SOURCES], None
    if not source_ids:
        return [], "Custom Scan requires at least one selected source"
    unknown = [sid for sid in source_ids if sid not in SOURCE_BY_ID]
    if unknown:
        return [], "Unknown source(s): " + ", ".join(unknown)
    unique = list(dict.fromkeys(source_ids))
    if not unique:
        return [], "Custom Scan requires at least one selected source"
    return unique, None


def prepare_job(mode: str, source_ids: list[str] | None, query: dict, mpi_ranks: int) -> dict:
    """Build the MPI job: filtered, partitioned work and unavailable-source status."""
    manifest = load_manifest()
    selected, error = validate_selection(mode, source_ids)
    if error:
        raise ValueError(error)
    selected_set = set(selected)
    unavailable_declared = {item["source_id"]: item for item in manifest.get("unavailable_sources", [])}
    candidates = []
    for entry in manifest.get("candidates", []):
        if entry["source_id"] not in selected_set:
            continue
        if not entry.get("available", True):
            unavailable_declared.setdefault(entry["source_id"], {
                "source_id": entry["source_id"], "reason": "Source dataset unavailable",
            })
            continue
        relative_path = Path(entry["file"])
        if relative_path.parts and relative_path.parts[0].lower() == "sources":
            candidate_path = config.SOURCE_DIR.joinpath(*relative_path.parts[1:])
        else:
            candidate_path = config.DATA_DIR / relative_path
        candidates.append({
            "id": entry["id"],
            "source_id": entry["source_id"],
            "category": entry["category"],
            "source_name": SOURCE_BY_ID[entry["source_id"]]["name"],
            "source_ref": entry["source_ref"],
            "url": entry.get("url", SOURCE_BY_ID[entry["source_id"]]["url_or_dataset"]),
            "candidate_path": str(candidate_path),
            "sha256": entry["sha256"],
            "phash": entry["phash"],
            "collected_at": entry.get("collection_time", ""),
            "label": entry.get("label", "unlabeled"),
            "metadata_profile": entry.get("metadata_profile", "unknown"),
        })
    unavailable = [unavailable_declared[sid] for sid in selected if sid in unavailable_declared]
    return {
        "query": query,
        "mode": mode,
        "selected_sources": selected,
        "unavailable_sources": unavailable,
        "candidates": candidates,
        "mpi_ranks": mpi_ranks,
        "disclaimer": manifest.get("disclaimer", "Simulated / authorized coverage only"),
    }
