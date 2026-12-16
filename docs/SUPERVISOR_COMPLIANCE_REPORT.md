# SecureDigitalWallet - CS426 Assignment 3 Submission Report

**Course:** CS426 Parallel and Distributed Computing  
**Assignment:** SecureDigitalWallet (Assignment 3)  
**Prepared:** 16 December 2026  
**Status:** Functional assignment demonstration; source package and evidence are in this repository.

## Executive summary

SecureDigitalWallet is a FastAPI web application for registering images in an authenticated vault, generating SHA-256 and 64-bit perceptual fingerprints, searching an authorized simulated source corpus with MPI, scoring qualifying matches with a pretrained ViT deepfake classifier, extracting image metadata, maintaining a hash-linked audit log, and creating downloadable evidence. The NCCIA handoff is deliberately a consent-gated simulation. It records a local `SIM-NCCIA-*` reference and presents the official channel; it does not transmit user data.

The final isolated acceptance run passed **39/39 checks** on 16 December 2026. MPI was available and General/Custom scan work used four real MPI ranks. The local host had no NVIDIA GPU, so the app reported CPU fallback; CUDA preprocessing and inference were separately exercised on a Google Colab Tesla T4 and benchmarked on eight images. This is assignment demonstration evidence, not a claim of live public-source monitoring, a live government integration, or proof that an image is authentic or manipulated.

## 1. Submission package and rubric map

| PDF item | Included artifact / implementation | Status and scope |
|---|---|---|
| Source code | `app/`, `cuda/`, `scripts/`, `static/`, `vercel/` | Included in project repository |
| README with setup and commands | `README.md` | Windows quick start, dependencies, config, API run and deployment limitations |
| Architecture / flowchart | Section 2 below | End-to-end data flow and runtime components |
| Test dataset description | `docs/DATASET.md`, `data/sources/manifest.json`, `dataset/samples/` | 188 synthetic/authorized candidates, eight sources in four categories; no live crawling |
| Screenshots | `docs/screenshots/` | Existing UI workflow captures, historical; captions explain that they are not current-build verification |
| Benchmarks and graphs | `results/mpi_summary.csv`, `results/gpu_summary.csv`, `results/mpi_benchmark.png`, `results/gpu_benchmark.png` | MPI 1/2/4 ranks, three trials; CPU/T4 eight-image run |
| Technical report | This document and `output/pdf/SecureDigitalWallet_Assignment_Compliance_Report.pdf` | This report includes requirements mapping, operation, measurements, limitations and demo sequence |
| Upload and fingerprint demo | Upload endpoint/UI, `app/fingerprints.py` | Authenticated image upload, ID/time, SHA-256 and pHash; encrypted original |
| General Scan, four categories | `app/mpi_search.py`, `app/sources.py` | Searches available simulated sources in surface, social, deep and dark categories; reports unavailable sources |
| Custom Scan | Same | Scope limited to selected authorized source IDs; unknown IDs rejected |
| MPI rank execution | `app/mpi_search.py`, `results/mpi_benchmark.json` | 1/2/4-rank measurement; normal tested scan used four real ranks |
| Threshold filtering | `app/fingerprints.py`, scan results | Exact SHA-256 or pHash similarity at/above configured 60% threshold |
| CUDA execution | `cuda/preprocess_kernel.cu`, `app/gpu_detect.py`, Colab benchmark | T4 run demonstrated; local API correctly discloses CPU fallback |
| Metadata including missing metadata | `app/forensics.py`, `dataset/samples/` | EXIF extraction, missing/inconsistent flags, GPS restricted by default |
| Integrity checking | `app/audit.py` | Hash-linked audit verification and tampered-copy demonstration |
| Evidence report | `app/evidence.py` | ZIP package with relevant images, references, timestamps, hashes, metadata, model results, limitations and audit |
| NCCIA handoff | Reporting UI/API | Explicit consent, local simulated reference and official link; no automatic transmission |

### NCCIA interpretation

The assignment asks for evidence generation and a user-reviewed simulated complaint handoff. It does not require an NCCIA deepfake-list registry or API. The app does not query a list and does not send complaints or images. A simulated identifier is generated only after explicit consent. The evidence package remains locally available for the user to review and submit through an official channel if appropriate.

## 2. Architecture and data flow

```text
Browser UI
  | HTTPS/local HTTP, HttpOnly session cookie + CSRF-protected writes
  v
FastAPI application ------------------------ Source manifest and authorized corpus
  | upload validation                               |
  | SHA-256 + pHash                                  | General: all four categories
  | encrypt original (Fernet)                         | Custom: selected source IDs
  v                                                  v
SQLite (user-scoped records)                 MPI rank 0 coordinates work
  |                                          Bcast -> Scatterv -> workers
  |                                              -> Gatherv -> deduplicate
  |                                                  |
  |                                      exact SHA-256 / pHash >= 60%
  |                                                  v
  |                                ViT detector: CUDA preprocessing when available
  |                                             else labeled CPU fallback
  |                                                  |
  +---------------- EXIF/GPS restriction <-----------+
  | audit hash chain                                  |
  +--> downloadable evidence ZIP <-------------------+
  |     match/source/time/hash/model/forensics/audit
  +--> consent-gated local SIM-NCCIA record -> official-channel link
        (no network complaint transmission)
```

The browser talks to the FastAPI API. The API validates image content, fingerprints it, and stores the original encrypted. Scan work reads the authorized corpus manifest. Rank 0 distributes candidate fingerprints and collects matches; qualifying matches receive detector and forensic metadata. Scan, upload, audit and reporting actions are persisted in SQLite and/or the encrypted vault. Evidence output is generated for download. CUDA is an optional runtime accelerator; CPU fallback keeps the local app usable when NVIDIA hardware is absent.

## 3. Setup and execution

The complete no-cost demonstration runs locally. It requires Python 3.11+ (Python 3.12 was used for the recorded Windows run), an MPI runtime for distributed scans, and internet access for the first model download unless the model is already cached.

```powershell
cd "D:\Github Projects\secure-digital-wallet"
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/generate_dataset.py
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Open `http://127.0.0.1:8000`. For a repeatable functional check, stop the server if needed and run `python scripts/smoke_test.py`. The recorded acceptance run used an isolated temporary database and storage directories; it did not use the user's existing vault data. Microsoft MPI and `mpiexec` must be installed and discoverable on Windows. Linux uses OpenMPI (for example, `openmpi-bin` and `openmpi-common`) and the corresponding MPI-enabled Python package environment.

CUDA is optional for normal use. Install a compatible NVIDIA driver, CUDA/PyTorch stack and compiler to run the local CUDA extension, or execute the documented [Colab T4 benchmark notebook](https://colab.research.google.com/drive/1ycwuwe4TDOR95AdD6uL7o7D1pwLq4JLJ). The Colab measurement is temporary benchmark evidence and does not provide an always-on GPU service.

## 4. Dataset and scope

The deterministic corpus is generated by `scripts/generate_dataset.py`; its detailed description is `docs/DATASET.md`. It contains **188 candidates** across eight simulated source IDs representing four categories:

| Category | Sources in manifest | Scope note |
|---|---|---|
| Surface web | `surface-public-gallery`, `surface-news-archive` | Authorized/mock gallery; one source reports a simulated expired token |
| Social media | `social-facebook-dataset`, `social-instagram-dataset` | Approved snapshot/dataset simulation, not account scraping |
| Deep web | `deep-repository-alpha`, `deep-repository-beta` | Authorized non-indexed repositories, simulated; one reports an outage |
| Dark web | `dark-ti-feed`, `dark-simulated-tor` | Instructor-authorized threat-intel fixture / simulated resource |

The candidate set contains exact byte copies, visually similar variants, unrelated patterns and manipulated variants, with metadata profiles for GPS-bearing, stripped and incomplete EXIF. Samples in `dataset/samples/` include `genuine_with_gps.png`, `genuine_no_metadata.png`, `deepfake_suspect.png`, `plain_photo.png`, and `outsider_unmatched.png`. General Scan covers all sources and exposes unavailable ones. The documented Custom Scan example covers 48 candidates over two selected sources. These fixtures support correctness and performance demonstrations; they are not representative of internet prevalence or detector accuracy. The application does not crawl live websites, social profiles, Tor or private accounts.

## 5. Implementation and security controls

Registration/login use password hashing and sessions. The browser session is HttpOnly; write requests use CSRF protection. Login throttling, session listing/revocation and password change are implemented. Uploads are file-type/image validated, user-scoped in SQLite, and encrypted at rest in the vault. SHA-256 is used for byte identity; 64-bit pHash similarity is used for near matches. The audit log links each record to the preceding hash and can detect edits. The tamper demonstration modifies a temporary copy, leaving the live chain unchanged.

The matcher includes an exact SHA-256 hit or a pHash score of at least 60%. This is a triage threshold, not an identity determination. The pretrained ViT classifier returns its score, model identity and threshold for qualifying matches. EXIF metadata includes camera/software/time fields where present; missing data is reported as missing rather than inferred. GPS values are restricted in the UI and excluded from evidence by default. The evidence ZIP contains manifest records, relevant image files, source references, hashes, timestamps, metadata/model outputs and audit information. The user must review and consent before the local NCCIA simulation can be created.

## 6. Verification results

The latest acceptance result is **39 passed, 0 failed** (`results/acceptance_checks.json`, run on 16 December 2026). The in-process FastAPI test used isolated database, vault and evidence directories and launched real four-rank MPI scans against the separate authorized corpus. Checks covered authentication/CSRF, encrypted uploads and fingerprints, all four categories, source availability, exact/near matching, 60% threshold filtering, Custom Scan restrictions, model output, GPS restriction and missing metadata, no-match behavior, evidence ZIP/hash/manifest, consent refusal and simulated handoff, audit chain/tampering, sessions, password changes and deletion.

The test host reported `torch 2.14.1+cpu`, no visible NVIDIA device, and the correctly labeled `cpu-fallback` path. CUDA behavior is verified separately in the Colab T4 benchmark artifacts. This distinction matters: the local acceptance result does not claim local CUDA execution.

## 7. Performance results

MPI results use the same 188-candidate corpus and matcher, three trials per rank count. Wall time uses `MPI.Wtime()` and includes MPI result collection; launcher startup is excluded.

| Ranks | Median wall time | Speedup | Parallel efficiency | Communication overhead |
|---:|---:|---:|---:|---:|
| 1 | 0.275179 s | 1.000x | 100.0% | 0.002931 s |
| 2 | 0.182042 s | 1.512x | 75.6% | 0.003116 s |
| 4 | 0.159253 s | 1.728x | 43.2% | 0.004009 s |

The search gets faster at two and four ranks, but speedup is sublinear. The small fingerprint workload, process coordination, communication and rank-0 result handling limit scaling. Use `results/mpi_benchmark.png` and the raw/summary CSV/JSON files for the graph and reproducibility details.

| Detector run | Hardware/backend | Total time for 8 images | Result consistency |
|---|---|---:|---|
| CPU | CPU-only fallback | 554.461 ms | Reference scores |
| CUDA | Google Colab Tesla T4, custom CUDA preprocessing | 26.438 ms | All 8 scores matched CPU |

The observed T4 speedup was **20.972x** for this run. Timing is environment-specific; it is not a service-level promise. See `results/gpu_benchmark.png`, `results/gpu_summary.csv`, raw JSON files and the linked notebook for the recorded setup.

## 8. Screenshot evidence

The repository includes eight workflow screenshots under `docs/screenshots/`. They are historical captures and predate the final detector, cookie-authentication and test fixes. They are included only to illustrate screens/workflow; they must not be cited as proof that the current build renders identically. In particular, the older result capture shows a superseded model label, so it is not used as current model evidence. Current behavior is supported by the 39-check test artifact and benchmark records. The screenshot set includes login, vault, scan controls, audit/integrity, report-consent, dashboard and security views.

## 9. Demonstration script

1. Register and sign in; upload a synthetic fixture. Show image ID/time, SHA-256, pHash and encrypted storage.
2. Run General Scan. Show the four categories, four MPI ranks, candidate matches, 60% threshold, and unavailable-source reporting.
3. Run Custom Scan with two valid source IDs. Show the selected scope and that an unknown source ID is rejected.
4. Review deepfake score/model/threshold and EXIF flags. Include `genuine_no_metadata.png` and the GPS-bearing fixture to show missing-data handling and GPS restriction.
5. Verify the audit chain and run the tamper-copy check. Download the evidence ZIP and inspect hashes, timestamps, source references, metadata and manifest.
6. Open the NCCIA handoff, decline once to show consent enforcement, then consent to create a simulated reference. Explain that no report is sent, and show the official link provided for the user to continue independently.

## 10. Limitations and responsible interpretation

- Candidate sources are synthetic or authorized simulations; coverage is not exhaustive and no live crawling occurs.
- A pHash match is a similarity lead. Scores can produce false positives or false negatives, especially after substantial edits.
- The detector output is model confidence, not a probability guaranteed to be calibrated for this corpus and not proof of manipulation. Model limitations and provenance are documented in `docs/MODEL_PROVENANCE.md`.
- Local execution uses CPU when NVIDIA CUDA is unavailable. The Colab GPU is a benchmark session, not a permanent free hosting resource.
- NCCIA interaction is a local simulation. There is no automated submission, registry lookup, or government API integration.
- Vercel static hosting by itself cannot run persistent SQLite, encrypted file storage and MPI workers. A complete no-cost demonstration runs locally; do not describe the static site as a complete hosted backend.
- The application is a course project and has not undergone independent security, legal or forensic validation for real casework.

## References and artifact index

- Assignment specification: `CS426_SecureDigitalWallet_Assignment_3.pdf`, especially submission and demonstration instructions (section 10) and rubric, pages 1-5.
- Setup and source inventory: `README.md`, `app/`, `cuda/`, `scripts/`, `static/`, `vercel/`.
- Dataset/model notes: `docs/DATASET.md`, `docs/MODEL_PROVENANCE.md`, `docs/TECHNICAL_REPORT.md`.
- Verification and measurements: `results/acceptance_checks.json`, `results/mpi_benchmark.json`, `results/mpi_summary.csv`, `results/mpi_benchmark.png`, `results/gpu_benchmark.json`, `results/gpu_summary.csv`, `results/gpu_benchmark.png`.
- Screenshot set: `docs/screenshots/` (historical interface evidence, with the qualification above).

**Conclusion:** The project has a working, tested assignment workflow within the authorized/simulated scope stated in the specification. Claims of live source monitoring, live NCCIA transmission, guaranteed detector accuracy, or local GPU availability are outside the measured evidence.
