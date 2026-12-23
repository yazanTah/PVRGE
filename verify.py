#!/usr/bin/env python3
"""
P V R G E  //  forensic audit CLI
=================================
Inspect a media file for C2PA / JUMBF / XMP / muxer provenance without
modifying it.

Usage:
    python verify.py FILE
    python verify.py FILE --json
    python verify.py FILE --boxes

Exit codes:
    0  clean (no provenance signals)
    1  contaminated / suspicious
    2  error
"""

from __future__ import annotations

import argparse
import json
import sys

from cleaner import VERSION, CleanerError, inspect_file, human_size


def _print_table(title: str, rows: list[tuple[str, str, str]]) -> None:
    if not rows:
        return
    print(f"\n{title}")
    print("-" * len(title))
    width_a = max(len(row[0]) for row in rows)
    width_b = max(len(row[1]) for row in rows)
    for first, second, third in rows:
        print(f"{first:<{width_a}}  {second:<{width_b}}  {third}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="verify.py",
        description="Forensic audit for AI provenance signals in media.",
    )
    parser.add_argument("file", help="Path to the media file")
    parser.add_argument("--json", action="store_true", help="Emit the full audit as JSON")
    parser.add_argument("--boxes", action="store_true", help="Print every parsed container box")
    args = parser.parse_args(argv)

    try:
        audit = inspect_file(args.file)
    except CleanerError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(audit, indent=2, ensure_ascii=False))
        return 1 if audit["contaminated"] else 0

    print(f"P V R G E  //  FORENSIC AUDIT  v{VERSION}")
    print("=" * 52)
    print(f"file        {audit['filename']}")
    print(f"format      {audit['format']}")
    print(f"size        {audit['size_formatted']} ({audit['size_bytes']} bytes)")
    print(f"sha256      {audit['sha256']}")
    print(f"risk        {audit['risk_level']}")
    print(f"verdict     {'CONTAMINATED' if audit['contaminated'] else 'CLEAN'}")
    scan = audit.get("scan") or {}
    print(f"scan        {human_size(scan.get('bytes', 0))} · {scan.get('scope', 'unknown')}")

    signature_rows = [
        (
            hit.get("label", hit.get("key", "?")),
            hit.get("category", "?"),
            f"x{hit.get('count', 1)} @ {hit.get('offset', -1)}",
        )
        for hit in audit.get("signatures") or []
    ]
    _print_table("SIGNATURES", signature_rows)

    box_rows = [
        (
            item.get("path", item.get("type", "?")),
            item.get("type", "?"),
            f"offset {item.get('offset')} · {human_size(item.get('size', 0))}",
        )
        for item in audit.get("suspicious_boxes") or []
    ]
    _print_table("SUSPICIOUS BOXES", box_rows)

    metadata_rows = [
        (
            item.get("path", item.get("type", "?")),
            item.get("type", "?"),
            f"offset {item.get('offset')} · {human_size(item.get('size', 0))}",
        )
        for item in audit.get("metadata_boxes") or []
    ]
    _print_table("METADATA BOXES", metadata_rows)

    if args.boxes:
        all_rows = [
            (
                item.get("path", item.get("type", "?")),
                item.get("type", "?"),
                f"offset {item.get('offset')} · {human_size(item.get('size', 0))}",
            )
            for item in audit.get("boxes") or []
        ]
        _print_table("ALL BOXES", all_rows)

    tags = audit.get("raw_tags") or {}
    if tags:
        print("\nRAW TAGS")
        print("--------")
        for key in sorted(tags):
            print(f"{key}: {tags[key]}")

    print()
    return 1 if audit["contaminated"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
