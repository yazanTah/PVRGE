"""
P V R G E  //  FastAPI control plane
=====================================
Upload -> forensic audit -> clean -> verified output.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import time
import zipfile
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

import aiofiles
from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from cleaner import (
    ALLOWED_FORMATS,
    CleanerError,
    VERSION,
    clean_file,
    get_ffmpeg_bin,
    human_size,
    inspect_file,
    sniff_format,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def _env_int(name: str, default: int, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


MAX_UPLOAD_MB = _env_int("MAX_UPLOAD_MB", 150)
MAX_UPLOAD_BYTES = MAX_UPLOAD_MB * 1024 * 1024
MAX_CONCURRENCY = _env_int("MAX_CONCURRENCY", 2)
MAX_BATCH_FILES = _env_int("MAX_BATCH_FILES", 12)
MAX_ZIP_FILES = _env_int("MAX_ZIP_FILES", 50)

UPLOAD_DIR = (BASE_DIR / os.getenv("PVRGE_UPLOAD_DIR", "uploads")).resolve()
OUTPUT_DIR = (BASE_DIR / os.getenv("PVRGE_OUTPUT_DIR", "outputs")).resolve()
META_DIR = OUTPUT_DIR / ".meta"

MODES = {"quick", "deep", "paranoid"}
DEVICES = {"auto", "iphone", "android", "pixel", "neutral"}
ALLOWED_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi",
    ".png", ".jpg", ".jpeg", ".webp", ".gif",
}

_semaphore = asyncio.Semaphore(MAX_CONCURRENCY)


# ---------------------------------------------------------------------------
# Housekeeping
# ---------------------------------------------------------------------------

def _sweep_sync() -> None:
    now = time.time()

    if UPLOAD_DIR.exists():
        for entry in UPLOAD_DIR.iterdir():
            try:
                if entry.is_file() and now - entry.stat().st_mtime > 1800:
                    entry.unlink()
            except OSError:
                pass

    if OUTPUT_DIR.exists():
        for entry in OUTPUT_DIR.iterdir():
            if not entry.is_file():
                continue
            try:
                age = now - entry.stat().st_mtime
                is_zip = entry.name.startswith("stealth_media_") and entry.suffix.lower() == ".zip"
                if is_zip and age > 1800:
                    entry.unlink()
                elif not is_zip and age > 7200:
                    entry.unlink()
            except OSError:
                pass

    if META_DIR.exists():
        for entry in META_DIR.glob("*.json"):
            try:
                output_name = entry.name[:-5]
                output_path = OUTPUT_DIR / output_name
                if not output_path.exists() or now - entry.stat().st_mtime > 7200:
                    entry.unlink()
            except OSError:
                pass


async def _janitor_loop() -> None:
    while True:
        await asyncio.sleep(600)
        try:
            await run_in_threadpool(_sweep_sync)
        except Exception:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    for directory in (UPLOAD_DIR, OUTPUT_DIR, META_DIR):
        directory.mkdir(parents=True, exist_ok=True)
    janitor = asyncio.create_task(_janitor_loop())
    try:
        yield
    finally:
        janitor.cancel()
        with suppress(asyncio.CancelledError):
            await janitor


app = FastAPI(
    title="P V R G E",
    version=VERSION,
    description="Forensic provenance cleanser — C2PA/JUMBF/XMP stripping and pixel-lattice laundering.",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    response.headers.setdefault(
        "Content-Security-Policy",
        "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src https://fonts.gstatic.com; script-src 'self'; connect-src 'self'; "
        "base-uri 'none'; form-action 'self'",
    )
    if request.url.path in ("/", "/index.html"):
        response.headers["Cache-Control"] = "no-cache"
    return response


@app.exception_handler(CleanerError)
async def cleaner_error_handler(request, exc: CleanerError):
    return JSONResponse({"detail": str(exc)}, status_code=500)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

class ExportZipRequest(BaseModel):
    filenames: list[str] = Field(default_factory=list)


def _safe_basename(name: str) -> str:
    cleaned = os.path.basename(str(name or "").replace("\\", "/")).strip()
    if cleaned in ("", ".", "..") or "/" in cleaned or "\\" in cleaned:
        return ""
    return cleaned


def _validate_mode_device(mode: str, device: str) -> tuple[str, str]:
    mode = (mode or "quick").strip().lower()
    device = (device or "auto").strip().lower()
    if mode not in MODES:
        raise HTTPException(422, f"Invalid mode '{mode}'. Expected one of: {', '.join(sorted(MODES))}.")
    if device not in DEVICES:
        raise HTTPException(422, f"Invalid device '{device}'. Expected one of: {', '.join(sorted(DEVICES))}.")
    return mode, device


async def _save_upload(upload: UploadFile) -> tuple[Path, str, int]:
    filename = upload.filename or "upload"
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        ext = ".bin"
    dest = UPLOAD_DIR / f"{uuid4().hex}{ext}"
    total = 0
    try:
        async with aiofiles.open(dest, "wb") as handle:
            while True:
                chunk = await upload.read(1024 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, f"File exceeds the {MAX_UPLOAD_MB} MB upload limit.")
                await handle.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise
    if total == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(400, "Uploaded file is empty.")
    fmt = sniff_format(dest)
    if fmt not in ALLOWED_FORMATS:
        dest.unlink(missing_ok=True)
        raise HTTPException(
            415,
            f"Unsupported or unrecognized media format ({fmt}). Accepted: MP4, MOV, WebM, MKV, AVI, PNG, JPEG, WebP, GIF.",
        )
    return dest, fmt, total


async def _run_clean(src: Path, mode: str, device: str) -> dict:
    async with _semaphore:
        return await run_in_threadpool(clean_file, src, OUTPUT_DIR, mode, device)


def _public_result(result: dict) -> dict:
    public = dict(result)
    public.pop("output_path", None)
    public["output_url"] = f"/outputs/{public.get('output_filename', '')}"
    return public


# ---------------------------------------------------------------------------
# API
# ---------------------------------------------------------------------------

@app.get("/api/health")
async def health():
    ffmpeg = get_ffmpeg_bin()
    available = bool(shutil.which(ffmpeg) or os.path.exists(ffmpeg))
    return {
        "status": "ok",
        "engine": "PVRGE",
        "version": VERSION,
        "ffmpeg_available": available,
        "ffmpeg": ffmpeg,
        "max_upload_mb": MAX_UPLOAD_MB,
        "max_concurrency": MAX_CONCURRENCY,
        "max_batch_files": MAX_BATCH_FILES,
        "max_zip_files": MAX_ZIP_FILES,
        "modes": ["quick", "deep", "paranoid"],
        "devices": ["auto", "iphone", "android", "pixel", "neutral"],
    }


@app.get("/api/status")
async def status():
    return await health()


async def _verify_impl(file: UploadFile) -> dict:
    src, _fmt, _size = await _save_upload(file)
    try:
        async with _semaphore:
            audit = await run_in_threadpool(inspect_file, src)
        audit["filename"] = file.filename or audit.get("filename")
        return audit
    finally:
        src.unlink(missing_ok=True)


@app.post("/api/verify")
async def verify_media(file: UploadFile = File(...)):
    return await _verify_impl(file)


@app.post("/api/inspect")
async def inspect_media(file: UploadFile = File(...)):
    return await _verify_impl(file)


@app.post("/api/clean")
async def clean_media(
    file: UploadFile = File(...),
    mode: str = Form("quick"),
    device: str = Form("auto"),
):
    mode, device = _validate_mode_device(mode, device)
    src, _fmt, _size = await _save_upload(file)
    try:
        result = await _run_clean(src, mode, device)
    except CleanerError as exc:
        raise HTTPException(500, str(exc)) from exc
    finally:
        src.unlink(missing_ok=True)
    result["before_audit"]["filename"] = file.filename or result["before_audit"].get("filename")
    return _public_result(result)


@app.post("/api/clean-batch")
async def clean_batch(
    files: list[UploadFile] = File(...),
    mode: str = Form("quick"),
    device: str = Form("auto"),
):
    mode, device = _validate_mode_device(mode, device)
    if not files:
        raise HTTPException(422, "No files were provided.")
    if len(files) > MAX_BATCH_FILES:
        raise HTTPException(413, f"Batch limit is {MAX_BATCH_FILES} files per request.")

    items: list[dict] = []
    errors: list[dict] = []
    for upload in files:
        try:
            src, _fmt, _size = await _save_upload(upload)
        except HTTPException as exc:
            errors.append({"filename": upload.filename, "detail": exc.detail})
            continue
        try:
            result = await _run_clean(src, mode, device)
            result["before_audit"]["filename"] = upload.filename or result["before_audit"].get("filename")
            item = _public_result(result)
            item["input_filename"] = upload.filename
            items.append(item)
        except CleanerError as exc:
            errors.append({"filename": upload.filename, "detail": str(exc)})
        finally:
            src.unlink(missing_ok=True)

    return {
        "success": bool(items),
        "mode": mode,
        "device": device,
        "count": len(items),
        "items": items,
        "errors": errors,
    }


@app.post("/api/export-zip")
async def export_zip(payload: ExportZipRequest):
    if not payload.filenames:
        raise HTTPException(422, "No filenames were provided.")
    if len(payload.filenames) > 200:
        raise HTTPException(413, "Too many filenames in one archive request.")

    safe: list[str] = []
    for name in payload.filenames[:MAX_ZIP_FILES]:
        base = _safe_basename(name)
        if base and base not in safe and (OUTPUT_DIR / base).is_file():
            safe.append(base)
    if not safe:
        raise HTTPException(400, "None of the requested output files exist.")

    zip_name = f"stealth_media_{uuid4().hex[:12]}.zip"
    zip_path = OUTPUT_DIR / zip_name
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for base in safe:
                archive.write(OUTPUT_DIR / base, arcname=base)
    except Exception as exc:
        zip_path.unlink(missing_ok=True)
        raise HTTPException(500, "Failed to build the ZIP archive.") from exc

    return {
        "success": True,
        "zip_url": f"/outputs/{zip_name}",
        "zip_filename": zip_name,
        "count": len(safe),
    }


def _history_sync() -> list[dict]:
    items: list[dict] = []
    seen: set[str] = set()

    if META_DIR.exists():
        meta_files = sorted(META_DIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        for meta_path in meta_files[:90]:
            try:
                meta = json.loads(meta_path.read_text("utf-8"))
            except (OSError, ValueError):
                continue
            filename = str(meta.get("filename") or meta_path.name[:-5])
            if filename in seen:
                continue
            output_path = OUTPUT_DIR / filename
            if not output_path.is_file():
                continue
            seen.add(filename)
            items.append({
                "filename": filename,
                "url": f"/outputs/{filename}",
                "size": meta.get("size") or human_size(output_path.stat().st_size),
                "size_bytes": output_path.stat().st_size,
                "mode": meta.get("mode"),
                "device": meta.get("device"),
                "verified_clean": meta.get("verified_clean"),
                "risk_level": meta.get("risk_level"),
                "created_at": meta.get("created_at"),
            })
            if len(items) >= 30:
                break

    if not items and OUTPUT_DIR.exists():
        candidates = [
            entry for entry in OUTPUT_DIR.iterdir()
            if entry.is_file() and entry.suffix.lower() not in (".zip", ".json")
        ]
        candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for entry in candidates[:30]:
            items.append({
                "filename": entry.name,
                "url": f"/outputs/{entry.name}",
                "size": human_size(entry.stat().st_size),
                "size_bytes": entry.stat().st_size,
                "mode": None,
                "device": None,
                "verified_clean": None,
                "risk_level": None,
                "created_at": None,
            })
    return items


@app.get("/api/history")
async def history():
    items = await run_in_threadpool(_history_sync)
    return {"count": len(items), "items": items}


# ---------------------------------------------------------------------------
# Static frontend (mounted last so API routes always win)
# ---------------------------------------------------------------------------

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app.mount("/uploads", StaticFiles(directory=str(UPLOAD_DIR)), name="uploads")
app.mount("/outputs", StaticFiles(directory=str(OUTPUT_DIR)), name="outputs")

if STATIC_DIR.exists():
    @app.get("/")
    async def index():
        return FileResponse(STATIC_DIR / "index.html")

    app.mount("/", StaticFiles(directory=str(STATIC_DIR), html=True), name="static")
else:
    @app.get("/")
    async def api_root():
        return JSONResponse({"engine": "PVRGE", "version": VERSION, "docs": "/docs"})


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=int(os.getenv("PORT", "8000")))
