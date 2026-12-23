#!/usr/bin/env python3
"""
P V R G E  //  selftest
========================
Builds contaminated fixtures, runs every cleaning mode, and asserts that the
outputs are byte-level clean and still decodable.

Usage:
    python selftest.py

Exit code 0 = all checks passed, 1 = failures.
"""

from __future__ import annotations

import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from cleaner import C2PA_UUID, VERSION, clean_file, get_ffmpeg_bin, inspect_file, probe_media


def _run(cmd: list[str], timeout: int = 240) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "").strip()[-2000:]
        raise RuntimeError(f"command failed: {' '.join(cmd)}\n{tail}")
    return proc


def _box(btype: bytes, payload: bytes) -> bytes:
    total = 8 + len(payload)
    return struct.pack(">I", total) + btype + payload


def make_video(path: Path) -> None:
    _run([
        get_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "testsrc2=size=320x240:rate=24:duration=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest",
        str(path),
    ])


def make_contaminated_video(src: Path, dst: Path) -> None:
    _run([
        get_ffmpeg_bin(), "-y", "-hide_banner", "-loglevel", "error",
        "-i", str(src), "-c", "copy",
        "-metadata", "title=c2pa.manifest",
        "-metadata", "comment=Google Veo SynthID trainedAlgorithmicMedia",
        "-metadata", "encoder=Lavf test",
        str(dst),
    ])
    uuid_payload = (
        C2PA_UUID + b"\x00" * 6
        + b"c2pa.manifest trainedAlgorithmicMedia Google Flow Veo SynthID"
    )
    jumb_payload = b"jumbf c2pa.manifest urn:c2pa trainedAlgorithmicMedia"
    with open(dst, "ab") as handle:
        handle.write(_box(b"uuid", uuid_payload))
        handle.write(_box(b"jumb", jumb_payload))


def make_png(path: Path) -> None:
    from PIL import Image, PngImagePlugin

    image = Image.new("RGB", (320, 240))
    pixels = image.load()
    for y in range(240):
        for x in range(320):
            pixels[x, y] = (x % 256, y % 256, (x + y) % 256)
    info = PngImagePlugin.PngInfo()
    info.add_text("c2pa.manifest", "urn:c2pa")
    info.add_text("Comment", "Google Flow Veo SynthID trainedAlgorithmicMedia")
    image.save(path, pnginfo=info)


def make_jpeg(path: Path) -> None:
    from PIL import Image

    image = Image.new("RGB", (320, 240), (120, 80, 40))
    exif = image.getexif()
    exif[0x010E] = "Google Veo SynthID c2pa.manifest"
    image.save(path, exif=exif, quality=95)


def check(condition: bool, label: str, failures: list[str]) -> None:
    if condition:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}")
        failures.append(label)


def test_video(contaminated: Path, output_dir: Path, mode: str, failures: list[str]) -> None:
    print(f"\n[mode {mode}] video")
    result = clean_file(contaminated, output_dir, mode=mode, device="android")
    verification = result.get("verification") or {}
    after = result.get("after_audit") or {}
    check(result.get("success") is True, "clean_file returned success", failures)
    check(verification.get("verified_clean") is True, "verification.verified_clean", failures)
    check(verification.get("risk_level") == "Clean", "risk_level is Clean", failures)
    check(verification.get("signatures_remaining") == 0, "zero signatures remain", failures)
    check(not after.get("suspicious_boxes"), "zero suspicious boxes remain", failures)
    check(not after.get("metadata_boxes"), "zero metadata boxes remain", failures)
    output = Path(result["output_path"])
    check(output.exists() and output.stat().st_size > 0, "output file exists", failures)
    probe = probe_media(output)
    has_video = any(
        stream.get("codec_type") == "video" and not (stream.get("disposition") or {}).get("attached_pic")
        for stream in probe.get("streams") or []
    )
    check(has_video, "ffprobe sees a decodable video stream", failures)


def test_images(tmp: Path, failures: list[str]) -> None:
    print("\n[images]")
    png = tmp / "ai_flow.png"
    jpeg = tmp / "ai_flow.jpg"
    make_png(png)
    make_jpeg(jpeg)

    png_audit = inspect_file(png)
    check(png_audit.get("contaminated") is True, "PNG fixture is flagged before cleaning", failures)
    png_result = clean_file(png, tmp / "out_png", mode="quick", device="neutral")
    check(
        (png_result.get("verification") or {}).get("verified_clean") is True,
        "PNG quick clean verifies clean",
        failures,
    )
    check(
        not (png_result.get("after_audit") or {}).get("metadata_boxes"),
        "PNG output has no metadata chunks",
        failures,
    )

    jpeg_audit = inspect_file(jpeg)
    check(jpeg_audit.get("contaminated") is True, "JPEG fixture is flagged before cleaning", failures)
    jpeg_result = clean_file(jpeg, tmp / "out_jpg", mode="deep", device="iphone")
    check(
        (jpeg_result.get("verification") or {}).get("verified_clean") is True,
        "JPEG deep clean verifies clean",
        failures,
    )
    check(
        str(jpeg_result.get("output_filename", "")).endswith(".JPG"),
        "iPhone JPEG uses camera-roll naming",
        failures,
    )


def main() -> int:
    failures: list[str] = []
    print(f"P V R G E  //  SELFTEST  v{VERSION}")
    print("=" * 52)
    with tempfile.TemporaryDirectory(prefix="pvrge_selftest_") as temp:
        tmp = Path(temp)
        source = tmp / "source.mp4"
        contaminated = tmp / "contaminated.mp4"
        print("[fixture] building synthetic contaminated video")
        make_video(source)
        make_contaminated_video(source, contaminated)

        audit = inspect_file(contaminated)
        check(audit.get("contaminated") is True, "video fixture is flagged before cleaning", failures)
        check(audit.get("c2pa_detected") is True, "C2PA detected in fixture", failures)
        check(audit.get("ai_signatures_detected") is True, "AI signatures detected in fixture", failures)
        check(
            any(hit.get("category") == "muxer" for hit in audit.get("signatures") or []),
            "muxer fingerprint detected in fixture",
            failures,
        )

        for mode in ("quick", "deep", "paranoid"):
            test_video(contaminated, tmp / f"out_{mode}", mode, failures)

        test_images(tmp, failures)

    print("\n" + "=" * 52)
    if failures:
        print(f"RESULT: FAIL ({len(failures)} check(s))")
        for label in failures:
            print(f"  - {label}")
        return 1
    print("RESULT: PASS — container signals stripped, outputs decodable")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
