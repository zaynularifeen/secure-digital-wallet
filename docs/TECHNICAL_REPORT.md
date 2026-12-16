# Technical report — SecureDigitalWallet (CS426 Assignment 3)

**Updated:** 2026-12-16 · **Local environment:** Python 3.12.10, Windows 11, Microsoft MPI (`mpiexec` present). **GPU benchmark environment:** Google Colab Tesla T4, PyTorch 2.14.1+cu130, CUDA 13.0, `nvcc` available.

## 1. Goal and implementation summary

The system registers private images in an authenticated web vault, derives SHA-256 and 64-bit pHash fingerprints, searches authorized/simulated surface-web, social-media, deep-web and dark-web sources with MPI workers, scores qualifying matches with a PyTorch model whose preprocessing includes a custom CUDA kernel, extracts EXIF metadata, and produces a user-reviewed evidence package plus a simulated NCCIA complaint handoff. A hash-linked audit log records every sensitive action and detects modifications.

Evidence: [acceptance checks](../results/acceptance_checks.json) (39/39 passed on 2026-12-16 after the detector replacement and packaging fix), [screenshots](screenshots/), source code and benchmark artefacts in this repository.

## 2. Requirements coverage

| Requirement | Implementation / evidence |
| --- | --- |
| Authenticated upload, type/size validation, ID + timestamp | `POST /api/images`; PBKDF2 sessions; magic-byte + Pillow validation; Fernet-encrypted blob |
| SHA-256 + pHash, protected database | `app/fingerprints.py`; SQLite `images` table scoped by user |
| General/Custom Scan, 60% threshold, unavailable sources | `app/sources.py` scope validation; `scan.mode`, `selected_sources`, `unavailable` fields |
| MPI Bcast / Scatterv / Gatherv, rank 0 coordination | `app/mpi_search.py`; verified live with `mpiexec -n 4` and 1/2/4-rank benchmarks |
| Exact or ≥60% pHash qualifies; dedup, source/URL, similarity, timestamp | worker `score_candidate`, rank-0 `deduplicate`, `matches` table |
| CUDA kernel + pretrained deepfake classifier | `cuda/preprocess_kernel.cu`, `app/gpu_detect.py`; Hugging Face ViT checkpoint, strict state loading, grid/block, H2D/D2H, CUDA events documented; CPU fallback labelled |
| Deepfake likelihood, model name, configurable threshold | every match stores `deepfake` JSON with score, label, model, threshold and limitations |
| EXIF/timestamps/camera/software, missing/inconsistent flags, GPS restriction | `app/forensics.py`; UI shows `restricted` GPS by default |
| Evidence package + simulated NCCIA with consent | `app/evidence.py`; ZIP hash verified in acceptance test; consent=false returns HTTP 400 |
| Hash-linked audit + tamper detection | `app/audit.py`; verified live chain and modified copy detection |
| PDC performance evaluation | 1/2/4 ranks × 3 trials, `MPI.Wtime`, speedup/efficiency/comm/load balance; CPU vs CUDA harness |

## 3. MPI search performance

Same authorized manifest (188 candidates), same matching algorithm and threshold for all runs. Wall time is measured inside MPI with `MPI.Wtime()` and includes result collection; `mpiexec` startup is excluded. Trials alternate General (188 candidates) and Custom (48 candidates) mode.

| Ranks | Trials | Median wall (s) | Speedup S=T1/Tp | Efficiency E=S/p×100% | Median comm bytes | Comm overhead (s) | Load balance |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 3 | 0.275179 | 1.000× | 100.0% | 112,168 | 0.002931 | 1.000 |
| 2 | 3 | 0.182042 | 1.512× | 75.6% | 112,170 | 0.003116 | 1.000 |
| 4 | 3 | 0.159253 | 1.728× | 43.2% | 112,174 | 0.004009 | 1.000 |

![MPI benchmark](../results/mpi_benchmark.png)

Raw trials: [mpi_trials.csv](../results/mpi_trials.csv) · [mpi_benchmark.json](../results/mpi_benchmark.json)

**Rank workload (last 4-rank trial):** 47 candidates per rank (balanced, load balance 1.000). Rank 0 performs the extra manifest/dedup work; all 20 qualifying results were produced by rank 0's batch in that trial, illustrating data-dependent imbalance even with equal candidate counts.

**Scope validation:** General selected all 8 sources and reported `surface-news-archive` and `deep-repository-beta` as unavailable. Custom selected `surface-public-gallery` and `dark-simulated-tor`, searched 48 candidates, and used only those two sources. An unknown source ID was rejected.

**Discussion.** Speedup is sublinear because the per-candidate work (32×32 DCT and SHA-256 over a 46 KB PNG) is small relative to MPI startup, broadcast/scatter and gather. At four ranks, process coordination and the rank-0 dedup/DB-free path dominate, so efficiency falls to 43.2%; one trial was also slower than the two-rank median. Scaling would improve with larger candidate batches, fewer larger messages, or moving expensive fingerprint computation into the workers over a longer-running service. Communication volume stays roughly constant because only qualifying results are gathered.

## 4. CPU vs CUDA detection

The same eight synthetic images were analysed by the same fine-tuned ViT deepfake detector in separate CPU and GPU processes. The GPU run used a Colab Tesla T4 with CUDA 13.0; the custom CUDA C++ preprocessing extension compiled and ran using the model processor's 0.5 channel mean/std. CUDA events bracket the model forward pass, `torch.cuda.synchronize()` completes timing, and host-to-device and device-to-host transfers are measured separately. All eight images completed, and all eight CPU/GPU scores matched exactly.

| Configuration | Device used | Backend | Preprocess (ms) | Inference (ms) | H2D (ms) | D2H (ms) | Total (ms) |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |
| CPU-forced | CPU only | `cpu-fallback` | 554.419 | 551.881 | n/a | n/a | 554.461 |
| CUDA | Tesla T4 | `cuda-cpp-extension` | 1.400 | 23.250 | 0.084 | 0.108 | 26.438 |

![Detector timing](../results/gpu_benchmark.png)

The measured total-time speedup was **20.972×** for this eight-image run. The CUDA event median for model inference was 23.213 ms. All CPU/GPU scores matched: 25.63, 26.76, 26.67, 27.37, 23.68, 24.78, 25.39, and 24.23. Raw measurements are in [gpu_benchmark.json](../results/gpu_benchmark.json), [gpu_summary.csv](../results/gpu_summary.csv), and [gpu_cuda_raw.json](../results/gpu_cuda_raw.json). The [Colab GPU benchmark notebook](https://colab.research.google.com/drive/1ycwuwe4TDOR95AdD6uL7o7D1pwLq4JLJ) records the cloud runtime setup and execution. Timings vary with runtime load and should be presented as this run's results, not a general hardware guarantee. The live Vercel interface proxies to a persistent API service; the API service runs CPU inference, while the T4 CUDA measurements remain a separate benchmark. See [MODEL_PROVENANCE.md](MODEL_PROVENANCE.md).

## 5. Correctness, integrity and privacy

The acceptance suite passed **39/39** checks on 2026-12-16 after the detector replacement. It ran with an isolated SQLite database, vault and evidence directory through the ASGI test client, while MPI scans launched four real ranks against the separately mounted authorized corpus. It covered registration/login with HttpOnly cookies and CSRF, login lockout, session revocation, dashboard, audit exports, encrypted uploads, General/Custom scope, matching thresholds, model scores, GPS restriction, evidence ZIP hash and package contents, consent-gated NCCIA simulation, audit tamper detection, missing metadata and deletion. The test output is in [acceptance_checks.json](../results/acceptance_checks.json).

New checks (38‑28 = 10) specifically validate the cookie-based auth flow: HttpOnly `sdw_session` cookie is set on login, the readable `sdw_csrf` cookie is returned to the UI, `X-CSRF-Token` is required for POST/PUT/PATCH/DELETE routes, failed‑login throttling blocks after 5 bad attempts with a 900‑second lockout, `/api/auth/sessions` lists active sessions, `DELETE /api/auth/sessions/{token_hash}` revokes a specific session, `/api/auth/password` changes the password and revokes all other sessions, `/api/dashboard` returns workspace counts and advisory charts, and `/api/audit/export` produces both JSON and CSV with proper content types. The dashboard UI was also added as a new navigable panel.

False positives/negatives are expected: synthetic images sharing the same DCT structure can exceed 60%, while a heavy edit can drop a true copy below it. The UI and report label these as advisory leads. Metadata is never used to infer identity or current location; GPS values are restricted and only included in an evidence ZIP when explicitly enabled. No data is sent to NCCIA or any external service; the final action is a simulated record plus a link to the official channel.

## 6. Conclusion

The delivered system demonstrates data/task decomposition (candidate partitioning), distributed-memory communication (Bcast/Scatterv/Gatherv), CPU-GPU coordination (custom preprocessing kernel, pretrained ViT inference, synchronization), load balancing, and performance measurement in a realistic cybersecurity workflow. MPI and functional evidence are recorded from the local environment; CUDA execution was measured on a Colab T4. The prior synthetic-head baseline has been replaced with a fine-tuned deepfake classifier. Its publisher reports a small 172-image test set and the model targets face images; accuracy claims have not been independently reproduced, so scores remain advisory. The full acceptance suite was rerun after this replacement and passed 39/39.
