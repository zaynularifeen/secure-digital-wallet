"""Child process for one device configuration in the CPU-vs-CUDA timing experiment."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=("cpu", "gpu"), required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--images", type=int, default=8)
    args = parser.parse_args()

    if args.device == "cpu":
        os.environ["CUDA_VISIBLE_DEVICES"] = "-1"  # force CPU path before torch import

    from app import config, gpu_detect, sources

    manifest = sources.load_manifest()
    paths = [ROOT / "dataset" / "samples" / name for name in manifest.get("samples", [])[:3]]
    for entry in manifest.get("candidates", []):
        if entry.get("label") in ("genuine", "manipulated", "near"):
            paths.append(config.DATA_DIR / entry["file"])
        if len(paths) >= args.images + 3:
            break
    blobs = [p.read_bytes() for p in paths[:args.images + 3]]
    info = gpu_detect.device_info()

    # Warm-up (model loading + first kernel launch) is measured separately.
    warm_start = time.perf_counter()
    gpu_detect.detect_image(blobs[0])
    warmup_s = time.perf_counter() - warm_start

    records = []
    for blob in blobs[3:3 + args.images]:
        records.append(gpu_detect.detect_image(blob))

    def median(key: str) -> float:
        values = [r.get("timings_ms", {}).get(key, 0.0) for r in records]
        return round(statistics.median(values), 3) if values else 0.0

    result = {
        "requested_device": args.device,
        "device_actually_used": info["device_name"],
        "cuda_available": info["cuda_available"],
        "kernel_backend": info["kernel_backend"],
        "grid_block": info["grid_block"],
        "model_name": gpu_detect.MODEL_NAME,
        "images_measured": len(records),
        "warmup_s": round(warmup_s, 3),
        "median_preprocess_ms": median("preprocess_ms"),
        "median_inference_ms": median("inference_ms"),
        "median_gpu_event_ms": median("gpu_event_ms"),
        "median_host_to_device_ms": median("host_to_device_ms"),
        "median_device_to_host_ms": median("device_to_host_ms"),
        "median_total_ms": median("total_ms"),
        "scores": [r.get("score") for r in records],
        "statuses": [r.get("status") for r in records],
        "analysis_complete": sum(1 for r in records if r.get("status") == "complete"),
        "sync": "torch.cuda.synchronize() + CUDA events where CUDA is available",
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "timings": [r.get("timings_ms", {}) for r in records],
    }
    Path(args.output).write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(f"{args.device}: {info['device_name']} | {info['kernel_backend']} | "
          f"median total {result['median_total_ms']} ms")


if __name__ == "__main__":
    main()
