"""Distributed candidate search with mpi4py (mandatory MPI component).

Rank 0 reads the manifest-derived job, broadcasts the query fingerprint,
scatters variable-sized candidate batches (MPI_Scatterv) and gathers results
(MPI_Gatherv). Every worker recomputes SHA-256 and pHash from candidate bytes.
MPI_Wtime measures wall-clock time, per-rank compute time and collection time.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from . import config, fingerprints

try:
    from mpi4py import MPI
    MPI_AVAILABLE = True
except Exception:  # pragma: no cover - MPI is mandatory but import may fail on a bad install
    MPI = None
    MPI_AVAILABLE = False


def canonical(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def score_candidate(candidate: dict, query: dict) -> dict | None:
    """Worker-side fingerprinting and 60%-threshold qualification."""
    path = Path(candidate["candidate_path"])
    try:
        data = path.read_bytes()
        fp = fingerprints.fingerprints_from_bytes(data)
    except Exception as exc:
        return {
            "id": candidate["id"], "source_id": candidate["source_id"],
            "category": candidate["category"], "source_name": candidate["source_name"],
            "source_ref": candidate["source_ref"], "url": candidate["url"],
            "candidate_path": str(path), "sha256": candidate["sha256"],
            "phash": candidate["phash"], "similarity": 0.0, "exact": False,
            "collected_at": candidate.get("collected_at", ""),
            "label": candidate.get("label", "unknown"),
            "metadata_profile": candidate.get("metadata_profile", "unknown"),
            "error": f"unreadable candidate: {exc}",
        }
    exact, similarity = fingerprints.match_score(
        query["sha256"], query["phash"], fp.sha256, fp.phash
    )
    if not exact and similarity < float(query["threshold"]):
        return None
    return {
        "id": candidate["id"],
        "source_id": candidate["source_id"],
        "category": candidate["category"],
        "source_name": candidate["source_name"],
        "source_ref": candidate["source_ref"],
        "url": candidate["url"],
        "candidate_path": str(path),
        "sha256": fp.sha256,
        "phash": fp.phash,
        "similarity": similarity,
        "exact": exact,
        "collected_at": candidate.get("collected_at", ""),
        "label": candidate.get("label", "unknown"),
        "metadata_profile": candidate.get("metadata_profile", "unknown"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def deduplicate(matches: list[dict]) -> list[dict]:
    best: dict[tuple[str, str], dict] = {}
    for match in matches:
        if match.get("error"):
            continue
        key = (match["sha256"], match["source_ref"])
        prior = best.get(key)
        if prior is None or match["similarity"] > prior["similarity"]:
            best[key] = match
    return sorted(best.values(), key=lambda m: (-m["similarity"], m["id"]))


def mpi_search(job: dict) -> dict:
    """Run the distributed search. Called in every rank; only rank 0 returns results."""
    if not MPI_AVAILABLE:
        raise RuntimeError("mpi4py is not available")
    comm = MPI.COMM_WORLD
    rank = comm.Get_rank()
    size = comm.Get_size()
    t_start = MPI.Wtime()

    # MPI_Bcast: query fingerprint and threshold reach every worker.
    query_blob = canonical(job["query"]) if rank == 0 else None
    query_blob = comm.bcast(query_blob, root=0)
    query = json.loads(query_blob.decode("utf-8"))
    t_broadcast = MPI.Wtime()

    # MPI_Scatterv: variable-sized, load-balanced batches across ranks.
    if rank == 0:
        payloads = [canonical(c) for c in job["candidates"]]
        flat = np.frombuffer(b"".join(payloads), dtype=np.uint8)
        # Balanced partition of CANDIDATES (not bytes) across ranks.
        base, extra = divmod(len(payloads), size)
        send_counts = np.zeros(size, dtype=np.int32)
        send_displs = np.zeros(size, dtype=np.int32)
        cursor = 0
        for i in range(size):
            take = base + (1 if i < extra else 0)
            chunk_bytes = sum(len(p) for p in payloads[cursor:cursor + take])
            send_counts[i] = chunk_bytes
            send_displs[i] = cursor_bytes = sum(len(p) for p in payloads[:cursor])
            cursor += take
        scattered_bytes = int(flat.size)
    else:
        flat = None
        send_counts = send_displs = None
        scattered_bytes = 0

    if size > 1:
        # Each rank learns its exact byte count via MPI_Scatter, then receives its
        # variable-sized batch through MPI_Scatterv.
        local_count = comm.scatter(send_counts if rank == 0 else None, root=0)
        local_buf = np.empty(int(local_count), dtype=np.uint8)
        comm.Scatterv([flat, send_counts, send_displs, MPI.BYTE] if rank == 0 else None,
                      local_buf, root=0)
    else:
        local_buf = flat if flat is not None else np.empty(0, dtype=np.uint8)
    t_scatter = MPI.Wtime()

    local_candidates = []
    if len(local_buf):
        blob = bytes(local_buf).decode("utf-8")
        decoder = json.JSONDecoder()
        idx = 0
        while idx < len(blob):
            while idx < len(blob) and blob[idx].isspace():
                idx += 1
            if idx >= len(blob):
                break
            item, end = decoder.raw_decode(blob, idx)
            local_candidates.append(item)
            idx = end

    t_compute_start = MPI.Wtime()
    local_results = []
    errors = 0
    for candidate in local_candidates:
        result = score_candidate(candidate, query)
        if result and result.get("error"):
            errors += 1
        if result:
            local_results.append(result)
    compute_time = MPI.Wtime() - t_compute_start
    t_gather_start = MPI.Wtime()

    result_blob = canonical(local_results)
    send_count = np.array([len(result_blob)], dtype=np.int32)
    all_counts = None
    if rank == 0:
        all_counts = np.zeros(size, dtype=np.int32)
    comm.Gather(send_count, all_counts if rank == 0 else None, root=0)
    if rank == 0:
        total_bytes = int(all_counts.sum())
        recv_buf = np.empty(total_bytes, dtype=np.uint8)
        displs = np.zeros(size, dtype=np.int32)
        for i in range(1, size):
            displs[i] = displs[i - 1] + int(all_counts[i - 1])
    else:
        recv_buf = np.empty(0, dtype=np.uint8)
        displs = None
    comm.Gatherv(np.frombuffer(result_blob, dtype=np.uint8),
                 [recv_buf, all_counts, displs, MPI.BYTE] if rank == 0 else None, root=0)

    stats = {
        "rank": rank,
        "candidates": len(local_candidates),
        "qualified": len(local_results),
        "compute_s": round(compute_time, 6),
        "errors": errors,
    }
    all_stats = comm.gather(stats, root=0)
    comm.Barrier()
    t_end = MPI.Wtime()

    if rank != 0:
        return {}

    collected: list[dict] = []
    if len(recv_buf):
        blob = bytes(recv_buf).decode("utf-8")
        decoder = json.JSONDecoder()
        idx = 0
        while idx < len(blob):
            while idx < len(blob) and blob[idx].isspace():
                idx += 1
            if idx >= len(blob):
                break
            chunk, end = decoder.raw_decode(blob, idx)
            collected.extend(chunk)
            idx = end

    matches = deduplicate(collected)
    ranks = all_stats or []
    loads = [s["candidates"] for s in ranks] or [0]
    return {
        "matches": matches,
        "qualified_count": len(matches),
        "rejected_count": len(job["candidates"]) - len(matches),
        "no_match": not matches,
        "unavailable_sources": job.get("unavailable_sources", []),
        "selected_sources": job.get("selected_sources", []),
        "mode": job.get("mode", "general"),
        "disclaimer": job.get("disclaimer", ""),
        "metrics": {
            "execution": "mpi4py / MPI_COMM_WORLD",
            "mpi_ranks": size,
            "wall_s": round(t_end - t_start, 6),
            "broadcast_s": round(t_broadcast - t_start, 6),
            "scatter_s": round(t_scatter - t_broadcast, 6),
            "compute_max_s": round(max((s["compute_s"] for s in ranks), default=0.0), 6),
            "collect_s": round(t_end - t_gather_start, 6),
            "communication_bytes": int(scattered_bytes + int(all_counts.sum()) + len(query_blob)),
            "candidate_count": len(job["candidates"]),
            "rank_workload": ranks,
            "load_balance": round(min(loads) / max(loads), 4) if max(loads) else 1.0,
            "errors": sum(s["errors"] for s in ranks),
            "measured_with": "MPI.Wtime()",
            "includes_result_collection": True,
        },
    }


def serial_search(job: dict) -> dict:
    """Honest fallback when mpiexec is unavailable; never labelled as MPI."""
    t0 = time.perf_counter()
    results = []
    for candidate in job["candidates"]:
        match = score_candidate(candidate, job["query"])
        if match:
            results.append(match)
    elapsed = time.perf_counter() - t0
    matches = deduplicate(results)
    return {
        "matches": matches,
        "qualified_count": len(matches),
        "rejected_count": len(job["candidates"]) - len(matches),
        "no_match": not matches,
        "unavailable_sources": job.get("unavailable_sources", []),
        "selected_sources": job.get("selected_sources", []),
        "mode": job.get("mode", "general"),
        "disclaimer": job.get("disclaimer", ""),
        "metrics": {
            "execution": "serial-fallback (mpiexec unavailable)",
            "mpi_ranks": 1,
            "wall_s": round(elapsed, 6),
            "compute_max_s": round(elapsed, 6),
            "collect_s": 0.0,
            "communication_bytes": 0,
            "candidate_count": len(job["candidates"]),
            "rank_workload": [{"rank": 0, "candidates": len(job["candidates"]),
                               "qualified": len(matches), "compute_s": round(elapsed, 6), "errors": 0}],
            "load_balance": 1.0,
            "errors": 0,
            "measured_with": "time.perf_counter()",
            "includes_result_collection": True,
        },
    }


def run_job(job: dict, ranks: int | None = None) -> dict:
    """Launch MPI via mpiexec; fall back to an explicitly labelled serial run."""
    ranks = int(ranks or job.get("mpi_ranks") or 1)
    mpiexec = shutil.which(config.MPIEXEC) or (
        config.MPIEXEC if Path(config.MPIEXEC).exists() else None
    )
    if not mpiexec or not MPI_AVAILABLE:
        return serial_search(job)

    job_file = config.DATA_DIR / f"mpi_job_{os.getpid()}_{int(time.time() * 1000)}.json"
    output_file = job_file.with_suffix(".out.json")
    job_file.write_text(json.dumps(job), encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(config.BASE_DIR) + os.pathsep + env.get("PYTHONPATH", "")
    try:
        completed = subprocess.run(
            [mpiexec, "-n", str(ranks), sys.executable, "-m", "app.mpi_search",
             "--job-file", str(job_file), "--output", str(output_file)],
            cwd=str(config.BASE_DIR), env=env, capture_output=True, text=True,
            timeout=300,
        )
        if completed.returncode != 0 or not output_file.exists():
            return serial_search(job) | {"launch_error": (completed.stderr or completed.stdout)[-800:]}
        return json.loads(output_file.read_text(encoding="utf-8"))
    except (subprocess.SubprocessError, OSError, json.JSONDecodeError) as exc:
        return serial_search(job) | {"launch_error": str(exc)[:800]}
    finally:
        job_file.unlink(missing_ok=True)
        output_file.unlink(missing_ok=True)


def _cli() -> None:
    parser = argparse.ArgumentParser(description="MPI worker entry point")
    parser.add_argument("--job-file", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()
    job = json.loads(Path(args.job_file).read_text(encoding="utf-8"))
    result = mpi_search(job)
    if MPI.COMM_WORLD.Get_rank() == 0:
        Path(args.output).write_text(json.dumps(result), encoding="utf-8")


if __name__ == "__main__":
    _cli()
