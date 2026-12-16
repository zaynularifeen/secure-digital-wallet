"""Generate an authorized synthetic candidate corpus for the demo and benchmarks.

No live websites are contacted. Every image is synthetic or consented test data,
and every source is a mock/approved dataset placeholder. Re-running this script
rebuilds data/sources/manifest.json deterministically.
"""

from __future__ import annotations

import hashlib
import io
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter
from PIL.TiffImagePlugin import IFDRational

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, fingerprints, sources  # noqa: E402

SAMPLES_DIR = ROOT / "dataset" / "samples"
SIZE = (160, 160)


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def base_image(seed: int) -> Image.Image:
    """Synthetic 'photograph': smooth gradient, shapes and deterministic texture."""
    rng = _rng(seed)
    y, x = np.mgrid[0:SIZE[1], 0:SIZE[0]]
    r = 90 + 70 * np.sin(x / 22 + seed) + 30 * np.cos(y / 17)
    g = 110 + 60 * np.cos((x + y) / 26 + seed / 2)
    b = 140 + 50 * np.sin(y / 19 - seed / 3)
    noise = rng.normal(0, 5, SIZE[::-1])
    arr = np.clip(np.stack([r + noise, g + noise, b + noise], axis=-1), 0, 255).astype(np.uint8)
    img = Image.fromarray(arr, "RGB")
    draw = ImageDraw.Draw(img)
    draw.ellipse((25 + seed % 20, 20, 85 + seed % 20, 85), outline=(250, 230, 120), width=3)
    draw.rectangle((80, 90, 140, 145), outline=(60, 220, 200), width=4)
    draw.line((0, 130, 160, 40 + seed % 50), fill=(240, 120, 150), width=3)
    return img


def manipulated(img: Image.Image, seed: int) -> Image.Image:
    """Localized synthetic tampering: pasted patch, blur and colour shift."""
    result = img.copy()
    rng = _rng(seed + 9000)
    patch = Image.new("RGB", (46, 38), tuple(int(v) for v in rng.integers(40, 230, 3)))
    result.paste(patch, (62 + seed % 25, 48))
    region = result.crop((20, 95, 120, 155)).filter(ImageFilter.GaussianBlur(3.5))
    result.paste(region, (20, 95))
    return result


def near_copy(img: Image.Image, seed: int) -> Image.Image:
    """Visually similar but byte-different: tiny crop, JPEG round trip, mild noise."""
    buf = io.BytesIO()
    rgb = img.crop((2, 1, SIZE[0] - 1, SIZE[1] - 3))
    rgb.save(buf, format="JPEG", quality=82)
    buf.seek(0)
    reloaded = Image.open(buf).convert("RGB")
    arr = np.asarray(reloaded, dtype=np.int16)
    arr = np.clip(arr + np.random.default_rng(seed + 77).normal(0, 2, arr.shape), 0, 255).astype(np.uint8)
    out = Image.fromarray(arr, "RGB").resize(SIZE, Image.Resampling.BILINEAR)
    return out


def unrelated(seed: int) -> Image.Image:
    """Structurally different high-contrast pattern (should fall below 60% pHash)."""
    rng = _rng(seed + 501)
    yy, xx = np.mgrid[0:SIZE[1], 0:SIZE[0]]
    block = ((xx // 24 + yy // 20 + seed) % 2) * 255
    stripes = ((yy + 7 * seed) % 31 < 6) * 90
    arr = np.clip(np.stack([block, 255 - block, stripes], axis=-1) + rng.normal(0, 4, (SIZE[1], SIZE[0], 1)), 0, 255)
    return Image.fromarray(arr.astype(np.uint8), "RGB")


def outsider_pattern(seed: int) -> Image.Image:
    """Unique low-frequency pattern with pHash distance > 40 bits from the corpus."""
    rng = _rng(seed + 616)
    small = rng.integers(0, 256, (8, 8), dtype=np.uint8)
    return Image.fromarray(small).resize(SIZE, Image.Resampling.BICUBIC).filter(ImageFilter.GaussianBlur(1))


def exif_for(img: Image.Image, *, with_gps: bool, with_camera: bool = True,
             software: str | None = "DemoEditor 1.0") -> Image.Image:
    exif = Image.Exif()
    if with_camera:
        exif[271] = "Canon"            # Make
        exif[272] = "DemoModel X1"     # Model
    exif[305] = software or ""
    exif[36867] = "2026:01:14 10:22:31"  # DateTimeOriginal
    if with_gps:
        exif[34853] = {
            1: "N", 2: (IFDRational(33, 1), IFDRational(44, 1), IFDRational(12, 1)),
            3: "E", 4: (IFDRational(72, 1), IFDRational(49, 1), IFDRational(30, 1)),
        }
    out = img.copy()
    try:
        out.save(io.BytesIO(), format="PNG", exif=exif)
        out.info["exif"] = exif.tobytes()
    except Exception:
        pass
    return out


def save_png(img: Image.Image, path: Path, exif: Image.Exif | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    kwargs = {}
    if exif is not None:
        kwargs["exif"] = exif
    img.save(path, format="PNG", **kwargs)
    return path


def entry_for(path: Path, source_id: str, label: str, seed: int,
              metadata_profile: str) -> dict:
    data = path.read_bytes()
    fp = fingerprints.fingerprints_from_bytes(data)
    category = sources.SOURCE_BY_ID[source_id]["category"]
    return {
        "id": f"cand_{seed:05d}",
        "source_id": source_id,
        "category": category,
        "source_ref": f"{source_id}/record-{seed:05d}",
        "url": sources.SOURCE_BY_ID[source_id]["url_or_dataset"],
        "file": str(path.relative_to(config.DATA_DIR)).replace("\\", "/"),
        "sha256": fp.sha256,
        "phash": fp.phash,
        "label": label,
        "metadata_profile": metadata_profile,
        "collection_time": datetime.now(timezone.utc).isoformat(),
        "public_post_ref": f"simulated-post-{seed:05d}" if category == "social_media" else "",
        "available": True,
    }


def main() -> None:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)
    for old in (config.SOURCE_DIR).glob("*"):
        if old.is_file():
            old.unlink()
    for old_dir in (config.SOURCE_DIR).iterdir():
        if old_dir.is_dir():
            for f in old_dir.glob("*"):
                f.unlink()
            old_dir.rmdir()

    source_ids = [s["id"] for s in sources.SOURCES]
    entries: list[dict] = []
    sample_specs = [
        ("genuine_with_gps.png", 101, "genuine", True),
        ("genuine_no_metadata.png", 202, "missing_metadata", False),
        ("deepfake_suspect.png", 303, "manipulated", True),
        ("plain_photo.png", 404, "genuine", False),
        ("outsider_unmatched.png", 910, "no_match", False),
    ]

    # Samples the demonstrator can upload through the web interface.
    for filename, seed, label, with_gps in sample_specs:
        if label == "manipulated":
            img = manipulated(base_image(seed), seed)
        elif label == "no_match":
            img = outsider_pattern(seed)
        else:
            img = base_image(seed)
        ex = None
        if with_gps or label == "missing_metadata":
            ex = Image.Exif()
            ex[36867] = "2026:01:14 10:22:31"
            if with_gps:
                ex[34853] = {1: "N",
                             2: (IFDRational(33, 1), IFDRational(44, 1), IFDRational(12, 1)),
                             3: "E",
                             4: (IFDRational(72, 1), IFDRational(49, 1), IFDRational(30, 1))}
            if label == "genuine":
                ex[271], ex[272] = "Canon", "DemoModel X1"
            ex[305] = "" if label == "missing_metadata" else "DemoEditor 1.0"
        save_png(img, SAMPLES_DIR / filename, ex)

    # Candidate variants for each uploadable sample (outsider deliberately absent).
    counter = 1000
    for sample_filename, seed, _, _ in sample_specs[:-1]:
        sample_bytes = (SAMPLES_DIR / sample_filename).read_bytes()
        original = Image.open(io.BytesIO(sample_bytes)).convert("RGB")
        variants = [
            ("exact", None, "surface-public-gallery", "with_gps"),
            ("near", near_copy(original, seed), "social-facebook-dataset", "with_gps"),
            ("near", near_copy(original, seed + 11), "social-instagram-dataset", "no_metadata"),
            ("near", near_copy(original, seed + 22), "deep-repository-alpha", "with_gps"),
            ("unrelated", unrelated(seed), "deep-repository-alpha", "no_metadata"),
            ("unrelated", unrelated(seed + 70), "dark-ti-feed", "no_metadata"),
            ("manipulated", manipulated(original, seed + 3), "dark-simulated-tor", "with_gps"),
        ]
        for label, variant, source_id, profile in variants:
            counter += 1
            ex = None
            if profile == "with_gps":
                ex = Image.Exif()
                ex[36867] = "2026:02:03 08:11:00"
                ex[34853] = {1: "N",
                             2: (IFDRational(33, 1), IFDRational(44, 1), IFDRational(12, 1)),
                             3: "E",
                             4: (IFDRational(72, 1), IFDRational(49, 1), IFDRational(30, 1))}
                ex[305] = "DemoEditor 1.0"
            path = config.SOURCE_DIR / source_id / f"cand_{counter:05d}.png"
            path.parent.mkdir(parents=True, exist_ok=True)
            if label == "exact":
                path.write_bytes(sample_bytes)  # byte-identical to the uploaded sample
            else:
                save_png(variant, path, ex)
            entries.append(entry_for(path, source_id, label, counter, profile))

    # Filler candidates provide a realistic workload for MPI timing experiments.
    for i in range(160):
        counter += 1
        source_id = source_ids[i % len(source_ids)]
        filler = unrelated(2000 + i)
        path = save_png(filler, config.SOURCE_DIR / source_id / f"cand_{counter:05d}.png")
        entries.append(entry_for(path, source_id, "filler", counter, "no_metadata"))

    manifest = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "generator": "scripts/generate_dataset.py",
        "disclaimer": (
            "AUTHORIZED SYNTHETIC DATA ONLY — simulated surface/social/deep/dark sources. "
            "No live web access, no private profiles, no exhaustive coverage claim."
        ),
        "image_size": list(SIZE),
        "samples": [s[0] for s in sample_specs],
        "unavailable_sources": [
            {"source_id": "deep-repository-beta", "reason": "Simulated outage — source temporarily unavailable"},
            {"source_id": "surface-news-archive", "reason": "Simulated access control — authorized token expired"},
        ],
        "candidates": entries,
    }
    manifest_path = config.SOURCE_DIR / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    print(f"Generated {len(entries)} authorized candidates across {len(source_ids)} sources")
    print(f"Manifest: {manifest_path} (sha256 {digest[:16]}...)")
    print(f"Samples:  {SAMPLES_DIR}")


if __name__ == "__main__":
    main()
