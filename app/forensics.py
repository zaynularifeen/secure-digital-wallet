"""EXIF/metadata forensics for authorized candidate images.

Metadata is contextual only: it cannot identify an uploader or current location.
GPS coordinates are redacted from the UI and are only included in an evidence
package when explicitly authorised by SDW_ALLOW_GPS_IN_EVIDENCE.
"""

from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image

from . import config

TAG_NAMES = {
    271: "make", 272: "model", 305: "software", 315: "artist",
    33432: "copyright", 36867: "datetime_original", 274: "orientation",
    306: "datetime", 36868: "datetime_digitized",
}


def _decrypted_exif(path: str | Path) -> dict:
    try:
        with Image.open(path) as image:
            exif = image.getexif()
            data = {}
            for tag, name in TAG_NAMES.items():
                value = exif.get(tag)
                if value is not None:
                    data[name] = str(value)[:200]
            try:
                gps = exif.get_ifd(34853)
                data["gps_present"] = bool(gps)
                data["gps_tags"] = sorted(str(k) for k in gps.keys()) if gps else []
            except Exception:
                data["gps_present"] = 34853 in exif
                data["gps_tags"] = []
            data["exif_tag_count"] = len(exif)
            return data
    except Exception as exc:
        return {"error": f"metadata unavailable: {exc}", "exif_tag_count": 0, "gps_present": False}


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value[:25], fmt).replace(tzinfo=datetime.now(timezone.utc).astimezone().tzinfo)
        except ValueError:
            continue
    return None


def extract(candidate: dict, *, include_gps: bool = False) -> dict:
    """Build a foreground-safe forensic summary for one matched candidate."""
    path = candidate.get("candidate_path")
    data = _decrypted_exif(path) if path and Path(path).exists() else {
        "error": "candidate file unavailable", "exif_tag_count": 0, "gps_present": False
    }
    flags = []
    if not data.get("datetime_original") and not data.get("datetime"):
        flags.append("missing_capture_timestamp")
    if not data.get("make") and not data.get("model"):
        flags.append("missing_camera_model")
    if data.get("software"):
        flags.append("editing_software_present")
    if data.get("gps_present"):
        flags.append("gps_tags_present")

    captured = _parse_dt(data.get("datetime_original") or data.get("datetime"))
    collected = _parse_dt(candidate.get("collected_at"))
    if captured and collected:
        try:
            delta_days = abs((collected - captured).days)
            if delta_days > 365:
                flags.append("inconsistent_capture_and_collection_time")
                data["time_delta_days"] = delta_days
        except Exception:
            flags.append("inconsistent_timestamps")

    gps_present = bool(data.get("gps_present"))
    result = {
        "source_url": candidate.get("url", ""),
        "source_ref": candidate.get("source_ref", ""),
        "public_post_reference": candidate.get("public_post_ref", ""),
        "collection_time": candidate.get("collected_at", ""),
        "evidence_sha256": candidate.get("sha256", ""),
        "filename": Path(path).name if path else "",
        "make": data.get("make"),
        "model": data.get("model"),
        "software": data.get("software"),
        "datetime_original": data.get("datetime_original") or data.get("datetime"),
        "artist": data.get("artist"),
        "copyright": data.get("copyright"),
        "orientation": data.get("orientation"),
        "exif_tag_count": data.get("exif_tag_count", 0),
        "gps_present": gps_present,
        "gps_tags": data.get("gps_tags", []),
        "gps_data": data.get("gps_data") if include_gps else "[restricted — authorized evidence handling only]",
        "flags": flags,
        "missing_metadata": not data.get("exif_tag_count", 0),
        "limitations": (
            "Metadata cannot establish uploader identity or current location. "
            "Timestamps can be forged or stripped; treat flags as leads, not proof."
        ),
    }
    if data.get("error"):
        result["error"] = data["error"]
    return result
