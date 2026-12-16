"""MPI performance evaluation: 1, 2, 4 ranks, three trials each.

Uses the same authorized candidate manifest and matching algorithm for every run.
Reports median wall-clock time, speedup, efficiency, communication overhead and
load balance. All timings come from MPI_Wtime inside the MPI program.
"""

from __future__ import annotations

import csv
import json
import platform
import shutil
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

from app import __version__, config, fingerprints, mpi_search, sources  # noqa: E402

RANKS = (1, 2, 4)
TRIALS = 3
SAMPLE = ROOT / "dataset" / "samples" / "genuine_with_gps.png"


def query_from_sample() -> dict:
    fp = fingerprints.fingerprints_from_bytes(SAMPLE.read_bytes())
    return {"sha256": fp.sha256, "phash": fp.phash,
            "threshold": config.MATCH_THRESHOLD}


def job_for(mode: str, source_ids: list[str] | None = None) -> dict:
    return sources.prepare_job(mode, source_ids, query_from_sample(), max(RANKS))


def scope_validation() -> dict:
    general = job_for("general")
    selected = ["surface-public-gallery", "dark-simulated-tor"]
    custom = job_for("custom", selected)
    invalid_ids, error = sources.validate_selection("custom", ["not-a-real-source"])
    return {
        "general": {
            "mode": "general", "selected_sources": general["selected_sources"],
            "candidate_count": len(general["candidates"]),
            "unavailable_sources": [s["source_id"] for s in general["unavailable_sources"]],
            "all_four_categories": sorted({s["category"] for s in general["candidates"]})
            == sorted({c["id"] for c in sources.CATEGORIES}),
        },
        "custom": {
            "mode": "custom", "selected_sources": custom["selected_sources"],
            "candidate_count": len(custom["candidates"]),
            "categories": sorted({c["category"] for c in custom["candidates"]}),
            "restricted_to_selection": all(c["source_id"] in selected for c in custom["candidates"]),
            "smaller_than_general": len(custom["candidates"]) < len(general["candidates"]),
        },
        "invalid_selection": {"ids": invalid_ids, "error": error, "rejected": error is not None},
    }


def main() -> None:
    general_job = job_for("general")
    custom_job = job_for("custom", ["surface-public-gallery", "dark-simulated-tor"])
    trials = []
    for ranks in RANKS:
        for trial in range(1, TRIALS + 1):
            # Alternate mode across trials to exercise General and Custom scope.
            job = general_job if trial % 2 == 1 else custom_job
            result = mpi_search.run_job(job, ranks)
            metrics = result["metrics"]
            trials.append({
                "ranks": ranks, "trial": trial, "mode": job["mode"],
                "wall_s": metrics["wall_s"], "compute_max_s": metrics["compute_max_s"],
                "broadcast_s": metrics.get("broadcast_s", 0.0),
                "scatter_s": metrics.get("scatter_s", 0.0),
                "collect_s": metrics["collect_s"],
                "communication_bytes": metrics["communication_bytes"],
                "load_balance": metrics["load_balance"],
                "candidate_count": metrics["candidate_count"],
                "execution": metrics["execution"],
                "qualified": result["qualified_count"],
                "rank_workload": metrics["rank_workload"],
            })
            print(f"ranks={ranks} trial={trial} mode={job['mode']} "
                  f"wall={metrics['wall_s']:.6f}s exec={metrics['execution']}")

    summaries = []
    baseline = statistics.median([t["wall_s"] for t in trials if t["ranks"] == 1])
    for ranks in RANKS:
        rows = [t for t in trials if t["ranks"] == ranks]
        median_wall = statistics.median(t["wall_s"] for t in rows)
        speedup = baseline / median_wall
        summaries.append({
            "ranks": ranks,
            "trials": len(rows),
            "median_wall_s": round(median_wall, 6),
            "min_wall_s": round(min(t["wall_s"] for t in rows), 6),
            "max_wall_s": round(max(t["wall_s"] for t in rows), 6),
            "speedup": round(speedup, 3),
            "ideal_speedup": ranks,
            "efficiency_pct": round(100 * speedup / ranks, 1),
            "median_compute_max_s": round(statistics.median(t["compute_max_s"] for t in rows), 6),
            "median_communication_bytes": int(statistics.median(t["communication_bytes"] for t in rows)),
            "communication_overhead_s": round(max(0.0, median_wall - statistics.median(
                t["compute_max_s"] for t in rows)), 6),
            "median_load_balance": round(statistics.median(t["load_balance"] for t in rows), 4),
            "rank_workload": rows[-1]["rank_workload"],
            "execution": rows[-1]["execution"],
        })

    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "project": "SecureDigitalWallet CS426 Assignment 3",
        "version": __version__,
        "environment": {
            "python": platform.python_version(), "platform": platform.platform(),
            "mpi_executable": config.MPIEXEC,
            "mpiexec_found": shutil.which(config.MPIEXEC) is not None,
            "candidate_count": len(general_job["candidates"]),
            "matching_algorithm": "SHA-256 exact + 64-bit pHash Hamming similarity, 60% threshold",
            "timing_source": "MPI.Wtime() including result collection",
        },
        "scope_validation": scope_validation(),
        "trials": trials,
        "summary": summaries,
        "notes": [
            "Wall time is measured inside MPI (excludes mpiexec startup).",
            "For small workloads, process startup and collectives dominate; speedup need not be linear.",
            "Custom Scan trials use a restricted source subset; General Scan uses all four categories.",
        ],
    }
    out = config.RESULTS_DIR / "mpi_benchmark.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (config.RESULTS_DIR / "mpi_trials.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=[
            "ranks", "trial", "mode", "wall_s", "compute_max_s", "collect_s",
            "communication_bytes", "load_balance", "candidate_count", "execution", "qualified"])
        writer.writeheader()
        for row in trials:
            writer.writerow({k: row[k] for k in writer.fieldnames})
    with (config.RESULTS_DIR / "mpi_summary.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=[
            "ranks", "trials", "median_wall_s", "speedup", "ideal_speedup", "efficiency_pct",
            "median_communication_bytes", "communication_overhead_s", "median_load_balance", "execution"])
        writer.writeheader()
        for row in summaries:
            writer.writerow({k: row[k] for k in writer.fieldnames})

    ranks = [s["ranks"] for s in summaries]
    walls = [s["median_wall_s"] for s in summaries]
    speeds = [s["speedup"] for s in summaries]
    fig, axes = plt.subplots(1, 3, figsize=(15, 4.2))
    axes[0].bar([str(r) for r in ranks], walls, color="#39a0ed")
    axes[0].set_title("Median MPI wall time (lower is better)")
    axes[0].set_ylabel("seconds")
    axes[1].plot([str(r) for r in ranks], speeds, marker="o", label="measured")
    axes[1].plot([str(r) for r in ranks], ranks, "--", label="ideal")
    axes[1].set_title("Speedup S = T1 / Tp")
    axes[1].legend()
    axes[2].bar([str(r) for r in ranks], [s["efficiency_pct"] for s in summaries], color="#f2a93b")
    axes[2].set_title("Efficiency E = S / p x 100%")
    axes[2].set_ylabel("%")
    for ax in axes:
        ax.set_xlabel("MPI ranks")
        ax.grid(axis="y", alpha=0.3)
    fig.suptitle("SecureDigitalWallet — MPI search benchmark (MPI_Wtime)")
    fig.tight_layout()
    fig.savefig(config.RESULTS_DIR / "mpi_benchmark.png", dpi=150)
    plt.close(fig)

    print(f"Wrote {out}")
    print(f"Wrote {config.RESULTS_DIR / 'mpi_benchmark.png'}")
    for row in summaries:
        print(f"p={row['ranks']} median={row['median_wall_s']:.6f}s "
              f"speedup={row['speedup']:.2f} efficiency={row['efficiency_pct']:.1f}%")


if __name__ == "__main__":
    main()
