"""Build the CS426 submission report PDF from verified project artifacts."""

from __future__ import annotations

from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "output" / "pdf" / "SecureDigitalWallet_Assignment_Compliance_Report.pdf"
NAVY = colors.HexColor("#17324d")
BLUE = colors.HexColor("#28628a")
PALE = colors.HexColor("#eaf1f6")
GRAY = colors.HexColor("#526170")
INK = colors.HexColor("#202833")


def styles():
    base = getSampleStyleSheet()
    return {
        "title": ParagraphStyle("ReportTitle", parent=base["Title"], fontName="Helvetica-Bold", fontSize=21, leading=25, textColor=NAVY, alignment=TA_LEFT, spaceAfter=5),
        "subtitle": ParagraphStyle("ReportSubtitle", parent=base["Normal"], fontName="Helvetica", fontSize=10, leading=14, textColor=GRAY, spaceAfter=8),
        "h1": ParagraphStyle("Section", parent=base["Heading1"], fontName="Helvetica-Bold", fontSize=13.5, leading=17, textColor=NAVY, spaceBefore=6, spaceAfter=5),
        "h2": ParagraphStyle("Subsection", parent=base["Heading2"], fontName="Helvetica-Bold", fontSize=10, leading=12, textColor=BLUE, spaceBefore=5, spaceAfter=3),
        "body": ParagraphStyle("Body", parent=base["BodyText"], fontName="Helvetica", fontSize=8.6, leading=11.2, textColor=INK, spaceAfter=4),
        "small": ParagraphStyle("Small", parent=base["BodyText"], fontName="Helvetica", fontSize=7.1, leading=8.7, textColor=GRAY, spaceAfter=3),
        "cell": ParagraphStyle("Cell", parent=base["BodyText"], fontName="Helvetica", fontSize=6.9, leading=8.3, textColor=INK),
        "cellhead": ParagraphStyle("CellHead", parent=base["BodyText"], fontName="Helvetica-Bold", fontSize=7, leading=8.2, textColor=colors.white),
        "bullet": ParagraphStyle("Bullet", parent=base["BodyText"], fontName="Helvetica", fontSize=8.2, leading=10.3, leftIndent=10, firstLineIndent=-7, textColor=INK, spaceAfter=2),
        "code": ParagraphStyle("Code", parent=base["Code"], fontName="Courier", fontSize=7.3, leading=9.2, textColor=INK, backColor=PALE, borderPadding=6, spaceBefore=3, spaceAfter=5),
        "caption": ParagraphStyle("Caption", parent=base["BodyText"], fontName="Helvetica", fontSize=6.8, leading=8.2, textColor=GRAY, alignment=TA_LEFT),
    }


def p(text, style):
    return Paragraph(text, style)


def bullet(text, style):
    return Paragraph("&#8226; " + text, style)


def table(rows, widths, header=True):
    t = Table(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
    cmd = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("GRID", (0, 0), (-1, -1), .3, colors.HexColor("#cbd5df"))]
    if header:
        cmd += [("BACKGROUND", (0, 0), (-1, 0), NAVY), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white)]
    for i in range(1 if header else 0, len(rows)):
        if i % 2 == (1 if header else 0):
            cmd.append(("BACKGROUND", (0, i), (-1, i), PALE))
    t.setStyle(TableStyle(cmd))
    return t


def footer(canvas, doc):
    canvas.saveState()
    w, _ = A4
    canvas.setStrokeColor(colors.HexColor("#d4dde5"))
    canvas.setLineWidth(.5)
    canvas.line(18 * mm, 14 * mm, w - 18 * mm, 14 * mm)
    canvas.setFont("Helvetica", 7.2)
    canvas.setFillColor(GRAY)
    canvas.drawString(18 * mm, 9 * mm, "CS426 - SecureDigitalWallet submission report")
    canvas.drawRightString(w - 18 * mm, 9 * mm, f"Page {doc.page}")
    canvas.restoreState()


def build() -> Path:
    s = styles()
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    doc = SimpleDocTemplate(str(OUTPUT), pagesize=A4, rightMargin=16 * mm, leftMargin=16 * mm, topMargin=15 * mm, bottomMargin=19 * mm, title="SecureDigitalWallet CS426 Assignment 3 Submission Report", author="SecureDigitalWallet project", subject="Submission and demonstration requirements")
    width = A4[0] - 32 * mm
    story = [
        p("SecureDigitalWallet", s["title"]),
        p("CS426 Assignment 3 - Submission and Demonstration Report", s["subtitle"]),
        p("Prepared: 16 December 2026 | Assessment basis: supplied five-page assignment specification", s["body"]),
        p("Executive summary", s["h1"]),
        p("The project provides an authenticated image vault, SHA-256 and perceptual fingerprinting, MPI-distributed matching, pretrained ViT deepfake scoring, EXIF forensics, hash-linked audit verification and downloadable evidence. Its NCCIA handoff is consent-gated and simulated. The isolated acceptance suite passed <b>39/39 checks</b>. MPI scans used four real ranks. The local host had no NVIDIA GPU; CUDA execution was demonstrated separately on a Colab Tesla T4.", s["body"]),
        p("Submission checklist", s["h1"]),
    ]
    rows = [[p("PDF deliverable", s["cellhead"]), p("Project artifact / location", s["cellhead"]), p("Coverage", s["cellhead"])]]
    for a, b, c in [
        ("Source code", "app/, cuda/, scripts/, static/, vercel/", "Included"),
        ("README and commands", "README.md (Windows setup, run, config, tests)", "Included"),
        ("Architecture / flow", "Report section 2", "Included"),
        ("Test dataset", "docs/DATASET.md; data/sources/; dataset/samples/", "188 synthetic/authorized candidates"),
        ("Screenshots", "docs/screenshots/; report section 8", "Historical captures; caveat disclosed"),
        ("Benchmarks / graphs", "results/mpi_* and results/gpu_*", "MPI 1/2/4 ranks; CPU/T4"),
        ("Technical report", "This PDF and docs/SUPERVISOR_COMPLIANCE_REPORT.md", "Included"),
        ("Upload / fingerprint", "app/main.py; app/fingerprints.py", "Upload, ID/time, SHA-256, pHash"),
        ("General / Custom scan", "app/mpi_search.py; app/sources.py", "Four categories / selected sources"),
        ("Threshold / CUDA / metadata", "app/fingerprints.py; cuda/; app/forensics.py", "60%; T4 evidence; missing EXIF handled"),
        ("Integrity / evidence / NCCIA", "app/audit.py; app/evidence.py; reporting API", "Hash check; ZIP; simulated handoff"),
    ]:
        rows.append([p(a, s["cell"]), p(b, s["cell"]), p(c, s["cell"])])
    story.append(table(rows, [width * .23, width * .48, width * .29]))
    story += [Spacer(1, 4), p("NCCIA scope", s["h2"]), p("The assignment calls for a simulated, consent-gated complaint handoff. It does not require a deepfake-list registry/API. The app creates a local SIM-NCCIA reference only after consent, then displays the official channel. No image, evidence package or complaint is automatically transmitted.", s["body"]), PageBreak()]

    story += [p("Architecture and operation", s["title"]), p("End-to-end data flow", s["h1"])]
    flow = [
        [p("Browser UI", s["cellhead"]), p("FastAPI application", s["cellhead"]), p("Authorized corpus + MPI", s["cellhead"])],
        [p("Session cookie; CSRF on writes", s["cell"]), p("Validate upload; derive SHA-256 + pHash; encrypt original", s["cell"]), p("General: all four categories; Custom: selected source IDs", s["cell"])],
        [p("Review results and consent", s["cell"]), p("Persist user-scoped records; EXIF and ViT analysis; audit chain", s["cell"]), p("Rank 0: Bcast -> Scatterv -> workers -> Gatherv", s["cell"])],
        [p("Download evidence ZIP", s["cell"]), p("Evidence: images, sources, times, hashes, metadata, model results", s["cell"]), p("Exact SHA-256 or pHash >= 60%; CUDA when available", s["cell"])],
    ]
    story.append(table(flow, [width / 3] * 3, header=False))
    story.append(p("The browser calls the API. MPI rank 0 coordinates candidate partitioning and gathers matches; qualifying results receive detector and forensic metadata. SQLite stores account-scoped records; encrypted originals and evidence files are stored separately. If CUDA is absent, CPU inference remains available and is labeled. Consent creates a local simulated handoff, not an external submission.", s["body"]))
    story.append(p("Quick setup and execution", s["h1"]))
    commands = 'cd "D:\\Github Projects\\secure-digital-wallet"<br/>python -m venv .venv<br/>.\\.venv\\Scripts\\Activate.ps1<br/>pip install -r requirements.txt<br/>python scripts/generate_dataset.py<br/>python -m uvicorn app.main:app --host 127.0.0.1 --port 8000'
    story.append(p(commands, s["code"]))
    story.append(p("Open http://127.0.0.1:8000. Run `python scripts/smoke_test.py` for the isolated functional acceptance flow. Windows requires Microsoft MPI with mpiexec on PATH; Linux requires OpenMPI and a compatible mpi4py environment. Python 3.11+ and network access for the initial model download are required. CUDA is optional; use the included Colab T4 notebook for the recorded GPU benchmark. The full no-cost demo runs locally; Vercel static hosting alone cannot run persistent storage and MPI workers.", s["body"]))
    story.append(p("Dataset description", s["h1"]))
    rows = [[p("Category", s["cellhead"]), p("Sources", s["cellhead"]), p("Test scope", s["cellhead"])]]
    for row in [
        ("Surface web", "surface-public-gallery; surface-news-archive", "Mock/authorized; one simulated expired token"),
        ("Social media", "social-facebook-dataset; social-instagram-dataset", "Approved snapshot simulation"),
        ("Deep web", "deep-repository-alpha; deep-repository-beta", "Authorized simulation; one simulated outage"),
        ("Dark web", "dark-ti-feed; dark-simulated-tor", "Instructor-authorized fixture / simulation"),
    ]:
        rows.append([p(x, s["cell"]) for x in row])
    story.append(table(rows, [width * .18, width * .47, width * .35]))
    story.append(p("188 candidates span eight source IDs. Fixtures include exact copies, near copies, unrelated images and manipulated variants, with GPS, no-metadata and incomplete-EXIF cases. Upload samples are in dataset/samples/. Custom Scan's example selects two sources and searches 48 candidates. No live web, social-media, Tor or private-account crawling is performed. See docs/DATASET.md.", s["body"]))
    story += [PageBreak(), p("Verification and performance", s["title"]), p("Acceptance result: 39 passed, 0 failed", s["h1"]), p("The 16 December 2026 acceptance run used an isolated temporary database, vault and evidence directory through an ASGI test client. General and Custom MPI scans launched four real ranks against the authorized corpus. Coverage included authentication/CSRF, upload encryption and fingerprints, all four categories, exact/near matches, 60% threshold, unavailable-source status, Custom scope, model outputs, GPS and missing metadata, no-match, evidence ZIP/hash/manifest, consent rejection and simulated handoff, audit tampering, session controls, password change and deletion. Source results: results/acceptance_checks.json.", s["body"]), p("MPI benchmark", s["h1"])]
    rows = [[p(x, s["cellhead"]) for x in ["Ranks", "Median wall time", "Speedup", "Efficiency", "Comm. overhead"]]]
    for values in [("1", "0.275179 s", "1.000x", "100.0%", "0.002931 s"), ("2", "0.182042 s", "1.512x", "75.6%", "0.003116 s"), ("4", "0.159253 s", "1.728x", "43.2%", "0.004009 s")]:
        rows.append([p(x, s["cell"]) for x in values])
    story.append(table(rows, [width * x for x in (.11, .24, .17, .20, .28)]))
    story.append(p("Same 188-candidate corpus; three trials per rank count. MPI.Wtime wall time includes result collection and excludes launcher startup. Scaling is sublinear because fingerprint work is small relative to process startup/communication and rank-0 result handling.", s["body"]))
    story.append(p("CPU and CUDA detector run", s["h1"]))
    story.append(p("Eight identical images: CPU 554.461 ms total; Colab Tesla T4 26.438 ms with custom CUDA preprocessing; 20.972x measured speedup. All eight CPU/T4 scores matched. Local test runtime had torch 2.14.1+cpu and no visible NVIDIA device, so its correctly reported path was cpu-fallback. GPU evidence is separate in results/gpu_benchmark.json and the Colab notebook.", s["body"]))
    graph1, graph2 = ROOT / "results" / "mpi_benchmark.png", ROOT / "results" / "gpu_benchmark.png"
    if graph1.exists() and graph2.exists():
        iw = (width - 8 * mm) / 2
        imgs = [Image(str(graph1), width=iw, height=43 * mm, kind="proportional"), Image(str(graph2), width=iw, height=43 * mm, kind="proportional")]
        story.append(Table([imgs], colWidths=[iw + 4 * mm, iw + 4 * mm], style=TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)])))
        story.append(p("Figure 1. MPI rank scaling (left) and CPU/T4 detector timing (right). Source: results/", s["small"]))
    story += [p("Implementation notes", s["h1"])]
    for item in [
        "The 60% pHash threshold is a similarity filter; matching is advisory and can have false positives/negatives.",
        "The deepfake score is model confidence, not proof or a calibrated manipulated-pixel percentage.",
        "EXIF fields are extracted when present; missing fields are explicitly flagged and GPS is restricted by default.",
        "The evidence ZIP contains relevant images, source references, timestamps, hashes, metadata, per-match detector output, limitations and audit information.",
    ]:
        story.append(bullet(item, s["bullet"]))
    story += [PageBreak(), p("Screenshots and demonstration", s["title"]), p("Screenshot appendix", s["h1"]), p("The repository screenshots are historical interface captures and predate final detector, cookie-auth and acceptance fixes. They illustrate workflow screens only; they are not evidence that the current build renders identically. Current functionality is evidenced by the acceptance JSON and benchmark artifacts. The older result screenshot contains a superseded model label and is omitted here.", s["body"])]
    shots = [("02_vault.png", "Vault and uploaded image workflow"), ("04_scan_controls.png", "General and Custom scan controls"), ("05_audit_integrity.png", "Audit/integrity workflow"), ("06_report_consent.png", "Consent-gated report workflow")]
    cell_width, cell_height = (width - 8 * mm) / 2, 61 * mm
    cells = []
    for filename, caption in shots:
        path = ROOT / "docs" / "screenshots" / filename
        if path.exists():
            im = Image(str(path), width=cell_width - 4 * mm, height=cell_height - 11 * mm, kind="proportional")
            cells.append([im, p(caption + " (historical capture)", s["caption"])])
    if cells:
        grid_rows = []
        for i in range(0, len(cells), 2):
            pair = cells[i:i + 2]
            row = []
            for cell in pair:
                row.append(Table([[cell[0]], [cell[1]]], colWidths=[cell_width - 2 * mm], style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 1), ("RIGHTPADDING", (0, 0), (-1, -1), 1), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2)])))
            if len(row) == 1:
                row.append("")
            grid_rows.append(row)
        story.append(Table(grid_rows, colWidths=[cell_width, cell_width], style=TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 2), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)])))
    story += [PageBreak(), p("Live demonstration script and limitations", s["title"]), p("Demonstration sequence", s["h1"])]
    for step in [
        "Register and sign in; upload a synthetic sample. Show its ID/time, SHA-256 and pHash, then explain encrypted storage.",
        "Run General Scan; show the four source categories, MPI rank execution, 60% filter, matches and unavailable sources.",
        "Run Custom Scan on two sources. Confirm selected-source restriction and rejection of an unknown source ID.",
        "Review deepfake score, model name and threshold. Show GPS restriction and the sample with missing metadata.",
        "Verify the audit chain; run the tamper-copy demonstration; download the evidence ZIP and inspect its manifest/hash.",
        "Open NCCIA handoff; show consent is required, create a simulated reference, and point to the official channel. State explicitly that no report is transmitted.",
    ]:
        story.append(bullet(step, s["bullet"]))
    story.append(p("Limitations and responsible interpretation", s["h1"]))
    for item in [
        "The 188-item dataset is synthetic/authorized and does not represent live internet coverage.",
        "Perceptual matches and model results are leads, not proof; detector performance has not been independently validated for real-world casework.",
        "NCCIA reporting is local simulation only; there is no registry lookup or government API integration.",
        "CUDA was measured on a temporary Colab Tesla T4; the local app falls back to CPU when NVIDIA hardware is absent.",
        "Static Vercel hosting alone cannot run persistent SQLite, encrypted storage and MPI workers. The complete no-cost path is local.",
        "The project has not undergone independent security, legal or forensic certification for investigative use.",
    ]:
        story.append(bullet(item, s["bullet"]))
    story.append(p("Artifact index", s["h1"]))
    story.append(p("Setup/source: README.md, app/, cuda/, scripts/, static/, vercel/. Dataset/model: docs/DATASET.md and docs/MODEL_PROVENANCE.md. Results: results/acceptance_checks.json, results/mpi_summary.csv, results/mpi_benchmark.png, results/gpu_summary.csv and results/gpu_benchmark.png. Screenshots: docs/screenshots/ (historical). The editable report is docs/SUPERVISOR_COMPLIANCE_REPORT.md.", s["body"]))
    story.append(p("Conclusion: the tested workflow is functional for the authorized and simulated assignment scope. Live source crawling, automatic NCCIA transmission, guaranteed detector accuracy and local GPU availability are not claimed.", s["body"]))
    doc.build(story, onFirstPage=footer, onLaterPages=footer)
    return OUTPUT


if __name__ == "__main__":
    print(build())
