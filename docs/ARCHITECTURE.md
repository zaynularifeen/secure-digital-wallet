# Architecture and workflow

## Updated workflow (assignment Figure 1 equivalent)

```mermaid
flowchart TD
    A[Authenticated user] --> B[Upload image]
    B --> C[Validate type/size\nassign ID + timestamp]
    C --> D[SHA-256 + 64-bit pHash\nFernet-encrypted storage]
    D --> E{Scan mode}
    E -->|General| F[All 4 authorized categories]
    E -->|Custom| G[Validated selected sources only]
    F --> H[Build MPI job: candidates, unavailable sources]
    G --> H
    H --> I[RANK 0: MPI_Bcast query]
    I --> J[MPI_Scatterv balanced candidate batches]
    J --> K[Workers: SHA-256 + pHash + similarity]
    K --> L[MPI_Gatherv results + MPI_Wtime metrics]
    L --> M[Dedup, source/URL, similarity, timestamp]
    M --> N{exact or similarity >= 60%?}
    N -->|no| O[Record no-match / below threshold]
    N -->|yes| P[CUDA resize+normalize kernel]
    P --> Q[PyTorch GPU inference\nmodel likelihood 0-100%]
    Q --> R[EXIF forensics + flags\nGPS restricted]
    R --> S[Hash-linked audit append]
    S --> T[Evidence ZIP + user review]
    T --> U[Simulated NCCIA handoff\nexplicit consent]
```

## Components and responsibilities

| Component | File | Responsibility |
| --- | --- | --- |
| Web/API | `app/main.py` | Auth, upload, scan orchestration, polling, evidence/report routes, static UI |
| Persistence | `app/db.py` | SQLite schema, user-scoped parameterised queries |
| Crypto/session | `app/security.py` | PBKDF2, HttpOnly cookie sessions, bearer-token compatibility, CSRF protection, login throttling, session listing/revocation, password change |
| Fingerprints | `app/fingerprints.py` | SHA-256, DCT-based 64-bit pHash, Hamming similarity |
| Source control | `app/sources.py` | Four-category registry, General/Custom validation, unavailable status |
| Distributed search | `app/mpi_search.py` | MPI communicator, broadcasts, partitioning, gather, timing |
| GPU detection | `app/gpu_detect.py`, `cuda/preprocess_kernel.cu` | Custom CUDA kernels, PyTorch inference, sync/transfers, CPU fallback |
| Forensics | `app/forensics.py` | EXIF, timestamps, editing software, missing/inconsistent flags, GPS policy |
| Integrity | `app/audit.py` | Hash chain, verification, tamper demonstration on a copy |
| Evidence/report | `app/evidence.py` | ZIP manifest with images/metadata/audit/limitations, consented simulation |
| PWA & live deployment | `static/` (manifest, icons, sw.js, app.js), `vercel.mjs`, `Dockerfile` | Installable production interface; Vercel proxies API requests to a persistent FastAPI service running MPI, CPU inference, SQLite, and encrypted file storage. |

## Parallel decomposition

- **Data decomposition:** each candidate record (source, URL/dataset ID, image bytes) is one unit of work.
- **Rank 0:** loads the manifest-derived job, filters by scan scope, broadcasts the query fingerprint (`MPI_Bcast`), balances candidates by count, distributes byte batches (`MPI_Scatterv`), gathers variable-length result payloads (`MPI_Gatherv`) and per-rank workload stats, deduplicates and sorts.
- **Workers:** recompute SHA-256 and pHash from candidate bytes and apply the 60% rule. Only qualifying results cross the gather boundary.
- **Synchronisation/timing:** `MPI.Barrier()` before final timing; `MPI.Wtime()` measures wall, broadcast, scatter, maximum compute and collection phases. Communication byte counts are reported.
- **Fallback:** if `mpiexec` is missing, `serial_search()` runs the identical algorithm and labels itself `serial-fallback`; it is never reported as MPI.

## CUDA kernel and CPU–GPU coordination

`cuda/preprocess_kernel.cu` compiles via `torch.utils.cpp_extension.load_inline` when `nvcc` is available. It uses the selected model's validated channel mean/std:

| Kernel | Grid | Block | Work |
| --- | --- | --- | --- |
| `bilinear_resize_kernel` | `(ceil(224²/256), batch × channels)` | `(16,16)` | one output pixel per thread, uint8 NCHW → float 224×224 |
| `normalize_kernel` | `ceil(batch × channels × 224² / 256)` | `256` | Model processor channel mean/std normalisation |

Input is copied host→device with `.to(device, non_blocking=True)`. Inference runs under `torch.no_grad()`; a CUDA event pair and `torch.cuda.synchronize()` bracket GPU work, and only the scalar logit is copied device→host (`tensor.item()`). Timings for preprocess, event time, H2D and D2H are returned with every score. If `nvcc` is unavailable but CUDA is, equivalent PyTorch CUDA operations are used and labelled `cuda-torch-ops`; without CUDA the label is `cpu-fallback`.

## Audit and evidence integrity

Each audit row contains `prev_hash` (previous row's `record_hash`, starting from 64 zeroes) and its own `record_hash` over canonical JSON. `verify()` recomputes every link and reports the first broken row. `tamper_demo()` backs up the database to a temporary file, modifies one record there, verifies the copy and deletes it; the live chain is untouched.

The evidence ZIP contains the decrypted registered original, matched candidate images, per-match metadata, `audit_chain.json`, `manifest.json`, `README.txt`, and an unsubmitted `complaint_draft.txt`, with SHA-256 for every bundled file and for the package itself.
