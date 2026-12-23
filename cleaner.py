"""
P V R G E  //  Forensic media cleanser engine
==============================================
Strips container-level provenance (C2PA / JUMBF / XMP / muxer tags), normalizes
camera identity, and optionally perturbs the pixel lattice that statistical
watermarks such as SynthID depend on.

The engine is deliberately conservative about what it claims:
  * container signals are verified byte-for-byte after cleaning;
  * pixel-watermark disruption is probabilistic, never guaranteed.

Python 3.10+, no numpy, no full-file buffering of mdat.
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import shutil
import struct
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterable, Optional

VERSION = "3.0.0"

UPLOAD_DIR = Path(os.getenv("PVRGE_UPLOAD_DIR", "uploads"))
OUTPUT_DIR = Path(os.getenv("PVRGE_OUTPUT_DIR", "outputs"))

CHUNK = 1024 * 1024
SCAN_CHUNK = 4 * 1024 * 1024
SCAN_OVERLAP = 64
MOOV_SCAN_CAP = 64 * 1024 * 1024
BOX_LIST_CAP = 300

C2PA_UUID = bytes.fromhex("d8fec3d61b0e483c9291")
XMP_UUID = bytes.fromhex("be7acfcb97a942e89c71999491e3afac")
EPOCH_1904_OFFSET = 2082844800


class CleanerError(RuntimeError):
    """Raised when a media operation cannot be completed safely."""


# ---------------------------------------------------------------------------
# Signatures
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Signature:
    key: str
    label: str
    needle: bytes
    category: str          # c2pa | ai | xmp | muxer
    strong: bool = True


def _s(key: str, label: str, needle: bytes | str, category: str, strong: bool = True) -> Signature:
    if isinstance(needle, str):
        needle = needle.encode("utf-8")
    return Signature(key, label, needle, category, strong)


SIGNATURES: list[Signature] = [
    # --- C2PA / JUMBF / Content Credentials -------------------------------
    _s("c2pa_manifest", "C2PA manifest marker", b"c2pa.manifest", "c2pa"),
    _s("c2pa_hash", "C2PA data hash", b"c2pa.hash.data", "c2pa"),
    _s("c2pa_urn", "C2PA URN", b"urn:c2pa", "c2pa"),
    _s("c2pa_token", "C2PA provenance token", b"c2pa", "c2pa"),
    _s("jumbf", "JUMBF box", b"jumbf", "c2pa"),
    _s("jumb", "JUMBF short box", b"jumb", "c2pa"),
    _s("manifest_store", "C2PA manifest store", b"manifest_store", "c2pa"),
    _s("content_credentials", "Content Credentials", b"content credentials", "c2pa"),
    _s("trained_algorithmic", "trainedAlgorithmicMedia", b"trainedalgorithmicmedia", "c2pa"),
    _s("composite_trained", "compositeWithTrainedAlgorithmicMedia", b"compositewithtrainedalgorithmicmedia", "c2pa"),
    _s("digital_source_type", "digitalSourceType", b"digitalsourcetype", "c2pa"),
    _s("c2pa_uuid", "C2PA UUID box", C2PA_UUID, "c2pa"),

    # --- XMP --------------------------------------------------------------
    _s("xmp_packet", "XMP packet", b"<x:xmpmeta", "xmp"),
    _s("rdf", "RDF metadata", b"rdf:rdf", "xmp"),
    _s("xmp_creator", "XMP creator tool", b"xmp:creatortool", "xmp"),
    _s("xmlns_xmp", "XMP namespace", b"xmlns:xmp", "xmp"),
    _s("adobe_xmp", "Adobe XMP", b"adobe xmp", "xmp"),
    _s("xmpmeta", "XMP metadata", b"xmpmeta", "xmp"),
    _s("xmp_uuid", "XMP UUID box", XMP_UUID, "xmp"),

    # --- AI generators ----------------------------------------------------
    _s("synthid", "SynthID watermark tag", b"synthid", "ai"),
    _s("deepmind", "DeepMind tag", b"deepmind", "ai"),
    _s("google_flow", "Google Flow tag", b"google flow", "ai"),
    _s("google_veo", "Google Veo tag", b"google veo", "ai"),
    _s("veo3", "Veo 3 tag", b"veo 3", "ai"),
    _s("veo3_dash", "Veo 3 tag", b"veo-3", "ai"),
    _s("veo3_compact", "Veo 3 tag", b"veo3", "ai"),
    _s("veo2", "Veo 2 tag", b"veo 2", "ai"),
    _s("veo2_dash", "Veo 2 tag", b"veo-2", "ai"),
    _s("veo2_compact", "Veo 2 tag", b"veo2", "ai"),
    _s("veo_bare", "Veo tag", b"veo", "ai", strong=False),
    _s("imagen3", "Imagen 3 tag", b"imagen 3", "ai"),
    _s("imagen3_dash", "Imagen 3 tag", b"imagen-3", "ai"),
    _s("imagen3_compact", "Imagen 3 tag", b"imagen3", "ai"),
    _s("imagen4", "Imagen 4 tag", b"imagen 4", "ai"),
    _s("imagen4_dash", "Imagen 4 tag", b"imagen-4", "ai"),
    _s("imagen4_compact", "Imagen 4 tag", b"imagen4", "ai"),
    _s("google_imagen", "Google Imagen tag", b"google imagen", "ai"),
    _s("openai", "OpenAI tag", b"openai", "ai"),
    _s("openai_sora", "OpenAI Sora tag", b"openai sora", "ai"),
    _s("sora2", "Sora 2 tag", b"sora 2", "ai"),
    _s("sora2_dash", "Sora 2 tag", b"sora-2", "ai"),
    _s("sora2_compact", "Sora 2 tag", b"sora2", "ai"),
    _s("sora_bare", "Sora tag", b"sora", "ai", strong=False),
    _s("runway_ml", "Runway ML tag", b"runway ml", "ai"),
    _s("runwayml", "RunwayML tag", b"runwayml", "ai"),
    _s("runway_gen", "Runway Gen tag", b"runway gen", "ai"),
    _s("pika_labs", "Pika Labs tag", b"pika labs", "ai"),
    _s("pika_art", "Pika tag", b"pika.art", "ai"),
    _s("pika_bare", "Pika tag", b"pika", "ai", strong=False),
    _s("luma_ai", "Luma AI tag", b"luma ai", "ai"),
    _s("lumalabs", "Luma Labs tag", b"lumalabs", "ai"),
    _s("dream_machine", "Luma Dream Machine tag", b"dream machine", "ai"),
    _s("kling_ai", "Kling AI tag", b"kling ai", "ai"),
    _s("klingai", "KlingAI tag", b"klingai", "ai"),
    _s("kling_bare", "Kling tag", b"kling", "ai", strong=False),
    _s("midjourney", "Midjourney tag", b"midjourney", "ai"),
    _s("stable_diffusion", "Stable Diffusion tag", b"stable diffusion", "ai"),
    _s("adobe_firefly", "Adobe Firefly tag", b"adobe firefly", "ai"),
    _s("firefly_bare", "Firefly tag", b"firefly", "ai", strong=False),
    _s("ai_generated", "AI generated tag", b"ai_generated", "ai"),
    _s("ai_generated_hyphen", "AI generated tag", b"ai-generated", "ai"),
    _s("aigc", "AIGC tag", b"aigc", "ai", strong=False),
    _s("generated_by_ai", "Generated by AI", b"generated by ai", "ai"),
    _s("made_with_ai", "Made with AI", b"made with ai", "ai"),
    _s("generative_ai", "Generative AI", b"generative ai", "ai"),

    # --- Muxer fingerprints ----------------------------------------------
    _s("lavf", "Lavf muxer tag", b"lavf", "muxer"),
    _s("libavformat", "libavformat muxer", b"libavformat", "muxer"),
    _s("ffmpeg", "FFmpeg muxer", b"ffmpeg", "muxer"),
    _s("lavc", "Lavc encoder tag", b"lavc", "muxer"),
    _s("ffmp_vendor", "FFmpeg vendor tag", b"ffmp", "muxer"),
]

# Longest needles first so "c2pa.manifest" wins over "c2pa" at the same offset.
_UNIQUE_SIGNATURES: list[Signature] = []
_seen_needles: set[bytes] = set()
for _sig in sorted(SIGNATURES, key=lambda s: len(s.needle), reverse=True):
    _key = _sig.needle.lower()
    if _key in _seen_needles:
        continue
    _seen_needles.add(_key)
    _UNIQUE_SIGNATURES.append(_sig)

_SIG_REGEX = re.compile(
    b"|".join(re.escape(s.needle) for s in _UNIQUE_SIGNATURES),
    re.IGNORECASE,
)
_SIG_MAP: dict[bytes, Signature] = {s.needle.lower(): s for s in _UNIQUE_SIGNATURES}

IMAGE_FORMATS = {"png", "jpeg", "webp", "gif"}
VIDEO_FORMATS = {"mp4", "mov", "matroska", "webm", "avi"}
ALLOWED_FORMATS = IMAGE_FORMATS | VIDEO_FORMATS


# ---------------------------------------------------------------------------
# External tools & generic helpers
# ---------------------------------------------------------------------------

def _candidate_bins(name: str) -> Iterable[str]:
    env_key = "FFMPEG_BIN" if name == "ffmpeg" else "FFPROBE_BIN"
    env = os.getenv(env_key)
    if env:
        yield env
    found = shutil.which(name)
    if found:
        yield found
    for base in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin"):
        candidate = os.path.join(base, name)
        if os.path.exists(candidate):
            yield candidate
    if os.name == "nt":
        import glob
        local = os.getenv("LOCALAPPDATA", "")
        if local:
            pattern = os.path.join(local, "Microsoft", "WinGet", "Packages", "Gyan.FFmpeg*", "**", "bin", name + ".exe")
            for candidate in glob.glob(pattern, recursive=True):
                yield candidate


def get_ffmpeg_bin() -> str:
    for candidate in _candidate_bins("ffmpeg"):
        if candidate and (os.path.exists(candidate) or shutil.which(candidate)):
            return candidate
    try:
        import imageio_ffmpeg  # type: ignore
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def get_ffprobe_bin() -> str:
    for candidate in _candidate_bins("ffprobe"):
        if candidate and (os.path.exists(candidate) or shutil.which(candidate)):
            return candidate
    ffmpeg = get_ffmpeg_bin()
    sibling = os.path.join(os.path.dirname(ffmpeg), "ffprobe")
    if os.path.exists(sibling):
        return sibling
    return "ffprobe"


def _run(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        raise CleanerError(f"Executable not found: {cmd[0]}") from exc
    except subprocess.TimeoutExpired as exc:
        raise CleanerError(f"Media operation timed out after {timeout}s") from exc


def _run_ffmpeg(cmd: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    proc = _run(cmd, timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-8:]
        raise CleanerError("ffmpeg failed: " + " | ".join(tail))
    return proc


def human_size(num: int) -> str:
    value = float(max(0, num))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(CHUNK)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _read_region(path: str | Path, offset: int, size: int) -> bytes:
    with open(path, "rb") as handle:
        handle.seek(offset)
        return handle.read(size)


def probe_media(path: str | Path) -> dict[str, Any]:
    cmd = [
        get_ffprobe_bin(), "-v", "error", "-print_format", "json",
        "-show_format", "-show_streams", str(path),
    ]
    try:
        proc = _run(cmd, timeout=45)
        if proc.returncode != 0 or not proc.stdout.strip():
            return {}
        return json.loads(proc.stdout)
    except (CleanerError, ValueError, json.JSONDecodeError):
        return {}


def _flatten_tags(probe: dict[str, Any]) -> dict[str, str]:
    tags: dict[str, str] = {}
    fmt = probe.get("format") or {}
    for key, value in (fmt.get("tags") or {}).items():
        tags[str(key)] = str(value)
    for index, stream in enumerate(probe.get("streams") or []):
        for key, value in (stream.get("tags") or {}).items():
            tags[f"stream{index}:{key}"] = str(value)
    return tags


def sniff_format(path: str | Path) -> str:
    try:
        with open(path, "rb") as handle:
            head = handle.read(64)
    except OSError:
        return "unknown"
    if len(head) < 4:
        return "unknown"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[:4] == b"\x1aE\xdf\xa3":
        return "matroska"
    if head[:4] == b"RIFF" and head[8:12] == b"AVI ":
        return "avi"
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide", b"styp", b"moof", b"sidx"):
        if head[4:8] == b"ftyp":
            brand = head[8:12]
            if brand in (b"qt  ", b"qt\x20\x20"):
                return "mov"
            if brand in (b"heic", b"heix", b"mif1", b"msf1", b"hevc", b"hevx", b"avif", b"avis"):
                return "heic"
        return "mp4"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    return "unknown"


def _even(value: int, minimum: int = 2) -> int:
    value = max(minimum, int(round(value)))
    return value - (value % 2)


def _safe_ext(filename: str | None) -> str:
    ext = Path(filename or "").suffix.lower()
    if ext in {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".png", ".jpg", ".jpeg", ".webp", ".gif"}:
        return ext
    return ".bin"


def _is_video_probe(probe: dict[str, Any]) -> bool:
    for stream in probe.get("streams") or []:
        if stream.get("codec_type") == "video":
            if not (stream.get("disposition") or {}).get("attached_pic"):
                return True
    return False


# ---------------------------------------------------------------------------
# ISO-BMFF box parsing
# ---------------------------------------------------------------------------

@dataclass
class Box:
    type: bytes
    offset: int
    size: int
    header: int = 8
    children: list["Box"] = field(default_factory=list)


CONTAINER_BOXES = {
    b"moov", b"trak", b"mdia", b"minf", b"stbl", b"edts", b"dinf",
    b"mvex", b"moof", b"traf", b"mfra", b"udta", b"meta", b"ilst",
}
NO_RECURSE = {b"stsd", b"dref", b"ipro", b"sinf", b"schi"}
METADATA_TYPES = {b"udta", b"meta", b"uuid", b"jumb", b"jumbf", b"ilst", b"xmp", b"xml"}
SUSPICIOUS_TYPES = {b"uuid", b"jumb", b"jumbf"}


def iter_top_boxes(path: str | Path) -> tuple[list[Box], int]:
    """Parse top-level boxes using seeks; never loads mdat into memory."""
    file_size = os.path.getsize(path)
    boxes: list[Box] = []
    pos = 0
    with open(path, "rb") as handle:
        while pos + 8 <= file_size:
            handle.seek(pos)
            head = handle.read(8)
            if len(head) < 8:
                break
            size = int.from_bytes(head[:4], "big")
            btype = head[4:8]
            header = 8
            if size == 1:
                large = handle.read(8)
                if len(large) < 8:
                    break
                size = int.from_bytes(large, "big")
                header = 16
            elif size == 0:
                size = file_size - pos
            if size < header or pos + size > file_size:
                break
            boxes.append(Box(btype, pos, size, header))
            pos += size
    return boxes, pos


def parse_box_tree(data: bytes, start: int = 0, end: int | None = None, depth: int = 0) -> list[Box]:
    """Parse nested boxes from a bytes buffer (used for moov payloads)."""
    if end is None:
        end = len(data)
    boxes: list[Box] = []
    pos = start
    while pos + 8 <= end:
        size = int.from_bytes(data[pos:pos + 4], "big")
        btype = data[pos + 4:pos + 8]
        header = 8
        if size == 1:
            if pos + 16 > end:
                break
            size = int.from_bytes(data[pos + 8:pos + 16], "big")
            header = 16
        elif size == 0:
            size = end - pos
        if size < header or pos + size > end:
            break
        box = Box(btype, pos, size, header)
        if (
            btype in CONTAINER_BOXES
            and btype not in NO_RECURSE
            and depth < 8
            and size >= header + 8
        ):
            child_start = pos + header + (4 if btype == b"meta" else 0)
            box.children = parse_box_tree(data, child_start, pos + size, depth + 1)
        boxes.append(box)
        pos += size
    return boxes


def _type_name(btype: bytes) -> str:
    return btype.decode("latin-1", "replace")


def _box_summary(box: Box, base: int = 0, prefix: str = "") -> dict[str, Any]:
    name = _type_name(box.type)
    path = f"{prefix}/{name}" if prefix else name
    return {
        "type": name,
        "offset": base + box.offset,
        "size": box.size,
        "header": box.header,
        "path": path,
    }


def _collect_box_summaries(
    tree: list[Box],
    base: int,
    prefix: str,
    out: list[dict[str, Any]],
    limit: int,
) -> None:
    for box in tree:
        if len(out) >= limit:
            return
        summary = _box_summary(box, base, prefix)
        out.append(summary)
        if box.children:
            _collect_box_summaries(box.children, base, summary["path"], out, limit)


def _uuid_kind_at(path: str | Path, offset: int, header: int) -> str:
    try:
        data = _read_region(path, offset + header, 16)
    except OSError:
        return "unknown"
    if data.startswith(C2PA_UUID):
        return "c2pa"
    if data.startswith(XMP_UUID):
        return "xmp"
    return "unknown"


# ---------------------------------------------------------------------------
# Byte scanning
# ---------------------------------------------------------------------------

def scan_buffer(data: bytes, base_offset: int = 0, include_weak: bool = True) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for match in _SIG_REGEX.finditer(data):
        sig = _SIG_MAP.get(match.group(0).lower())
        if sig is None:
            continue
        if not include_weak and not sig.strong:
            continue
        hits.append({
            "key": sig.key,
            "label": sig.label,
            "category": sig.category,
            "offset": base_offset + match.start(),
            "source": "binary",
        })
    return hits


def scan_region(path: str | Path, offset: int, size: int, include_weak: bool = True) -> list[dict[str, Any]]:
    """Stream a file region with overlap; mdat is never scanned by the caller."""
    hits: list[dict[str, Any]] = []
    if size <= 0:
        return hits
    seen: set[tuple[int, str]] = set()
    tail = b""
    pos = 0
    with open(path, "rb") as handle:
        while pos < size:
            handle.seek(offset + pos)
            chunk = handle.read(min(SCAN_CHUNK, size - pos))
            if not chunk:
                break
            data = tail + chunk
            base = offset + pos - len(tail)
            for hit in scan_buffer(data, base, include_weak):
                marker = (hit["offset"], hit["key"])
                if marker in seen:
                    continue
                seen.add(marker)
                hits.append(hit)
            tail = data[-SCAN_OVERLAP:]
            pos += len(chunk)
    return hits


def merge_hits(hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for hit in hits:
        key = hit["key"]
        if key in merged:
            merged[key]["count"] += 1
            if merged[key]["offset"] < 0 and hit["offset"] >= 0:
                merged[key]["offset"] = hit["offset"]
        else:
            merged[key] = {**hit, "count": 1}
    order = {"c2pa": 0, "ai": 1, "xmp": 2, "muxer": 3}
    return sorted(merged.values(), key=lambda item: (order.get(item["category"], 9), item["key"]))


def tag_hits(tags: dict[str, str]) -> list[dict[str, Any]]:
    hits: list[dict[str, Any]] = []
    for key, value in tags.items():
        for hit in scan_buffer(f"{key}={value}".encode("utf-8", "ignore")):
            hit["source"] = "tag"
            hit["offset"] = -1
            hits.append(hit)
    return hits


def _risk_and_contamination(
    signatures: list[dict[str, Any]],
    suspicious: list[dict[str, Any]],
    metadata: list[dict[str, Any]],
    provenance_box: bool = False,
) -> tuple[str, bool]:
    categories = {hit["category"] for hit in signatures}
    contaminated = bool(categories & {"c2pa", "ai", "xmp", "muxer"}) or provenance_box
    if "c2pa" in categories or provenance_box:
        risk = "Flagged (C2PA provenance)"
    elif "ai" in categories:
        risk = "Flagged (AI signatures)"
    elif "xmp" in categories:
        risk = "Suspicious (XMP metadata)"
    elif "muxer" in categories:
        risk = "Trace (muxer fingerprint)"
    elif suspicious or metadata:
        risk = "Suspicious (metadata boxes)"
    else:
        risk = "Clean"
    return risk, contaminated


# ---------------------------------------------------------------------------
# MP4 / MOV inspection
# ---------------------------------------------------------------------------

def inspect_mp4(path: str | Path, fmt: str) -> dict[str, Any]:
    path = str(path)
    file_size = os.path.getsize(path)
    top, parsed_until = iter_top_boxes(path)
    probe = probe_media(path)
    tags = _flatten_tags(probe)
    signatures: list[dict[str, Any]] = []
    regions: list[str] = []
    scanned = 0
    boxes: list[dict[str, Any]] = []
    metadata: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []

    if not top:
        return _audit_payload(
            path=path, fmt=fmt, file_size=file_size, probe=probe, tags=tags,
            signatures=[], boxes=[], metadata=[], suspicious=[],
            regions=[], scanned=0, scope="no parseable boxes",
            trailing=file_size, extra_note="No ISO-BMFF boxes found",
        )

    for box in top:
        summary = _box_summary(box)
        boxes.append(summary)
        btype = box.type.lower()
        if btype in METADATA_TYPES:
            metadata.append(summary)
        if btype in SUSPICIOUS_TYPES:
            suspicious.append(summary)

        if btype == b"mdat":
            continue

        if btype == b"moov":
            if box.size <= MOOV_SCAN_CAP:
                data = _read_region(path, box.offset, box.size)
                signatures.extend(scan_buffer(data, box.offset))
                scanned += len(data)
                regions.append("moov")
                tree = parse_box_tree(data)
                if tree:
                    nested: list[dict[str, Any]] = []
                    _collect_box_summaries(
                        tree[0].children, base=box.offset, prefix="moov",
                        out=nested, limit=max(0, BOX_LIST_CAP - len(boxes)),
                    )
                    for item in nested:
                        boxes.append(item)
                        itype = item["type"].lower()
                        if itype in {t.decode() for t in METADATA_TYPES}:
                            metadata.append(item)
                        if itype in {t.decode() for t in SUSPICIOUS_TYPES}:
                            suspicious.append(item)
            else:
                signatures.extend(scan_region(path, box.offset, box.size))
                scanned += box.size
                regions.append("moov (streamed)")
        else:
            signatures.extend(scan_region(path, box.offset, box.size))
            scanned += box.size
            regions.append(_type_name(box.type))

    signatures.extend(tag_hits(tags))
    merged = merge_hits(signatures)

    for item in suspicious:
        if item["type"].lower() == "uuid":
            item["uuid_kind"] = _uuid_kind_at(path, item["offset"], item.get("header", 8))

    provenance_box = any(
        item["type"].lower() in ("jumb", "jumbf")
        or (item["type"].lower() == "uuid" and item.get("uuid_kind") == "c2pa")
        for item in suspicious
    )
    risk, contaminated = _risk_and_contamination(merged, suspicious, metadata, provenance_box)

    return _audit_payload(
        path=path, fmt=fmt, file_size=file_size, probe=probe, tags=tags,
        signatures=merged, boxes=boxes, metadata=metadata, suspicious=suspicious,
        regions=regions, scanned=scanned,
        scope="metadata-complete (mdat skipped)", trailing=max(0, file_size - parsed_until),
        provenance_box=provenance_box, risk=risk, contaminated=contaminated,
    )


def _audit_payload(
    *,
    path: str,
    fmt: str,
    file_size: int,
    probe: dict[str, Any],
    tags: dict[str, str],
    signatures: list[dict[str, Any]],
    boxes: list[dict[str, Any]],
    metadata: list[dict[str, Any]],
    suspicious: list[dict[str, Any]],
    regions: list[str],
    scanned: int,
    scope: str,
    trailing: int,
    provenance_box: bool = False,
    risk: str | None = None,
    contaminated: bool | None = None,
    extra_note: str = "",
) -> dict[str, Any]:
    if risk is None or contaminated is None:
        risk, contaminated = _risk_and_contamination(signatures, suspicious, metadata, provenance_box)
    categories = {hit["category"] for hit in signatures}
    c2pa_detected = "c2pa" in categories or provenance_box
    jumbf_detected = (
        any(hit["key"] in ("jumb", "jumbf") for hit in signatures)
        or any(item["type"].lower() in ("jumb", "jumbf") for item in suspicious)
    )
    is_video = _is_video_probe(probe) if probe else fmt in VIDEO_FORMATS
    media: dict[str, Any] = {}
    for stream in probe.get("streams") or []:
        if stream.get("codec_type") == "video" and not (stream.get("disposition") or {}).get("attached_pic"):
            media = {
                "width": stream.get("width"),
                "height": stream.get("height"),
                "fps": stream.get("r_frame_rate"),
                "codec": stream.get("codec_name"),
                "color_transfer": stream.get("color_transfer"),
            }
            break
    payload: dict[str, Any] = {
        "filename": Path(path).name,
        "format": fmt,
        "size_bytes": file_size,
        "size_formatted": human_size(file_size),
        "is_video": bool(is_video),
        "contaminated": bool(contaminated),
        "risk_level": risk,
        "c2pa_detected": bool(c2pa_detected),
        "jumbf_detected": bool(jumbf_detected),
        "xmp_detected": "xmp" in categories,
        "ai_signatures_detected": "ai" in categories,
        "muxer_traces_detected": "muxer" in categories,
        "signatures": signatures,
        "boxes": boxes[:BOX_LIST_CAP],
        "boxes_truncated": len(boxes) > BOX_LIST_CAP,
        "suspicious_boxes": suspicious,
        "metadata_boxes": metadata,
        "raw_tags": tags,
        "media": media,
        "duration": (probe.get("format") or {}).get("duration"),
        "scan": {
            "regions": sorted(set(regions)),
            "bytes": scanned,
            "scope": scope,
            "trailing_bytes": trailing,
        },
        "sha256": sha256_file(path),
    }
    if extra_note:
        payload["note"] = extra_note
    return payload


# ---------------------------------------------------------------------------
# Image inspection
# ---------------------------------------------------------------------------

def _png_chunks(path: str | Path) -> list[tuple[str, int, int, bytes]]:
    out: list[tuple[str, int, int, bytes]] = []
    file_size = os.path.getsize(path)
    with open(path, "rb") as handle:
        if handle.read(8) != b"\x89PNG\r\n\x1a\n":
            return out
        pos = 8
        while pos + 12 <= file_size:
            handle.seek(pos)
            head = handle.read(8)
            if len(head) < 8:
                break
            length = int.from_bytes(head[:4], "big")
            ctype = head[4:8].decode("latin-1", "replace")
            total = 12 + length
            if length < 0 or pos + total > file_size:
                break
            data = b""
            if ctype not in ("IDAT", "fdAT"):
                data = handle.read(min(length, 8 * 1024 * 1024))
                if length > len(data):
                    handle.seek(length - len(data), 1)
            out.append((ctype, pos, total, data))
            pos += total
            if ctype == "IEND":
                break
    return out


def _jpeg_segments(path: str | Path) -> list[tuple[str, int, int, bytes]]:
    out: list[tuple[str, int, int, bytes]] = []
    file_size = os.path.getsize(path)
    with open(path, "rb") as handle:
        if handle.read(2) != b"\xff\xd8":
            return out
        pos = 2
        while pos + 2 <= file_size:
            handle.seek(pos)
            if handle.read(1) != b"\xff":
                pos += 1
                continue
            marker = handle.read(1)
            if not marker:
                break
            code = marker[0]
            if code == 0xFF:
                pos += 1
                continue
            if code in (0xD8, 0xD9, 0x01) or 0xD0 <= code <= 0xD7:
                pos += 2
                continue
            length_bytes = handle.read(2)
            if len(length_bytes) < 2:
                break
            length = int.from_bytes(length_bytes, "big")
            if length < 2 or pos + 2 + length > file_size:
                break
            data = handle.read(length - 2)
            if 0xE0 <= code <= 0xEF:
                name = f"APP{code - 0xE0}"
            elif code == 0xFE:
                name = "COM"
            else:
                name = f"0xFF{code:02X}"
            out.append((name, pos, 2 + length, data))
            pos += 2 + length
            if code == 0xDA:  # start of entropy-coded scan
                break
    return out


def _webp_chunks(path: str | Path) -> list[tuple[str, int, int, bytes]]:
    out: list[tuple[str, int, int, bytes]] = []
    file_size = os.path.getsize(path)
    with open(path, "rb") as handle:
        head = handle.read(12)
        if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WEBP":
            return out
        pos = 12
        while pos + 8 <= file_size:
            handle.seek(pos)
            chunk_head = handle.read(8)
            if len(chunk_head) < 8:
                break
            fourcc = chunk_head[:4].decode("latin-1", "replace")
            size = int.from_bytes(chunk_head[4:8], "little")
            total = 8 + size + (size & 1)
            if size < 0 or pos + total > file_size:
                break
            data = b""
            if fourcc in ("EXIF", "XMP ", "ICCP"):
                data = handle.read(min(size, 8 * 1024 * 1024))
            out.append((fourcc, pos, total, data))
            pos += total
    return out


def _gif_chunks(path: str | Path) -> list[tuple[str, int, int, bytes]]:
    size = os.path.getsize(path)
    data = _read_region(path, 0, min(size, 16 * 1024 * 1024))
    return [("GIFDATA", 0, len(data), data)]


def _image_metadata_names(fmt: str) -> set[str]:
    if fmt == "png":
        return {"tEXt", "iTXt", "zTXt", "eXIf", "iCCP", "tIME", "caBX"}
    if fmt == "jpeg":
        return {f"APP{index}" for index in range(1, 16)} | {"COM"}
    if fmt == "webp":
        return {"EXIF", "XMP ", "ICCP"}
    if fmt == "gif":
        return {"COMMENT", "APPLICATION"}
    return set()


def inspect_image(path: str | Path, fmt: str) -> dict[str, Any]:
    path = str(path)
    file_size = os.path.getsize(path)
    if fmt == "png":
        chunks = _png_chunks(path)
    elif fmt == "jpeg":
        chunks = _jpeg_segments(path)
    elif fmt == "webp":
        chunks = _webp_chunks(path)
    else:
        chunks = _gif_chunks(path)

    metadata_names = _image_metadata_names(fmt)
    signatures: list[dict[str, Any]] = []
    boxes: list[dict[str, Any]] = []
    metadata: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []
    scanned = 0
    provenance_box = False

    for name, offset, size, data in chunks:
        summary = {"type": name, "offset": offset, "size": size, "header": 0, "path": name}
        boxes.append(summary)
        if name in metadata_names:
            metadata.append(summary)
        if name == "caBX":
            provenance_box = True
            suspicious.append(summary)
        if data:
            include_weak = name != "GIFDATA"
            hits = scan_buffer(data, offset, include_weak=include_weak)
            if hits:
                signatures.extend(hits)
                if summary not in suspicious:
                    suspicious.append(summary)
            scanned += len(data)

    merged = merge_hits(signatures)
    risk, contaminated = _risk_and_contamination(merged, suspicious, metadata, provenance_box)
    return _audit_payload(
        path=path, fmt=fmt, file_size=file_size, probe={}, tags={},
        signatures=merged, boxes=boxes, metadata=metadata, suspicious=suspicious,
        regions=[name for name, _, _, _ in chunks], scanned=scanned,
        scope="metadata chunks only (pixel data skipped)", trailing=0,
        provenance_box=provenance_box, risk=risk, contaminated=contaminated,
    )


# ---------------------------------------------------------------------------
# Generic / partial inspection (Matroska, AVI, unknown)
# ---------------------------------------------------------------------------

def inspect_generic(path: str | Path, fmt: str, scope: str) -> dict[str, Any]:
    path = str(path)
    file_size = os.path.getsize(path)
    head_size = min(file_size, 4 * 1024 * 1024)
    head = _read_region(path, 0, head_size)
    tail = b""
    tail_base = 0
    if file_size > head_size:
        tail_size = min(file_size - head_size, 2 * 1024 * 1024)
        tail_base = file_size - tail_size
        tail = _read_region(path, tail_base, tail_size)

    hits = scan_buffer(head, 0, include_weak=False)
    if tail:
        hits.extend(scan_buffer(tail, tail_base, include_weak=False))
    probe = probe_media(path)
    tags = _flatten_tags(probe)
    hits.extend(tag_hits(tags))
    merged = merge_hits(hits)
    risk, contaminated = _risk_and_contamination(merged, [], [])
    note = "" if fmt in ("matroska", "avi") else f"Unrecognized container: {fmt}"
    return _audit_payload(
        path=path, fmt=fmt, file_size=file_size, probe=probe, tags=tags,
        signatures=merged, boxes=[], metadata=[], suspicious=[],
        regions=["head", "tail"] if tail else ["head"],
        scanned=len(head) + len(tail), scope=scope, trailing=0,
        risk=risk, contaminated=contaminated, extra_note=note,
    )


def inspect_file(path: str | Path) -> dict[str, Any]:
    """Full forensic audit. Returns a JSON-safe dict."""
    path = str(path)
    if not os.path.isfile(path):
        raise CleanerError(f"File not found: {path}")
    fmt = sniff_format(path)
    if fmt in ("mp4", "mov", "heic"):
        return inspect_mp4(path, fmt)
    if fmt in IMAGE_FORMATS:
        return inspect_image(path, fmt)
    if fmt in ("matroska", "avi"):
        return inspect_generic(path, fmt, "partial (first 4MB + last 2MB)")
    return inspect_generic(path, fmt, "partial (first 4MB + last 2MB)")


# ---------------------------------------------------------------------------
# MP4 / MOV sanitizer
# ---------------------------------------------------------------------------

DROP_MOOV = {b"udta", b"uuid", b"jumb", b"jumbf", b"free", b"skip", b"ilst", b"xmp", b"xml"}


def _free_box(size: int) -> bytes:
    if size < 8:
        return b""
    if size <= 0xFFFFFFFF:
        return struct.pack(">I", size) + b"free" + b"\x00" * (size - 8)
    return struct.pack(">I", 1) + b"free" + struct.pack(">Q", size) + b"\x00" * (size - 16)


def _write_free(handle, size: int) -> None:
    if size < 8:
        return
    if size <= 0xFFFFFFFF:
        handle.write(struct.pack(">I", size) + b"free")
        remaining = size - 8
    else:
        handle.write(struct.pack(">I", 1) + b"free" + struct.pack(">Q", size))
        remaining = size - 16
    zero = b"\x00" * min(remaining, CHUNK)
    while remaining > 0:
        take = min(remaining, len(zero))
        handle.write(zero[:take])
        remaining -= take


def _box_bytes(btype: bytes, payload: bytes) -> bytes:
    total = 8 + len(payload)
    if total <= 0xFFFFFFFF:
        return struct.pack(">I", total) + btype + payload
    total = 16 + len(payload)
    return struct.pack(">I", 1) + btype + struct.pack(">Q", total) + payload


def _payload(path: str | Path, box: Box) -> bytes:
    return _read_region(path, box.offset + box.header, box.size - box.header)


def _copy_region(src, dst, offset: int, size: int) -> None:
    src.seek(offset)
    remaining = size
    while remaining > 0:
        chunk = src.read(min(CHUNK, remaining))
        if not chunk:
            break
        dst.write(chunk)
        remaining -= len(chunk)


def _patch_hdlr(payload: bytes, device: str, stats: dict[str, Any]) -> bytes:
    out = payload
    if device != "iphone" and len(out) > 24:
        head, name = out[:24], out[24:]
        replaced = False
        for old, new in (
            (b"\x0cVideoHandler", b"\x0bVideoHandle\x00"),
            (b"\x0cSoundHandler", b"\x0bSoundHandle\x00"),
            (b"\x0bDataHandler", b"\x0aDataHandle\x00"),
            (b"VideoHandler\x00", b"VideoHandle\x00\x00"),
            (b"SoundHandler\x00", b"SoundHandle\x00\x00"),
            (b"DataHandler\x00", b"DataHandle\x00\x00"),
            (b"VideoHandler", b"VideoHandle\x00"),
            (b"SoundHandler", b"SoundHandle\x00"),
            (b"DataHandler", b"DataHandle\x00"),
        ):
            if old in name:
                name = name.replace(old, new)
                replaced = True
        if replaced:
            stats["patched_handlers"] += 1
        out = head + name
    if b"Lavf" in out:
        out = out.replace(b"Lavf", b"    ")
        stats["patched_handlers"] += 1
    return out


def _patch_times(payload: bytes, capture_ts: float, stats: dict[str, Any]) -> bytes:
    if len(payload) < 12:
        return payload
    version = payload[0]
    mp4_ts = int(capture_ts) + EPOCH_1904_OFFSET
    if version == 1:
        if len(payload) < 20:
            return payload
        out = payload[:4] + struct.pack(">QQ", mp4_ts, mp4_ts) + payload[20:]
    else:
        value = min(max(mp4_ts, 0), 0xFFFFFFFF)
        out = payload[:4] + struct.pack(">II", value, value) + payload[12:]
    stats["patched_timestamps"] += 1
    return out


def _patch_stsd(payload: bytes, device: str, stats: dict[str, Any]) -> bytes:
    target = {
        "iphone": b"appl",
        "android": b"GOOG",
        "pixel": b"GOOG",
    }.get(device, b"\x00\x00\x00\x00")
    out = payload
    for old in (b"FFMP", b"GOOG", b"appl"):
        if old != target and old in out:
            out = out.replace(old, target)
            stats["patched_vendor"] += 1
    for old in (b"Lavc", b"Lavf"):
        if old in out:
            out = out.replace(old, b"    ")
            stats["patched_vendor"] += 1
    return out


def _sanitize_moov_payload(
    data: bytes,
    device: str,
    capture_ts: float,
    stats: dict[str, Any],
    depth: int = 0,
) -> bytes:
    if not data:
        return data
    boxes = parse_box_tree(data)
    if not boxes:
        return data  # never destroy a container we cannot parse
    out = bytearray()
    for box in boxes:
        btype = box.type.lower()
        payload = data[box.offset + box.header:box.offset + box.size]

        if btype == b"meta":
            if b"iprp" in payload or b"ipco" in payload or b"idat" in payload:
                out += _box_bytes(box.type, payload)
            else:
                stats["dropped_boxes"].append("meta")
            continue
        if btype in DROP_MOOV:
            stats["dropped_boxes"].append(_type_name(box.type))
            continue

        if btype in CONTAINER_BOXES and btype not in NO_RECURSE and depth < 8:
            new_payload = _sanitize_moov_payload(payload, device, capture_ts, stats, depth + 1)
        elif btype == b"stsd":
            new_payload = _patch_stsd(payload, device, stats)
        elif btype == b"hdlr":
            new_payload = _patch_hdlr(payload, device, stats)
        elif btype in (b"mvhd", b"tkhd", b"mdhd"):
            new_payload = _patch_times(payload, capture_ts, stats)
        else:
            new_payload = payload
        out += _box_bytes(box.type, new_payload)
    return bytes(out)


def _pad_payload(payload: bytes, target: int, stats: dict[str, Any]) -> bytes:
    if len(payload) == target:
        return payload
    if len(payload) > target:
        raise CleanerError("moov payload grew during sanitization")
    pad = target - len(payload)
    if pad >= 8:
        stats["padded_bytes"] += pad
        return payload + _free_box(pad)
    return payload


def _shift_stco(payload: bytes, delta: int, width: int) -> bytes:
    if len(payload) < 8:
        return payload
    count = int.from_bytes(payload[4:8], "big")
    needed = 8 + count * width
    if needed > len(payload):
        return payload
    entries: list[bytes] = []
    for index in range(count):
        start = 8 + index * width
        value = int.from_bytes(payload[start:start + width], "big") + delta
        if value < 0:
            raise CleanerError("Negative chunk offset after moov resize")
        entries.append(value.to_bytes(width, "big"))
    return payload[:8] + b"".join(entries) + payload[needed:]


def _shift_chunk_offsets(data: bytes, delta: int) -> bytes:
    boxes = parse_box_tree(data)
    if not boxes:
        return data
    out = bytearray()
    for box in boxes:
        btype = box.type.lower()
        payload = data[box.offset + box.header:box.offset + box.size]
        if btype == b"stco":
            payload = _shift_stco(payload, delta, 4)
        elif btype == b"co64":
            payload = _shift_stco(payload, delta, 8)
        elif btype == b"meta" and len(payload) >= 4:
            payload = payload[:4] + _shift_chunk_offsets(payload[4:], delta)
        elif btype in CONTAINER_BOXES and btype not in NO_RECURSE:
            payload = _shift_chunk_offsets(payload, delta)
        out += _box_bytes(box.type, payload)
    return bytes(out)


def sanitize_mp4_file(path: str | Path, device: str, capture_ts: float) -> dict[str, Any]:
    """Physically remove provenance boxes while keeping chunk offsets valid."""
    path = str(path)
    top, parsed_until = iter_top_boxes(path)
    if not top:
        raise CleanerError("No ISO-BMFF boxes to sanitize")
    moov = next((box for box in top if box.type == b"moov"), None)
    if moov is None:
        raise CleanerError("No moov box to sanitize")
    first_mdat = next((box.offset for box in top if box.type == b"mdat"), None)
    file_size = os.path.getsize(path)
    stats: dict[str, Any] = {
        "dropped_boxes": [],
        "patched_handlers": 0,
        "patched_timestamps": 0,
        "patched_vendor": 0,
        "padded_bytes": 0,
        "offset_shift": 0,
        "trailing_bytes_removed": 0,
    }

    moov_payload = _payload(path, moov)
    new_payload = _sanitize_moov_payload(moov_payload, device, capture_ts, stats)
    if moov_payload and not new_payload:
        new_payload = moov_payload
    new_payload = _pad_payload(new_payload, len(moov_payload), stats)
    moov_bytes = _box_bytes(b"moov", new_payload)
    delta = len(moov_bytes) - moov.size
    if delta != 0 and first_mdat is not None and moov.offset < first_mdat:
        new_payload = _shift_chunk_offsets(new_payload, delta)
        moov_bytes = _box_bytes(b"moov", new_payload)
        stats["offset_shift"] = delta

    tmp_path = path + ".pvrge"
    try:
        with open(path, "rb") as src, open(tmp_path, "wb") as dst:
            for box in top:
                if box is moov:
                    dst.write(moov_bytes)
                    continue
                btype = box.type.lower()
                drop = False
                if btype in (b"uuid", b"jumb", b"jumbf", b"udta"):
                    drop = True
                elif btype == b"meta":
                    payload = _read_region(path, box.offset + box.header, min(box.size - box.header, 4 * 1024 * 1024))
                    if not (b"iprp" in payload or b"ipco" in payload or b"idat" in payload):
                        drop = True
                elif btype in (b"free", b"skip"):
                    if scan_region(path, box.offset, box.size):
                        drop = True
                if drop:
                    stats["dropped_boxes"].append(_type_name(box.type))
                    _write_free(dst, box.size)
                else:
                    _copy_region(src, dst, box.offset, box.size)
            if parsed_until < file_size:
                stats["trailing_bytes_removed"] = file_size - parsed_until
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)
        raise
    return stats


# ---------------------------------------------------------------------------
# Video pipelines
# ---------------------------------------------------------------------------

def _remux_command(src: str, dst: str, fmt: str, audio_codec: str) -> list[str]:
    cmd = [
        get_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", src,
        "-map", "0:v:0?", "-map", "0:a:0?",
        "-map_metadata", "-1", "-map_chapters", "-1",
        "-c:v", "copy", "-c:a", audio_codec,
    ]
    if audio_codec == "aac":
        cmd.extend(["-b:a", "192k", "-ar", "48000", "-ac", "2"])
    cmd.extend([
        "-fflags", "+bitexact", "-flags:v", "+bitexact", "-flags:a", "+bitexact",
        "-avoid_negative_ts", "make_zero",
        "-movflags", "+faststart",
        "-max_muxing_queue_size", "1024",
        "-f", fmt, dst,
    ])
    return cmd


def remux_lossless(src: str | Path, dst: str | Path, device: str) -> dict[str, Any]:
    """Bitexact stream copy; falls back to audio transcode, then full re-encode."""
    src, dst = str(src), str(dst)
    fmt = "mov" if device == "iphone" or dst.lower().endswith(".mov") else "mp4"
    try:
        _run_ffmpeg(_remux_command(src, dst, fmt, "copy"), timeout=180)
        return {"fallback_reencoded": False, "audio_reencoded": False}
    except CleanerError:
        pass
    try:
        _run_ffmpeg(_remux_command(src, dst, fmt, "aac"), timeout=240)
        return {"fallback_reencoded": False, "audio_reencoded": True}
    except CleanerError:
        pass

    cmd = [
        get_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", src,
        "-map", "0:v:0?", "-map", "0:a:0?",
        "-map_metadata", "-1", "-map_chapters", "-1",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-threads", "2",
        "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
        "-fflags", "+bitexact", "-flags:v", "+bitexact",
        "-movflags", "+faststart",
        "-max_muxing_queue_size", "1024",
        "-f", fmt, dst,
    ]
    _run_ffmpeg(cmd, timeout=420)
    return {"fallback_reencoded": True, "audio_reencoded": True}


def reencode_laundered(src: str | Path, dst: str | Path, mode: str, device: str) -> dict[str, Any]:
    """Re-encode with geometry, noise, contrast, and timing perturbation."""
    src, dst = str(src), str(dst)
    probe = probe_media(src)
    video = next(
        (stream for stream in probe.get("streams") or []
         if stream.get("codec_type") == "video" and not (stream.get("disposition") or {}).get("attached_pic")),
        {},
    )
    has_audio = any(stream.get("codec_type") == "audio" for stream in probe.get("streams") or [])
    width = int(video.get("width") or 1280)
    height = int(video.get("height") or 720)
    color_transfer = str(video.get("color_transfer") or "")
    is_hdr = color_transfer in ("smpte2084", "arib-std-b67")

    cap = min(1.0, 1920.0 / max(width, height, 1))
    target_w = _even(width * cap)
    target_h = _even(height * cap)
    scaled_w = _even(target_w * 1.04)
    scaled_h = _even(target_h * 1.04)

    if mode == "paranoid":
        noise, contrast, brightness, saturation, blur, crf = 11, 1.025, 0.006, 1.03, 0.32, 18
    else:
        noise, contrast, brightness, saturation, blur, crf = 6, 1.015, 0.004, 1.02, 0.2, 20

    filters = [
        f"scale={scaled_w}:{scaled_h}:flags=bicubic",
        "rotate=0.0015",
        f"crop={target_w}:{target_h}",
        "setsar=1",
        "fps=30",
    ]
    if mode == "paranoid":
        filters.append("setpts=0.985*PTS")
    filters.extend([
        f"noise=alls={noise}:allf=t+u",
        f"eq=contrast={contrast}:brightness={brightness}:saturation={saturation}:gamma=1.002",
        f"gblur=sigma={blur}",
        "unsharp=5:5:0.4:5:5:0.0",
        "format=yuv420p",
    ])
    vf = ",".join(filters)

    fmt = "mov" if device == "iphone" or dst.lower().endswith(".mov") else "mp4"
    cmd = [
        get_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", src,
        "-map", "0:v:0?", "-map", "0:a:0?",
        "-map_metadata", "-1", "-map_chapters", "-1",
        "-vf", vf,
        "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-tune", "film", "-pix_fmt", "yuv420p", "-threads", "2",
        "-fflags", "+bitexact", "-flags:v", "+bitexact",
        "-movflags", "+faststart",
        "-max_muxing_queue_size", "1024",
    ]
    if has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2"])
        if mode == "paranoid":
            cmd.extend(["-af", "atempo=1.0152", "-shortest", "-fps_mode", "vfr"])
    else:
        cmd.append("-an")
        if mode == "paranoid":
            cmd.extend(["-fps_mode", "vfr"])
    cmd.extend(["-f", fmt, dst])
    _run_ffmpeg(cmd, timeout=420)
    return {"fallback_reencoded": False, "audio_reencoded": has_audio, "hdr": is_hdr}


# ---------------------------------------------------------------------------
# Image pipeline
# ---------------------------------------------------------------------------

def _pil():
    try:
        from PIL import Image, ImageChops, ImageEnhance, ImageFilter, ImageOps
        return Image, ImageChops, ImageEnhance, ImageFilter, ImageOps
    except ImportError as exc:
        raise CleanerError("Pillow is required for image cleaning") from exc


def image_probe(path: str | Path) -> dict[str, Any]:
    try:
        Image, _, _, _, _ = _pil()
        with Image.open(path) as image:
            return {
                "animated": bool(getattr(image, "is_animated", False) and getattr(image, "n_frames", 1) > 1),
                "format": (image.format or "").lower(),
            }
    except Exception:
        return {"animated": False, "format": ""}


def _launder_frame(image, mode: str):
    Image, ImageChops, ImageEnhance, ImageFilter, _ = _pil()
    image = image.convert("RGB")
    width, height = image.size
    if mode == "quick":
        return image

    factor = 1.02 if mode == "deep" else 1.03
    up = image.resize((max(2, round(width * factor)), max(2, round(height * factor))), Image.LANCZOS)
    image = up.resize((width, height), Image.LANCZOS)

    if mode == "paranoid":
        image = image.rotate(0.15, resample=Image.BICUBIC, expand=False)
        crop_w = max(2, int(width * 0.995))
        crop_h = max(2, int(height * 0.995))
        left = (width - crop_w) // 2
        top = (height - crop_h) // 2
        image = image.crop((left, top, left + crop_w, top + crop_h)).resize((width, height), Image.LANCZOS)

    sigma = 8 if mode == "deep" else 14
    noise = Image.effect_noise(image.size, sigma)
    channels = image.split()
    if len(channels) == 3:
        channels = tuple(ImageChops.add(channel, noise, scale=1.0, offset=-128) for channel in channels)
        image = Image.merge("RGB", channels)
    image = ImageEnhance.Contrast(image).enhance(1.01)
    image = ImageEnhance.Color(image).enhance(1.01)
    image = image.filter(ImageFilter.GaussianBlur(0.25 if mode == "deep" else 0.4))
    image = image.filter(ImageFilter.UnsharpMask(radius=1.2, percent=60, threshold=2))
    return image


def _flatten_alpha(image):
    Image, _, _, _, _ = _pil()
    if image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info):
        rgba = image.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba.convert("RGB"), mask=rgba.getchannel("A"))
        return background
    return image.convert("RGB")


def clean_image_file(src: str | Path, dst: str | Path, mode: str) -> dict[str, Any]:
    """Re-encode an image, dropping every metadata channel and optionally laundering pixels."""
    Image, _, _, _, ImageOps = _pil()
    Image.MAX_IMAGE_PIXELS = 80_000_000
    src, dst = str(src), str(dst)
    ext = Path(dst).suffix.lower()
    fmt = (
        "JPEG" if ext in (".jpg", ".jpeg") else
        "PNG" if ext == ".png" else
        "WEBP" if ext == ".webp" else
        "GIF" if ext == ".gif" else
        "PNG"
    )
    try:
        with Image.open(src) as image:
            animated = bool(getattr(image, "is_animated", False) and getattr(image, "n_frames", 1) > 1)
            if not animated:
                image = ImageOps.exif_transpose(image)

            if animated:
                frames = []
                durations = []
                loop = image.info.get("loop", 0)
                total = min(int(getattr(image, "n_frames", 1)), 300)
                for index in range(total):
                    image.seek(index)
                    frame = image.convert("RGBA")
                    alpha = frame.getchannel("A")
                    rgb = _launder_frame(frame.convert("RGB"), mode)
                    rgb.putalpha(alpha)
                    frames.append(rgb)
                    durations.append(image.info.get("duration", 100))
                if fmt == "GIF":
                    palette = [frame.convert("P", palette=Image.ADAPTIVE, colors=255) for frame in frames]
                    palette[0].save(
                        dst, save_all=True, append_images=palette[1:],
                        duration=durations, loop=loop, optimize=True,
                    )
                elif fmt == "WEBP":
                    frames[0].save(
                        dst, save_all=True, append_images=frames[1:],
                        duration=durations, loop=loop, quality=95, method=4,
                    )
                else:
                    frames[0].save(
                        dst, save_all=True, append_images=frames[1:],
                        duration=durations, loop=loop, optimize=True,
                    )
                return {"animated": True, "frames": len(frames), "format": fmt}

            has_alpha = image.mode in ("RGBA", "LA") or (image.mode == "P" and "transparency" in image.info)
            alpha = image.convert("RGBA").getchannel("A") if has_alpha else None
            rgb = _launder_frame(image.convert("RGB"), mode)
            if alpha is not None and fmt in ("PNG", "WEBP"):
                rgb.putalpha(alpha)

            if fmt == "JPEG":
                _flatten_alpha(rgb).save(dst, "JPEG", quality=95, optimize=True, progressive=True)
            elif fmt == "PNG":
                rgb.save(dst, "PNG", optimize=True, compress_level=9)
            elif fmt == "WEBP":
                rgb.save(dst, "WEBP", quality=95, method=4)
            else:
                rgb.save(dst, "GIF", optimize=True)
            return {"animated": False, "frames": 1, "format": fmt}
    except CleanerError:
        raise
    except Exception as exc:
        raise CleanerError(f"Image cleaning failed: {exc}") from exc


# ---------------------------------------------------------------------------
# Camera identity & naming
# ---------------------------------------------------------------------------

DEVICE_PROFILES = ("iphone", "android", "pixel", "neutral")


def resolve_device(requested: str) -> str:
    if requested in DEVICE_PROFILES:
        return requested
    return random.choices(["iphone", "android", "pixel"], weights=[45, 35, 20], k=1)[0]


def random_capture_time() -> datetime:
    now = datetime.now().astimezone()
    captured = now - timedelta(days=random.randint(2, 150), seconds=random.randint(0, 86400))
    return captured.replace(
        hour=random.randint(7, 22),
        minute=random.randint(0, 59),
        second=random.randint(0, 59),
        microsecond=0,
    )


def _image_ext(fmt: str) -> str:
    return {
        "jpeg": ".jpg",
        "png": ".png",
        "webp": ".webp",
        "gif": ".gif",
    }.get(fmt, ".png")


def _camera_name(is_video: bool, device: str, captured: datetime, ext: str) -> str:
    if device == "iphone":
        base = f"IMG_{random.randint(1000, 9999):04d}"
    elif device == "android":
        stamp = captured.strftime("%Y%m%d_%H%M%S")
        base = f"VID_{stamp}" if is_video else f"IMG_{stamp}"
    elif device == "pixel":
        stamp = captured.strftime("%Y%m%d_%H%M%S")
        base = f"PXL_{stamp}"
    else:
        base = f"VID_{random.randint(1000, 9999):04d}" if is_video else f"IMG_{random.randint(1000, 9999):04d}"
    return base + ext


def _choose_filename(
    output_dir: Path,
    is_video: bool,
    device: str,
    captured: datetime,
    source_format: str,
    animated: bool,
) -> tuple[str, datetime]:
    from uuid import uuid4

    if is_video:
        ext = ".MOV" if device == "iphone" else ".mp4"
    elif animated or device == "neutral":
        ext = _image_ext(source_format)
    else:
        ext = ".JPG"

    name = ""
    for _ in range(30):
        name = _camera_name(is_video, device, captured, ext)
        if not (output_dir / name).exists():
            return name, captured
        captured = captured + timedelta(seconds=1)
    stem = Path(name).stem
    return f"{stem}_{uuid4().hex[:6]}{ext}", captured


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------

def _build_actions(
    stats: dict[str, Any] | None,
    mode: str,
    is_video: bool,
    fallback_reencoded: bool,
    image_info: dict[str, Any] | None,
) -> list[str]:
    actions: list[str] = []
    if is_video:
        if mode == "quick":
            actions.append("Bitexact stream remux — zero pixel re-encoding")
        elif mode == "deep":
            actions.append("Deep pixel-lattice laundering — 4% scale round-trip, temporal noise, micro-contrast")
        else:
            actions.append("Paranoid laundering — geometry jitter, 1.5% timing shift, CRF 18 re-encode")
        dropped = (stats or {}).get("dropped_boxes") or []
        if dropped:
            actions.append(f"Physically removed {len(dropped)} container metadata box(es)")
        else:
            actions.append("No removable provenance boxes were present in the container")
        if stats and (stats.get("patched_handlers") or stats.get("patched_timestamps") or stats.get("patched_vendor")):
            actions.append("Normalized handler names, vendor tags, and creation timestamps")
        if stats and stats.get("offset_shift"):
            actions.append("Rewrote chunk offsets to preserve playback after moov resize")
        if fallback_reencoded:
            actions.append("Fallback re-encode used because stream copy was not possible")
    else:
        actions.append("Re-encoded image without EXIF, XMP, ICC, or text chunks")
        if mode != "quick":
            actions.append("Pixel-lattice laundering applied (noise + resize round-trip)")
        if image_info and image_info.get("animated"):
            actions.append(f"Processed all {image_info.get('frames', 1)} animation frames")
    actions.append("Post-clean forensic audit re-scanned the output")
    return actions


def _write_sidecar(output_dir: Path, result: dict[str, Any]) -> None:
    meta_dir = Path(output_dir) / ".meta"
    meta_dir.mkdir(parents=True, exist_ok=True)
    verification = result.get("verification") or {}
    payload = {
        "filename": result.get("output_filename"),
        "created_at": datetime.now().astimezone().isoformat(),
        "size": result.get("output_size_formatted"),
        "size_bytes": result.get("output_size_bytes"),
        "device": result.get("device"),
        "mode": result.get("mode"),
        "is_video": result.get("is_video"),
        "verified_clean": verification.get("verified_clean"),
        "risk_level": verification.get("risk_level"),
        "sha256": verification.get("sha256"),
        "elapsed_seconds": result.get("elapsed_seconds"),
        "capture_time": result.get("capture_time"),
    }
    path = meta_dir / f"{result.get('output_filename', 'output')}.json"
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)


def clean_file(
    input_path: str | Path,
    output_dir: str | Path = OUTPUT_DIR,
    mode: str = "quick",
    device: str = "auto",
) -> dict[str, Any]:
    """Audit, clean, normalize, re-audit, and return an honest result payload."""
    if mode not in ("quick", "deep", "paranoid"):
        raise CleanerError(f"Unknown mode: {mode}")
    input_path = Path(input_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()

    before = inspect_file(input_path)
    fmt = before.get("format", "unknown")
    if fmt not in ALLOWED_FORMATS:
        raise CleanerError(f"Unsupported media format: {fmt}")
    is_video = bool(before.get("is_video"))
    device = resolve_device(device)
    captured = random_capture_time()
    stats: dict[str, Any] | None = None
    fallback_reencoded = False
    image_info: dict[str, Any] | None = None
    output_path: Path

    if is_video:
        filename, captured = _choose_filename(output_dir, True, device, captured, fmt, False)
        tmp_path = output_dir / f".tmp_pvrge_{int(time.time() * 1000)}_{random.randint(1000, 9999)}{'.MOV' if device == 'iphone' else '.mp4'}"
        try:
            if mode == "quick":
                pipe = remux_lossless(input_path, tmp_path, device)
            else:
                pipe = reencode_laundered(input_path, tmp_path, mode, device)
            fallback_reencoded = bool(pipe.get("fallback_reencoded"))
            stats = sanitize_mp4_file(tmp_path, device, captured.timestamp())

            mid = inspect_file(tmp_path)
            if mid.get("contaminated"):
                extra = sanitize_mp4_file(tmp_path, device, captured.timestamp())
                for key in ("dropped_boxes", "patched_handlers", "patched_timestamps", "patched_vendor", "padded_bytes", "offset_shift"):
                    if key == "dropped_boxes":
                        stats[key] = (stats.get(key) or []) + (extra.get(key) or [])
                    else:
                        stats[key] = (stats.get(key) or 0) + (extra.get(key) or 0)

            output_path = output_dir / filename
            os.replace(tmp_path, output_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise
    else:
        image_info = image_probe(input_path)
        animated = bool(image_info.get("animated"))
        if animated:
            device = "neutral"
        filename, captured = _choose_filename(output_dir, False, device, captured, fmt, animated)
        output_path = output_dir / filename
        try:
            image_info = clean_image_file(input_path, output_path, mode)
        except Exception:
            if output_path.exists():
                output_path.unlink()
            raise

    try:
        stamp = captured.timestamp()
        os.utime(output_path, (stamp, stamp))
    except OSError:
        pass

    after = inspect_file(output_path)
    verified_clean = bool(after.get("risk_level") == "Clean" and not after.get("contaminated"))
    verification = {
        "verified_clean": verified_clean,
        "risk_level": after.get("risk_level"),
        "signatures_remaining": len(after.get("signatures") or []),
        "suspicious_boxes_remaining": len(after.get("suspicious_boxes") or []),
        "metadata_boxes_remaining": len(after.get("metadata_boxes") or []),
        "bytes_scanned": (after.get("scan") or {}).get("bytes", 0),
        "sha256": after.get("sha256"),
    }

    actions = _build_actions(stats, mode, is_video, fallback_reencoded, image_info)
    if mode == "quick":
        synthid_verdict = "CONTAINER ONLY (PIXEL MARK MAY PERSIST)"
    else:
        synthid_verdict = "PIXEL LATTICE PERTURBED (PROBABILISTIC)"

    assessment = {
        "was_contaminated": bool(before.get("contaminated")),
        "status_before": "BAD (CONTAMINATED)" if before.get("contaminated") else "GOOD (NO TRACKING DETECTED)",
        "status_after": "VERIFIED CLEAN" if verified_clean else "RESIDUAL RISK",
        "c2pa_verdict": "FLAGGED → STRIPPED" if before.get("c2pa_detected") else "NONE FOUND",
        "ai_verdict": (
            "AI SIGNATURES → PURGED" if before.get("ai_signatures_detected")
            else "XMP METADATA → PURGED" if before.get("xmp_detected")
            else "NONE FOUND"
        ),
        "synthid_verdict": synthid_verdict,
        "actions_taken": actions,
    }

    if is_video:
        pipeline = ["forensic-audit"]
        pipeline.append("bitexact-remux" if mode == "quick" else f"{mode}-reencode")
        pipeline.extend(["container-sanitize", "timestamp-normalize", "post-audit"])
    else:
        pipeline = ["forensic-audit", "metadata-strip"]
        if mode != "quick":
            pipeline.append(f"{mode}-pixel-launder")
        pipeline.append("post-audit")

    result: dict[str, Any] = {
        "success": True,
        "mode": mode,
        "device": device,
        "elapsed_seconds": round(time.time() - started, 2),
        "output_filename": output_path.name,
        "output_path": str(output_path),
        "output_size_bytes": after.get("size_bytes"),
        "output_size_formatted": after.get("size_formatted"),
        "is_video": is_video,
        "before_audit": before,
        "after_audit": after,
        "assessment": assessment,
        "verification": verification,
        "pipeline": pipeline,
        "input_sha256": before.get("sha256"),
        "output_sha256": after.get("sha256"),
        "capture_time": captured.isoformat(),
        "fallback_reencoded": fallback_reencoded,
    }
    _write_sidecar(output_dir, result)
    return result
