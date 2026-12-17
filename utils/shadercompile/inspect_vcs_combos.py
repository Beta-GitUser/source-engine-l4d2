#!/usr/bin/env python3
"""Inspect a Source .vcs static-combo directory using vertexshaderdx8.cpp logic.

Useful for reproducing FindCombo() failures without launching/rebuilding the engine.
Supports the v5/v6 shader cache directory format used by FindShaderStaticCombo().
"""
import argparse
import re
import struct
import sys
from math import prod
from pathlib import Path

HEADER = struct.Struct("<7I")
COMBO_RECORD = struct.Struct("<2I")


def count_source_combos(path: Path):
    text = path.read_text(errors="replace")
    counts = {"STATIC": [], "DYNAMIC": []}
    pattern = re.compile(r'^\s*//\s*(STATIC|DYNAMIC):\s*"[^"\n]+"\s*"(\d+)\s*\.\.\s*(\d+)"', re.MULTILINE)
    for kind, low, high in pattern.findall(text):
        lo, hi = int(low), int(high)
        if hi < lo:
            raise ValueError(f"{path}: invalid {kind} range {lo}..{hi}")
        counts[kind].append(hi - lo + 1)
    if not counts["DYNAMIC"]:
        raise ValueError(f"{path}: no DYNAMIC combo declarations found")
    dynamic = prod(counts["DYNAMIC"])
    static = prod(counts["STATIC"]) if counts["STATIC"] else 1
    return static, dynamic


def inspect(path: Path, requested: int, source: Path | None = None, full_index: bool = False) -> int:
    data = path.read_bytes()
    if len(data) < HEADER.size:
        raise ValueError(f"{path}: shorter than VCS header ({len(data)} bytes)")

    version, total, dynamic, flags, centroid, static_count, source_crc = HEADER.unpack_from(data)
    if version < 5:
        raise ValueError(f"{path}: VCS version {version} uses the legacy lookup path; expected v5/v6")
    if dynamic == 0:
        raise ValueError(f"{path}: invalid zero dynamic-combo count")
    if full_index:
        static_request, dynamic_slot = divmod(requested, dynamic)
        print(f"engine full index {requested} -> VCS static ID {static_request}, dynamic slot {dynamic_slot} (header dyn={dynamic})")
    else:
        static_request, dynamic_slot = requested, None

    table_end = HEADER.size + static_count * COMBO_RECORD.size
    if table_end > len(data):
        raise ValueError(f"{path}: static combo directory extends past EOF")
    records = [COMBO_RECORD.unpack_from(data, HEADER.size + i * COMBO_RECORD.size)
               for i in range(static_count)]

    aliases = []
    alias_offset = table_end
    if version == 6:
        if alias_offset + 4 > len(data):
            raise ValueError(f"{path}: truncated v6 alias count")
        alias_count, = struct.unpack_from("<I", data, alias_offset)
        alias_offset += 4
        if alias_offset + alias_count * COMBO_RECORD.size > len(data):
            raise ValueError(f"{path}: v6 alias directory extends past EOF")
        aliases = [COMBO_RECORD.unpack_from(data, alias_offset + i * COMBO_RECORD.size)
                   for i in range(alias_count)]
        alias_offset += alias_count * COMBO_RECORD.size

    def binary_search(combo_id, rows):
        lo, hi = 0, len(rows)
        while lo < hi:
            mid = (lo + hi) // 2
            if combo_id < rows[mid][0]:
                hi = mid
            elif combo_id > rows[mid][0]:
                lo = mid + 1
            else:
                return mid
        return -1

    alias_idx = binary_search(static_request, aliases)
    source_id = aliases[alias_idx][1] if alias_idx >= 0 else static_request
    combo_idx = binary_search(source_id, records)
    print(f"file={path} version={version} total={total} dynamic={dynamic} "
          f"static_records={static_count} aliases={len(aliases)} source_crc=0x{source_crc:08x}")
    if source:
        source_static, source_dynamic = count_source_combos(source)
        print(f"source={source} declares static={source_static} dynamic={source_dynamic} "
              f"total={source_static * source_dynamic}")
        if (source_static * source_dynamic != total) or source_dynamic != dynamic:
            print("MISMATCH: this VCS header does not match the current FXC combo declarations")
            if full_index:
                source_static_id, source_dynamic_slot = divmod(requested, source_dynamic)
                print(f"current source would split full index {requested} -> static ID {source_static_id}, "
                      f"dynamic slot {source_dynamic_slot}; runtime instead looks up VCS ID {static_request}")
                if source_static_id != static_request:
                    print("WARNING: runtime lookup can select a different static shader variant than the current source intends")
        else:
            print("VCS combo counts match the current FXC declarations")
    if combo_idx < 0:
        print(f"FindCombo({static_request}) -> missing (alias source {source_id}); this matches the engine warning")
        return 1

    offset = records[combo_idx][1]
    next_offset = records[combo_idx + 1][1] if combo_idx + 1 < len(records) else len(data)
    print(f"FindCombo({static_request}) -> record {combo_idx}, file offset {offset}, "
          f"next offset {next_offset}; combo payload range is plausible={offset <= next_offset <= len(data)}")
    if not (0 <= offset <= next_offset <= len(data)):
        print("WARNING: combo offsets are out of bounds or non-monotonic")
        return 2
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("vcs_file", type=Path)
    combo_args = parser.add_mutually_exclusive_group()
    combo_args.add_argument("--combo", type=lambda s: int(s, 0), default=None,
                            help="static combo ID to test (default: 0)")
    combo_args.add_argument("--index", type=lambda s: int(s, 0),
                            help="full engine shader index; split using the VCS dynamic count exactly as the engine does")
    parser.add_argument("--source-fxc", type=Path,
                        help="optional FXC source file; compare its declared combo counts with the VCS header")
    args = parser.parse_args()
    try:
        full_index = args.index is not None
        requested = args.index if full_index else (args.combo if args.combo is not None else 0)
        return inspect(args.vcs_file, requested, args.source_fxc, full_index)
    except (OSError, ValueError, struct.error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
