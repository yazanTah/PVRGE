<div align="center">

# ⟁ P V R G E
### *Neoclassical Forensic Media Cleanser*

[![Live Demo](https://img.shields.io/badge/LIVE%20DEMO-flow--c2pa.onrender.com-e5c158?style=for-the-badge&labelColor=070709&color=e5c158)](https://flow-c2pa.onrender.com)
[![Author](https://img.shields.io/badge/ENGINEERED%20BY-yazanTah-ffffff?style=for-the-badge&labelColor=070709&logo=github)](https://github.com/yazanTah)
[![Targets](https://img.shields.io/badge/TARGETS-C2PA%20%7C%20JUMBF%20%7C%20SYNTHID%20%7C%20GOOGLE%20VEO-e5c158?style=for-the-badge&labelColor=070709)](https://flow-c2pa.onrender.com)
[![Version](https://img.shields.io/badge/VERSION-3.0.0-e5c158?style=for-the-badge&labelColor=070709)](https://github.com/yazanTah/PVRGE)
[![License: MIT](https://img.shields.io/badge/LICENSE-MIT-e5c158?style=for-the-badge&labelColor=070709)](LICENSE)
[![Python](https://img.shields.io/badge/PYTHON-%E2%89%A53.10-3776ab?style=for-the-badge&labelColor=070709&logo=python)](main.py)

<br/>

```
  _____   __      __  _____     _____   ______
 |  __ \  \ \    / / |  __ \   / ____| |  ____|
 | |__) |  \ \  / /  | |__) | | |  __  | |__
 |  ___/    \ \/ /   |  _  /  | | |_ | |  __|
 | |         \  /    | | \ \  | |__| | | |____
 |_|          \/     |_|  \_\  \_____| |______|
```

<p align="center">
  <b>Strip container provenance, normalize camera identity, and perturb the pixel lattice that statistical watermarks depend on.</b><br/>
  <i>v3.0.0 — every clean is followed by a byte-level forensic audit of the output.</i>
</p>

</div>

---

## 1. What Actually Causes the "AI-generated" Label

A platform deciding whether to label a video or image reads several independent surfaces. P V R G E attacks the ones that are physically present in the file, and is honest about the one it can only perturb probabilistically.

| Surface | Where it lives | What P V R G E does |
|---|---|---|
| C2PA / JUMBF manifest | `uuid` / `jumb` / `jumbf` boxes, `manifest_store`, `c2pa` tokens | **Physically removed** from the container |
| XMP / EXIF / PNG text | `udta`, `meta`, `iTXt`/`tEXt`, JPEG APP, WebP `EXIF` | **Physically removed** by re-mux or re-encode |
| Muxer fingerprints | `Lavf`, `Lavc`, `FFMP`, encoder tags | **Neutralized** with same-length byte patches |
| Container identity | handler names, vendor tags, creation timestamps | **Normalized** to a plausible camera profile |
| Filename | `flow_...`, `veo_...`, raw generator names | **Renamed** to camera-roll conventions |
| Pixel-watermark (SynthID) | statistical signal inside pixels | **Perturbed** in Deep / Paranoid (probabilistic) |
| Platform ML classifier | server-side, opaque, changes over time | **Not guaranteed** — no tool can promise this |

> **The honest guarantee:** after a clean, P V R G E re-scans the output and reports exactly what it found. Container signals are verified byte-for-byte. Pixel-watermark disruption is probabilistic and depends on the detector, the codec, and the amount of perturbation the content can tolerate.

---

## 2. Three Purification Protocols

### I. Quick Lossless — *container-only, zero re-encode*
- Bitexact stream copy (`-c:v copy -c:a copy`), no pixel changes.
- Rebuilds the `moov` box without `udta`, non-HEIF `meta`, `uuid`, `jumb`, `jumbf`, `free`, `skip`.
- Replaces dropped top-level boxes with zeroed `free` boxes of the **same byte size**, and pads `moov` back to its original length so `stco`/`co64` chunk offsets remain valid.
- Patches handler names, `FFMP` vendor tags, and creation/modification times in place.
- Strips `Lavf` / `Lavc` encoder tags; `-fflags +bitexact` keeps the muxer from writing new ones.
- **Use when:** you need the original pixels and the fastest path to a clean container.
- **Not enough when:** the risk is a pixel-level watermark. Quick mode leaves pixels untouched.

### II. Deep Launder — *pixel-lattice perturbation*
- Re-encodes through `libx264` CRF 20 (`veryfast`, `tune film`), 4% scale round-trip, micro-rotation + center crop, 30 fps, temporal noise, micro-contrast, Gaussian blur, unsharp mask.
- Audio is re-encoded to AAC 192 kbps / 48 kHz / stereo.
- The filter chain is deliberately modest: it targets the frequency-domain statistics watermarks rely on while keeping the result visually clean.
- **Use when:** you want a reasonable chance of disturbing a statistical pixel watermark without destroying the footage.

### III. Paranoid — *geometry, timing, and stronger perturbation*
- Everything in Deep, plus CRF 18, stronger noise and blur, a 0.15° image rotation, a 0.985× video time-base (`setpts=0.985*PTS`, VFR output), and matching audio tempo (`atempo=1.0152`).
- **Use when:** the content can tolerate a ~1.5% timing change and you want the most aggressive pixel perturbation the engine offers.
- **Trade-off:** `-shortest` trims to the shorter stream; playback timing is intentionally altered; some editors may re-conform it.

### Images and animations
- **Quick:** decode → optional EXIF orientation → re-encode with no metadata (JPEG q95 progressive, PNG optimize + compress level 9, WebP q95 method 4).
- **Deep / Paranoid:** adds a 2% / 3% resize round-trip, per-channel noise, micro-contrast, Gaussian blur, and unsharp mask.
- Animated GIF / WebP / APNG are processed frame-by-frame (up to 300 frames) and saved with their animation preserved.
- Alpha is preserved in PNG and WebP; JPEG is flattened onto white.

---

## 3. What "Verified Clean" Means

Every `/api/clean` response contains a `verification` block produced by re-opening the finished output and running the same inspector used by the standalone audit CLI.

```json
{
  "verified_clean": true,
  "risk_level": "Clean",
  "signatures_remaining": 0,
  "suspicious_boxes_remaining": 0,
  "metadata_boxes_remaining": 0,
  "bytes_scanned": 2735,
  "sha256": "…"
}
```

`verified_clean` is `true` only when the post-clean audit reports `risk_level == "Clean"` and no contamination. The inspector reports one of:

- `Flagged (C2PA provenance)` — C2PA/JUMBF boxes or manifest tokens found
- `Flagged (AI signatures)` — SynthID / Veo / Flow / generator tokens found
- `Suspicious (XMP metadata)` — XMP/RDF metadata found
- `Trace (muxer fingerprint)` — Lavf/Lavc/FFmpeg/FFMP traces found
- `Suspicious (metadata boxes)` — removable metadata boxes but no known token
- `Clean` — no signatures, no metadata boxes

### Scan scope
- **MP4 / MOV:** parses the full top-level box tree, scans every box except `mdat` (in 4 MB chunks with 64-byte overlap), and fully scans `moov` up to 64 MB. It also reads `ffprobe` format and stream tags, hashes the entire file, and reports the box tree.
- **PNG / JPEG / WebP / GIF:** walks metadata chunks or marker segments only and skips compressed pixel data. `caBX` (C2PA PNG) is always suspicious.
- **Matroska / AVI / unknown:** partial scan of the first 4 MB and last 2 MB plus container tags. This is a heuristic, not a full parse.
- **Not scanned:** the inside of `mdat` / compressed pixel data, where C2PA manifests are not stored. A concealed payload inside pixel data would not be found as a container signature.

### Risk levels and contamination
`contaminated` is true when the inspector finds C2PA, AI, XMP, or muxer signatures, or a C2PA provenance box. Metadata-only boxes are suspicious but not by themselves proof of AI origin. After cleaning, `metadata_boxes_remaining` is the count of removable metadata boxes still present; `suspicious_boxes_remaining` counts `uuid`/`jumb`/`jumbf`/`caBX` boxes left.

---

## 4. Quick Start

### Requirements
- Python **3.10+**
- `ffmpeg` and `ffprobe` on `PATH` (or set `FFMPEG_BIN` / `FFPROBE_BIN`)
- Pillow, FastAPI, Uvicorn, python-multipart, aiofiles (installed from `requirements.txt`)

### Local
```bash
git clone https://github.com/yazanTah/PVRGE.git
cd PVRGE
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python main.py
# → http://localhost:8000
```

or:

```bash
./start.sh
```

Windows: double-click `start.bat`, or run the same `pip install` plus `python main.py`.

### Docker
```bash
docker build -t pvrge .
docker run --rm -p 8000:8000 -e PORT=8000 pvrge
```

The image runs as a non-root user (`pvrge`, UID 10001) on `python:3.11-slim` with `ffmpeg`, `curl`, and a container `HEALTHCHECK` against `/api/health`.

---

## 5. REST API

Base URL: `http://localhost:8000`. All media endpoints accept multipart uploads. Limits are configurable (see §9).

### `GET /api/health` · `GET /api/status`
```json
{
  "status": "ok",
  "engine": "PVRGE",
  "version": "3.0.0",
  "ffmpeg_available": true,
  "max_upload_mb": 150,
  "max_concurrency": 2,
  "max_batch_files": 12,
  "max_zip_files": 50,
  "modes": ["quick", "deep", "paranoid"],
  "devices": ["auto", "iphone", "android", "pixel", "neutral"]
}
```

### `POST /api/verify`
Inspects a file without cleaning it. Deletes the temporary upload immediately.

```bash
curl -F "file=@clip.mp4" http://localhost:8000/api/verify
```

Returns the full audit: `risk_level`, `contaminated`, `signatures`, `suspicious_boxes`, `metadata_boxes`, `boxes`, `raw_tags`, `scan`, `sha256`.

### `POST /api/clean`
Fields: `file` (multipart), `mode` = `quick` | `deep` | `paranoid`, `device` = `auto` | `iphone` | `android` | `pixel` | `neutral`.

```bash
curl -F "file=@clip.mp4" -F "mode=deep" -F "device=auto" \
  http://localhost:8000/api/clean
```

Response shape (abridged):

```json
{
  "success": true,
  "mode": "deep",
  "device": "android",
  "elapsed_seconds": 1.42,
  "output_filename": "VID_20261026_082713.mp4",
  "output_url": "/outputs/VID_20261026_082713.mp4",
  "is_video": true,
  "before_audit": { "risk_level": "Flagged (C2PA provenance)", "…": "…" },
  "after_audit": { "risk_level": "Clean", "…": "…" },
  "assessment": {
    "was_contaminated": true,
    "status_before": "BAD (CONTAMINATED)",
    "status_after": "VERIFIED CLEAN",
    "c2pa_verdict": "FLAGGED → STRIPPED",
    "ai_verdict": "AI SIGNATURES → PURGED",
    "synthid_verdict": "PIXEL LATTICE PERTURBED (PROBABILISTIC)",
    "actions_taken": ["…"]
  },
  "verification": { "verified_clean": true, "risk_level": "Clean", "…": "…" },
  "pipeline": ["forensic-audit", "deep-reencode", "container-sanitize", "timestamp-normalize", "post-audit"]
}
```

### `POST /api/clean-batch`
Fields: `files` (one or more multipart files), `mode`, `device`. Maximum **12** files per request.

```bash
curl -F "files=@a.mp4" -F "files=@b.mp4" -F "mode=quick" \
  http://localhost:8000/api/clean-batch
```

Returns `{ success, mode, device, count, items: [...], errors: [...] }`. Per-file failures do not abort the batch.

### `POST /api/export-zip`
JSON body: `{ "filenames": ["VID_2026….mp4", "IMG_2026….JPG"] }`. Only basenames that exist in `outputs/` are included; maximum **50** files.

```bash
curl -X POST http://localhost:8000/api/export-zip \
  -H "Content-Type: application/json" \
  -d '{"filenames":["VID_2026….mp4","IMG_2026….JPG"]}'
```

Returns `{ success, zip_url: "/outputs/stealth_media_….zip", zip_filename, count }`.

### `GET /api/history`
Returns the 30 most recent cleaned outputs from `outputs/.meta/*.json`, including `filename`, `url`, `size`, `mode`, `device`, `verified_clean`, `risk_level`, and `created_at`.

### Errors
- `413` — upload exceeds `MAX_UPLOAD_MB`
- `415` — unrecognized or unsupported media format (magic-byte sniff, not extension)
- `422` — invalid mode/device/request
- `500` — FFmpeg/Pillow processing failure (detail returned)

Legacy `POST /api/inspect` is kept as an alias of `/api/verify`.

---

## 6. Command-Line Tools

### `verify.py`
```bash
python verify.py clip.mp4
python verify.py clip.mp4 --json
python verify.py clip.mp4 --boxes
```

Prints the forensic report: risk, signatures (label / category / hits / offset), suspicious boxes, metadata boxes, scan scope, and SHA-256. Exit codes: `0` clean, `1` contaminated, `2` error.

### `selftest.py`
```bash
python selftest.py
```

Builds a contaminated MP4 fixture with FFmpeg (`testsrc2` + sine), injects C2PA/Veo/SynthID metadata plus fake `uuid` and `jumb` boxes, creates a contaminated PNG (`PngInfo`) and JPEG (EXIF), then runs Quick, Deep, and Paranoid and asserts that each output is `Clean` with 0 signatures/boxes and remains decodable by `ffprobe`. Prints PASS/FAIL per check and exits non-zero on any failure.

---

## 7. Architecture

```
Browser (index.html + app.js + style.css)
   │  drop / pick files
   ▼
FastAPI (main.py)
   │  magic-byte sniff · size cap · 413/415/422 · CORS · security headers
   │  asyncio.Semaphore(MAX_CONCURRENCY)
   ▼  run_in_threadpool
cleaner.clean_file()
   ├─ inspect_file()            ← pre-clean forensic audit
   ├─ resolve device + capture time + collision-safe camera filename
   ├─ video:
   │    quick  → remux_lossless()      bitexact stream copy
   │    deep   → reencode_laundered()  CRF 20 + noise + geometry
   │    paranoid → reencode_laundered() CRF 18 + setpts + atempo
   │    sanitize_mp4_file()            drop boxes · patch moov · pad/realign stco
   │    second sanitize pass if the audit still finds contamination
   ├─ image: clean_image_file()        metadata-free re-encode + optional laundering
   ├─ os.utime(output, capture time)
   ├─ inspect_file()            ← post-clean forensic audit → verification
   └─ outputs/.meta/<filename>.json sidecar
   ▼
outputs/ → static mount → browser preview + download
uploads/ & outputs/ swept by the lifespan janitor
```

### Sanitizer invariants
1. **`mdat` is never loaded into memory.** It is streamed in 1 MB chunks.
2. **Absolute chunk offsets stay valid.** Dropped top-level boxes become zeroed `free` boxes of identical size; `moov` is padded back to its original payload length; if padding cannot reach 8 bytes, `stco`/`co64` entries are shifted by the exact delta.
3. **Only same-length patches** are used for handler names, vendor IDs, timestamps, and encoder strings. Unknown boxes inside `moov` are preserved.
4. **HEIF-style `meta` boxes** (containing `iprp`/`ipco`/`idat`) are preserved; metadata-only `meta` boxes are dropped.

---

## 8. Deployment (Render)

The repository ships a Render Blueprint (`render.yaml`) and a production `Dockerfile`.

1. Push the repository to GitHub: `https://github.com/yazanTah/PVRGE`.
2. In Render, choose **New → Blueprint** and point at the repo.
3. Render reads `render.yaml`: Docker service `flow-purger`, free plan, Oregon, health check `/api/health`, `PORT=10000`.
4. Add any optional environment variables (below) in the Render dashboard.

The free tier has ephemeral disk and spins down on idle. The janitor deletes uploads older than 30 minutes, media outputs older than 2 hours, ZIP archives older than 30 minutes, and orphaned `.meta` sidecars every 10 minutes. Do not treat the service as durable storage.

---

## 9. Configuration

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | `8000` (`10000` on Render) | HTTP port |
| `MAX_UPLOAD_MB` | `150` | Per-file upload cap |
| `MAX_CONCURRENCY` | `2` | Parallel CPU-heavy cleans |
| `MAX_BATCH_FILES` | `12` | Files per `/api/clean-batch` |
| `MAX_ZIP_FILES` | `50` | Files per `/api/export-zip` |
| `PVRGE_UPLOAD_DIR` | `uploads` | Temporary upload directory |
| `PVRGE_OUTPUT_DIR` | `outputs` | Clean output directory |
| `FFMPEG_BIN` | auto-detect | Explicit FFmpeg path |
| `FFPROBE_BIN` | auto-detect | Explicit ffprobe path |

---

## 10. Camera Identity Profiles

Names and timestamps are cosmetic metadata, not a claim of authorship. Choose a profile or let `device=auto` pick one with weights (iPhone 45%, Android 35%, Pixel 20%):

| Profile | Video | Image |
|---|---|---|
| `iphone` | `IMG_####.MOV` | `IMG_####.JPG` |
| `android` | `VID_YYYYMMDD_HHMMSS.mp4` | `IMG_YYYYMMDD_HHMMSS.jpg` |
| `pixel` | `PXL_YYYYMMDD_HHMMSS.mp4` | `PXL_YYYYMMDD_HHMMSS.jpg` |
| `neutral` | `VID_####.mp4` | `IMG_####.<original ext>` |

Capture time is randomized 2–150 days in the past, between 07:00 and 22:00 local time. The same timestamp is written into `mvhd`/`tkhd`/`mdhd` and applied to the output file's filesystem mtime.

---

## 11. Limits, Risks, and Responsible Use

- **No tool can guarantee a platform will not label content.** Platforms combine container signals with server-side classifiers, perceptual hashes, audio fingerprinting, account history, and human review. P V R G E verifies container hygiene; it cannot verify an opaque remote classifier.
- **SynthID disruption is probabilistic.** Google does not publish the detector. Deep and Paranoid perturb statistics that watermarks commonly rely on, but a detector, a future model, or a more robust watermark may still succeed. Quick leaves pixels untouched and therefore does not attempt pixel-watermark disruption.
- **Re-encoding is lossy.** Deep and Paranoid change pixels and are not reversible. Paranoid changes duration/timing by ~1.5% and can affect audio/video sync in editors. HDR inputs are converted to 8-bit `yuv420p`; no tone-mapping is attempted.
- **Scan coverage is bounded.** MP4 `mdat` is intentionally skipped; Matroska/AVI/unknown formats receive only a head/tail scan. Provenance hidden inside compressed pixel data or an unknown container will not be reported as a signature. The inspector reports what it scanned and how many bytes it covered.
- **Camera identity is cosmetic.** It does not make content truthful, and it should not be used to misrepresent authorship.
- **Legal and platform rules still apply.** Disclosure laws (for example the EU AI Act transparency obligations), copyright, consent, and TikTok/Instagram/YouTube terms can require you to label AI-generated media. Removing provenance to deceive viewers, evade moderation, or infringe rights is your responsibility, not the tool's. P V R G E is provided under MIT with no warranty.

---

## 12. Design System

The interface is deliberately neoclassical-minimal: a single dark canvas, a chiseled shield glyph, Roman-numeral protocol pills, gold accents, and monospace forensic telemetry.

- **Type:** Cinzel for the wordmark, Cormorant Garamond for editorial subtitles, JetBrains Mono for audit data.
- **Palette:** `#070709` void, `#0f1014` surface, `#e5c158` gold, `#f4f1ea` alabaster, `#10b981` verified green, `#ef4444` residual red.
- **Three surfaces:** the machine zone (mode pills + dropzone), the verdict card (audit rows + verification strip), and the media stage (cleaned/original toggle + download).
- **Audit modal:** select any file from the top bar to run `/api/verify` and inspect signatures, suspicious boxes, raw tags, and scan coverage without cleaning.
- **Batch:** up to 12 files, each with its own VERIFIED/RESIDUAL badge, download link, and ZIP export.

---

## 13. License

MIT © 2026 [yazanTah](https://github.com/yazanTah). See [LICENSE](LICENSE).

<div align="center">
  <sub>P V R G E — clean containers, honest verification, no overclaiming.</sub>
</div>
