"""CPU vs CUDA preprocessing/inference benchmark orchestrator.

Runs the same images through the same detector in separate CPU-forced and
GPU-enabled processes. If no NVIDIA GPU is visible, the GPU run is recorded as
unavailable — no timings are fabricated. Run this script in the NVIDIA lab to
collect genuine GPU evidence; the CUDA kernel is compiled automatically there.
"""

from __future__ import annotations

import csv
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from app import config  # noqa: E402


def run(device: str, filename: str) -> dict:
    output = config.RESULTS_DIR / filename
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "benchmark_device.py"),
         "--device", device, "--output", str(output), "--images", "8"],
        cwd=str(ROOT), check=True,
    )
    return json.loads(output.read_text(encoding="utf-8"))


def main() -> None:
    cpu = run("cpu", "gpu_cpu_raw.json")
    gpu = run("gpu", "gpu_cuda_raw.json")
    gpu_valid = bool(gpu["cuda_available"])

    comparison = {
        "cpu": {
            "device": cpu["device_actually_used"], "backend": cpu["kernel_backend"],
            "median_preprocess_ms": cpu["median_preprocess_ms"],
            "median_inference_ms": cpu["median_inference_ms"],
            "median_total_ms": cpu["median_total_ms"],
            "images": cpu["images_measured"],
        },
        "cuda": {
            "device": gpu["device_actually_used"], "backend": gpu["kernel_backend"],
            "cuda_available": gpu_valid,
            "median_preprocess_ms": gpu["median_preprocess_ms"] if gpu_valid else None,
            "median_inference_ms": gpu["median_inference_ms"] if gpu_valid else None,
            "median_host_to_device_ms": gpu["median_host_to_device_ms"] if gpu_valid else None,
            "median_device_to_host_ms": gpu["median_device_to_host_ms"] if gpu_valid else None,
            "median_gpu_event_ms": gpu["median_gpu_event_ms"] if gpu_valid else None,
            "median_total_ms": gpu["median_total_ms"] if gpu_valid else None,
            "speedup_vs_cpu": round(cpu["median_total_ms"] / gpu["median_total_ms"], 3)
            if gpu_valid and gpu["median_total_ms"] else None,
            "images": gpu["images_measured"],
            "note": "GPU timings must be collected on an NVIDIA GPU; current run recorded no device."
            if not gpu_valid else "CUDA events synchronised; transfers reported separately.",
        },
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "environment": {"python": platform.python_version(), "platform": platform.platform()},
        "model": {
            "name": cpu["model_name"],
            "provenance": "Fine-tuned pretrained ViT deepfake image classifier from Hugging Face",
            "input": "RGB image; ViTImageProcessor resize to 224x224, mean [0.5, 0.5, 0.5], std [0.5, 0.5, 0.5]",
        },
        "kernel": {
            "source": "cuda/preprocess_kernel.cu",
            "resize_block": cpu["grid_block"]["resize_block"],
            "resize_grid": cpu["grid_block"]["resize_grid"],
            "normalize_block": cpu["grid_block"]["normalize_block"],
            "normalize_grid": cpu["grid_block"]["normalize_grid"],
            "synchronization": cpu["sync"],
        },
        "cpu": cpu,
        "cuda": gpu,
        "comparison": comparison,
        "gpu_evidence_status": "collected" if gpu_valid else
                               "unavailable — rerun scripts/benchmark_gpu.py on an NVIDIA GPU lab machine",
    }
    out = config.RESULTS_DIR / "gpu_benchmark.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (config.RESULTS_DIR / "gpu_summary.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(["configuration", "device", "backend", "preprocess_ms", "inference_ms",
                         "total_ms", "speedup_vs_cpu", "evidence"])
        writer.writerow(["CPU", comparison["cpu"]["device"], comparison["cpu"]["backend"],
                         comparison["cpu"]["median_preprocess_ms"], comparison["cpu"]["median_inference_ms"],
                         comparison["cpu"]["median_total_ms"], 1.0, "collected"])
        writer.writerow(["CUDA", comparison["cuda"]["device"], comparison["cuda"]["backend"],
                         comparison["cuda"]["median_preprocess_ms"], comparison["cuda"]["median_inference_ms"],
                         comparison["cuda"]["median_total_ms"], comparison["cuda"]["speedup_vs_cpu"],
                         "collected" if gpu_valid else "unavailable"])

    labels = ["CPU preprocess", "CPU inference"]
    values = [comparison["cpu"]["median_preprocess_ms"], comparison["cpu"]["median_inference_ms"]]
    colors = ["#39a0ed", "#1d6fa5"]
    if gpu_valid:
        labels += ["CUDA preprocess", "CUDA inference", "H2D", "D2H"]
        values += [comparison["cuda"]["median_preprocess_ms"], comparison["cuda"]["median_inference_ms"],
                   comparison["cuda"]["median_host_to_device_ms"], comparison["cuda"]["median_device_to_host_ms"]]
        colors += ["#f2a93b", "#c87823", "#8b5cf6", "#6d4ac0"]
    fig, ax = plt.subplots(figsize=(9, 4.5))
    ax.bar(labels, values, color=colors)
    ax.set_title("Detector timing breakdown — identical images"
                 + (" (no NVIDIA GPU: CPU evidence only)" if not gpu_valid else ""))
    ax.set_ylabel("median milliseconds")
    ax.grid(axis="y", alpha=0.3)
    fig.tight_layout()
    fig.savefig(config.RESULTS_DIR / "gpu_benchmark.png", dpi=150)
    plt.close(fig)

    print(f"Wrote {out}")
    print(f"GPU evidence: {report['gpu_evidence_status']}")


if __name__ == "__main__":
    main()
