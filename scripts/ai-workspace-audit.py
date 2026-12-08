"""Read-only work-directory hygiene report, ported from ohmyrust.

Source: https://github.com/agnogad/ohmyrust/tree/f55a9c41af363deff095355abbb03e91f65508a3
Original: src/fs_util.rs::dir_size_bytes, src/clean.rs::bytes_to_mb and CleanReport.
Copyright (c) 2026 ohmyrust contributors. MIT; see ohmyrust-LICENSE.txt.
Adaptations: Windows reparse-point protection, bounded traversal, explicit
incomplete results, and per-child inventory. No deletion or Cargo invocation:
this is the reporting half of upstream clean, for non-Rust workspaces.
Optional review filters adapt gelenmedya/rustyfiles@70dd91fbd67c36d017526dcff15226bf16b0bdfa,
rf-core/src/organize/rule.rs (ext_of, clean_ext, name/age conditions)
and safety.rs (PARTIAL_EXTS, is_partial_download). MIT; see rustyfiles-LICENSE.txt.
Only a bounded read-only candidate report, not the original move/recycle planner.
"""
from __future__ import annotations

import argparse
import heapq
import json
import math
import os
from pathlib import Path
import stat
import time
import unicodedata
from dataclasses import dataclass, asdict


SOURCE = "agnogad/ohmyrust@f55a9c41af363deff095355abbb03e91f65508a3"
DEFAULT_WARNING_MB = 2048.0
REVIEW_SOURCE = "gelenmedya/rustyfiles@70dd91fbd67c36d017526dcff15226bf16b0bdfa"
PARTIAL_EXTS = frozenset(("crdownload","part","partial","tmp","temp","download","opdownload",
                          "!ut","!bt","!qb","bc!","aria2","filepart","downloading",
                          "unconfirmed","crswap","swp"))
REVIEW_HIDDEN = getattr(stat,"FILE_ATTRIBUTE_HIDDEN",2) | getattr(stat,"FILE_ATTRIBUTE_SYSTEM",4)


def ext_of(name):
    i = name.rfind(".")
    return name[i+1:] if 0 < i < len(name)-1 else ""


def is_partial_download(name):
    lower = name.lower()
    return lower.startswith(("~$", ".~lock.")) or ext_of(lower) in PARTIAL_EXTS


def review_fold(text):
    # NFC + case-insensitive matching; a deliberately smaller subset of
    # rustyfiles' locale-aware fold_case. No path or wildcard matching.
    return unicodedata.normalize("NFC",text).lower().replace("\u0307","").replace("\u0131","i")


class Review:
    def __init__(self, root, extensions, contains, older_days, limit, now=None):
        self.root = root
        self.extensions = frozenset(review_fold(x.strip().lstrip("*").lstrip(".")) for x in extensions)
        self.contains = review_fold(contains.strip())
        if not self.extensions and not self.contains:
            raise ValueError("review requires an explicit extension or name condition")
        if "" in self.extensions or len(self.extensions)>32 or any(
                len(x)>64 or any(c in x for c in "/\\:*?") for x in self.extensions):
            raise ValueError("invalid review extension")
        if len(self.contains)>200 or any(c in self.contains for c in "/\\"):
            raise ValueError("invalid review name condition")
        if not isinstance(older_days,int) or not 0<=older_days<=36500 or not 1<=limit<=200:
            raise ValueError("invalid review age or result limit")
        self.older_days=older_days
        self.limit=limit
        self.now=time.time() if now is None else now
        self.heap=[]
        self.matched=0
        self.matched_bytes=0
        self.skipped=0

    def visit(self,path,info):
        rel=path.relative_to(self.root)
        if (any(x.startswith(".") or x.lower() in ("__pycache__","node_modules") for x in rel.parts)
                or getattr(info,"st_file_attributes",0)&REVIEW_HIDDEN or is_partial_download(path.name)):
            self.skipped+=1
            return
        if self.extensions and review_fold(ext_of(path.name)) not in self.extensions:
            return
        if self.contains and self.contains not in review_fold(path.name):
            return
        if info.st_mtime<=0 or self.now-info.st_mtime<=self.older_days*86400:
            return
        name=str(rel)
        row={"path":name,"bytes":info.st_size,"modified_epoch_seconds":info.st_mtime,
             "decision":"review_only"}
        self.matched+=1
        self.matched_bytes+=info.st_size
        item=(info.st_size,name,row)
        if len(self.heap)<self.limit:
            heapq.heappush(self.heap,item)
        elif item[:2]>self.heap[0][:2]:
            heapq.heapreplace(self.heap,item)

    def result(self,complete):
        return {"source":REVIEW_SOURCE,"extensions":sorted(self.extensions),"contains":self.contains,
                "older_than_days":self.older_days,"matching_files":self.matched,
                "matching_bytes":self.matched_bytes,"safety_skipped":self.skipped,
                "rows":[item[2] for item in sorted(self.heap,key=lambda x:x[:2],reverse=True)],
                "truncated":self.matched>len(self.heap),"measurement_complete":complete,
                "applied":False,"note":"Metadata matches only. Not duplicate detection or permission to delete."}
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


def dir_size_bytes(path: Path, *, max_entries: int = 100_000, review=None) -> Measure:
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
                if review is not None:
                    review.visit(current, info)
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


def clean_report(cwd: Path, *, min_mb: float = 0, max_entries: int = 100_000,
                 review_extensions=(), review_contains="", review_older_days=7, review_limit=50) -> dict:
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
    review=None
    if review_extensions or review_contains:
        protected=[Path(x).resolve() for x in (os.environ.get("WINDIR"),os.environ.get("ProgramFiles"),
                    os.environ.get("ProgramFiles(x86)"),os.environ.get("LOCALAPPDATA"),
                    os.environ.get("APPDATA")) if x]
        home=Path.home().resolve()
        if cwd==Path(cwd.anchor) or cwd==home or any(cwd==p or p in cwd.parents or cwd in p.parents for p in protected):
            raise ValueError("review requires a specific non-system workspace")
        review=Review(cwd,review_extensions,review_contains,review_older_days,review_limit)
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
            child = dir_size_bytes(Path(entry.path), max_entries=remaining, review=review)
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
        **({"review": review.result(complete and total.complete)} if review else {}),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cwd", type=Path, required=True,
                        help="Explicit workspace directory to measure; no whole-PC scan")
    parser.add_argument("--min-mb", type=float, default=0)
    parser.add_argument("--max-entries", type=int, default=100_000)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--review-ext", action="append", default=[], help="Explicit extension to review; repeat for alternatives")
    parser.add_argument("--review-contains", default="", help="Optional literal filename substring")
    parser.add_argument("--review-older-days", type=int, default=7)
    parser.add_argument("--review-limit", type=int, default=50)
    args = parser.parse_args()
    try:
        report = clean_report(args.cwd, min_mb=args.min_mb, max_entries=args.max_entries,
                              review_extensions=args.review_ext, review_contains=args.review_contains,
                              review_older_days=args.review_older_days, review_limit=args.review_limit)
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
        if "review" in report:
            review=report["review"]
            print(f"Review candidates: {review['matching_files']} ({bytes_to_mb(review['matching_bytes'])} MiB); not deletion advice")
            for row in review["rows"]:
                print(f"{row['bytes']:12d} bytes  {row['path']}")
        print(report["recommendation"])
    return report["exit_code"]


if __name__ == "__main__":
    raise SystemExit(main())
