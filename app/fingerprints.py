"""Byte-level (SHA-256) and perceptual (64-bit pHash) image fingerprints."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from . import config

HASH_BITS = 64


@dataclass(frozen=True)
class Fingerprint:
    sha256: str
    phash: str          # 16 hex characters == 64 bits
    phash_int: int
    width: int
    height: int
    format: str
    size: int


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _dct_matrix(n: int) -> np.ndarray:
    """DCT-II matrix: multiplying an image block gives a stable, dependency-free DCT."""
    k = np.arange(n)[:, None]
    x = np.arange(n)[None, :]
    matrix = np.cos(np.pi * (2 * x + 1) * k / (2 * n))
    matrix[0] *= 1 / np.sqrt(2)
    return matrix * np.sqrt(2 / n)


def phash64(image: Image.Image, hash_size: int = 8, highfreq_factor: int = 4) -> int:
    """64-bit perceptual hash: DCT low-frequency bits relative to the median.

    Returns an integer whose 64 least-significant bits are the hash. pHash is
    robust to resizing/compression but is NOT an identity check.
    """
    side = hash_size * highfreq_factor
    grey = ImageOps.grayscale(image).resize((side, side), Image.Resampling.LANCZOS)
    pixels = np.asarray(grey, dtype=np.float64)
    dct = _dct_matrix(side) @ pixels @ _dct_matrix(side).T
    low = dct[:hash_size, :hash_size]
    values = low.flatten()
    median = np.median(values[1:])  # exclude DC component
    bits = (values > median).astype(np.uint8)
    value = 0
    for bit in bits:
        value = (value << 1) | int(bit)
    return value & ((1 << HASH_BITS) - 1)


def phash_hex(value: int) -> str:
    return f"{value & ((1 << HASH_BITS) - 1):016x}"


def phash_from_hex(value: str) -> int:
    return int(value, 16) & ((1 << HASH_BITS) - 1)


def hamming64(a: int, b: int) -> int:
    return ((a ^ b) & ((1 << HASH_BITS) - 1)).bit_count()


def perceptual_similarity(a: int | str, b: int | str) -> float:
    """similarity = 100 * (1 - Hamming distance / 64), rounded to 2 decimals."""
    ai = phash_from_hex(a) if isinstance(a, str) else int(a)
    bi = phash_from_hex(b) if isinstance(b, str) else int(b)
    return round(100.0 * (1.0 - hamming64(ai, bi) / HASH_BITS), 2)


def match_score(query_sha256: str, query_phash: int | str, candidate_sha256: str,
                candidate_phash: int | str) -> tuple[bool, float]:
    """Return (exact_byte_match, similarity_percent)."""
    exact = query_sha256 == candidate_sha256
    similarity = 100.0 if exact else perceptual_similarity(query_phash, candidate_phash)
    return exact, similarity


def fingerprints_from_bytes(data: bytes) -> Fingerprint:
    """Validate an image and derive its fingerprints. Rejects non-images/oversized files."""
    if not data:
        raise ValueError("Empty file")
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise ValueError(f"File exceeds {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit")
    try:
        with Image.open(__import__("io").BytesIO(data)) as img:
            img.load()
            fmt = (img.format or "UNKNOWN").upper()
            width, height = img.size
            ph = phash64(img)
    except (UnidentifiedImageError, OSError, ValueError) as exc:
        raise ValueError(f"Invalid or unsupported image: {exc}") from exc
    return Fingerprint(
        sha256=sha256_bytes(data),
        phash=phash_hex(ph),
        phash_int=ph,
        width=width,
        height=height,
        format=fmt,
        size=len(data),
    )


def validate_upload(filename: str, content_type: str | None, data: bytes) -> None:
    suffix = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix not in config.ALLOWED_EXTENSIONS:
        raise ValueError("Allowed file types: " + ", ".join(sorted(config.ALLOWED_EXTENSIONS)))
    if len(data) > config.MAX_UPLOAD_BYTES:
        raise ValueError(f"File exceeds {config.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit")
    magic_ok = data.startswith(b"\x89PNG\r\n\x1a\n") or data[:3] == b"\xff\xd8\xff" \
        or (data[:4] == b"RIFF" and data[8:12] == b"WEBP") or data[:2] == b"BM"
    if not magic_ok:
        raise ValueError("File signature does not match an allowed image type")
