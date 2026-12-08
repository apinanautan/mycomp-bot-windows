"""Read-only work-directory hygiene report, ported from ohmyrust.

Source: https://github.com/agnogad/ohmyrust/tree/f55a9c41af363deff095355abbb03e91f65508a3
Original: src/fs_util.rs::dir_size_bytes, src/clean.rs::bytes_to_mb and CleanReport.
Copyright (c) 2026 ohmyrust contributors. MIT; see ohmyrust-LICENSE.txt.
Adaptations: Windows reparse-point protection, bounded traversal, explicit
incomplete results, and per-child inventory. No deletion or Cargo invocation:
this is the reporting half of upstream clean, for non-Rust workspaces.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import stat
from dataclasses import dataclass, asdict


SOURCE = "agnogad/ohmyrust@f55a9c41af363deff095355abbb03e91f65508a3"
DEFAULT_WARNING_MB = 2048.0
REPARSE = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


def linked(st: os.stat_result) -> bool:
    return stat.S_ISLNK(st.st_mode) or bool(
        getattr(st, "st_file_attributes", 0) & REPARSE
    )


@dataclass
class Measure:
    bytes: int = 0
    files: int = 0
    directories: int = 0
    links_skipped: int = 0
    unreadable: int = 0
    special_skipped: int = 0
    limit_reached: bool = False

    @property
    def complete(self) -> bool:
        return not (self.links_skipped or self.unreadable or self.special_skipped or self.limit_reached)


def bytes_to_mb(size: int) -> float:
    # Rust upstream uses (raw * 100.0).round() / 100.0 on nonnegative bytes.
    return math.floor((size / (1024 * 1024)) * 100 + 0.5) / 100


def dir_size_bytes(path: Path, *, max_entries: int = 100_000) -> Measure:
    """Translation of upstream's iterative stack and symlink_metadata walk.

    Unlike upstream, an unmeasured entry is counted and surfaced, never silently
    interpreted as zero. Reparse points (including junctions) are not followed.
    """
    result = Measure()
    stack = [path]
    inspected = 0
    while stack:
        current = stack.pop()
        if inspected >= max_entries:
            result.limit_reached = True
            break
        inspected += 1
        try:
            info = current.lstat()
            if linked(info):
                result.links_skipped += 1
            elif stat.S_ISREG(info.st_mode):
                result.bytes += info.st_size
                result.files += 1
            elif stat.S_ISDIR(info.st_mode):
                result.directories += 1
                # Never allocate an unbounded list for a large directory.
                with os.scandir(current) as entries:
                    for entry in entries:
                        if inspected + len(stack) >= max_entries:
                            result.limit_reached = True
                            break
                        stack.append(Path(entry.path))
            else:
                result.special_skipped += 1
        except OSError:
            result.unreadable += 1
    return result


def clean_report(cwd: Path, *, min_mb: float = 0, max_entries: int = 100_000) -> dict:
    """Dry-run report only. Original CleanReport fields are retained.

    Here the user explicitly selects the workspace instead of a Cargo ./target.
    File names are not interpreted as permission to remove anything.
    """
    if not math.isfinite(min_mb) or min_mb < 0:
        raise ValueError("min_mb must be finite and nonnegative")
    if not 1 <= max_entries <= 1_000_000:
        raise ValueError("max_entries must be between 1 and 1000000")
    cwd = Path(os.path.abspath(cwd))
    # A direct symlink/junction root or ancestor must not silently redirect scan.
    for parent in (cwd, *cwd.parents):
        if linked(parent.lstat()):
            raise ValueError("workspace path crosses a symlink or reparse point")
    if not cwd.is_dir():
        raise ValueError("workspace must be an existing directory")
    rows = []
    count = 0
    complete = True
    total = Measure()
    with os.scandir(cwd) as entries:
        for entry in entries:
            remaining = max_entries - count
            if remaining <= 0:
                total.limit_reached = True
                complete = False
                break
            child = dir_size_bytes(Path(entry.path), max_entries=remaining)
            count += child.files + child.directories + child.links_skipped + child.unreadable + child.special_skipped
            for field in ("bytes", "files", "directories", "links_skipped", "unreadable", "special_skipped"):
                setattr(total, field, getattr(total, field) + getattr(child, field))
            total.limit_reached |= child.limit_reached
            complete &= child.complete
            rows.append({
                "name": entry.name,
                "mb": bytes_to_mb(child.bytes),
                **asdict(child),
                "complete": child.complete,
            })
            if child.limit_reached:
                # Remaining folders are unknown; no all-clear claim.
                break
    rows.sort(key=lambda item: (-item["bytes"], item["name"].casefold()))
    mb_before = bytes_to_mb(total.bytes)
    warning = min_mb if min_mb > 0 else DEFAULT_WARNING_MB
    # Original clean.rs marks a bloated target without a cleanup strategy degraded.
    status = "degraded" if not complete or mb_before > warning else "ok"
    return {
        "source": SOURCE,
        "status": status,
        "exit_code": 2 if status == "degraded" else 0,
        "cwd": str(cwd),
        "target_exists": True,
        "target_mb_before": mb_before,
        "target_mb_after": mb_before,
        "threshold_mb": min_mb,
        "warning_threshold_mb": warning,
        "strategy": "report-only",
        "applied": False,
        "recommendation": "Review measured folders; no artifact has been classified as safe to delete.",
        "action_result": None,
        "measurement_complete": complete and total.complete,
        "measurement": asdict(total),
        "entries": rows,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", type=Path, required=True,
                        help="Explicit workspace directory to measure; no whole-PC scan")
    parser.add_argument("--min-mb", type=float, default=0)
    parser.add_argument("--max-entries", type=int, default=100_000)
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        report = clean_report(args.cwd, min_mb=args.min_mb, max_entries=args.max_entries)
    except (OSError, ValueError) as exc:
        parser.exit(2, f"Workspace audit failed: {exc}\n")
    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2))
    else:
        print(f"Workspace: {report['cwd']}")
        print(f"Measured: {report['target_mb_before']:.2f} MiB "
              f"({report['measurement']['files']} files); {report['status']}")
        print(f"Complete: {report['measurement_complete']}; applied: false; deleted: 0")
        for row in report["entries"]:
            suffix = "" if row["complete"] else " [partial]"
            print(f"{row['mb']:12.2f} MiB  {row['files']:7d} files  {row['name']}{suffix}")
        print(report["recommendation"])
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
