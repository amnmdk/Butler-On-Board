#!/usr/bin/env python3
"""
butler_cleanup_tmp.py - Safe cleanup of Butler temporary audio files.

Targets ONLY the whitelisted tmp directories. Never touches scripts,
models, configs, reports, or logs.

Usage:
  python3 butler_cleanup_tmp.py          # dry-run (default, no deletion)
  python3 butler_cleanup_tmp.py --apply  # actually delete old files
  python3 butler_cleanup_tmp.py --days 3 # change age threshold
"""
import argparse
import json
import os
import time

ALLOWED_DIRS = [
    "/mnt/downloads/assistant/tmp/tts",
    "/mnt/downloads/assistant/tmp/web_voice",
    "/mnt/downloads/assistant/audio-tests",
]

ALLOWED_EXTENSIONS = {".wav", ".webm", ".mp3", ".ogg"}


def scan(directories, max_age_days):
    candidates = []
    now = time.time()
    cutoff = now - max_age_days * 86400
    for d in directories:
        if not os.path.isdir(d):
            continue
        for fname in os.listdir(d):
            fpath = os.path.join(d, fname)
            if not os.path.isfile(fpath):
                continue
            ext = os.path.splitext(fname)[1].lower()
            if ext not in ALLOWED_EXTENSIONS:
                continue
            try:
                mtime = os.path.getmtime(fpath)
                size = os.path.getsize(fpath)
            except OSError as e:
                candidates.append({"path": fpath, "error": str(e)})
                continue
            if mtime < cutoff:
                age_days = round((now - mtime) / 86400, 1)
                candidates.append({
                    "path": fpath,
                    "size_bytes": size,
                    "age_days": age_days,
                    "mtime": mtime,
                })
    return candidates


def main():
    parser = argparse.ArgumentParser(description="Butler tmp audio cleanup")
    parser.add_argument("--apply", action="store_true", help="Actually delete files (default: dry-run)")
    parser.add_argument("--days", type=float, default=7.0, help="Delete files older than N days (default: 7)")
    args = parser.parse_args()

    candidates = scan(ALLOWED_DIRS, args.days)
    results = []
    total_freed = 0

    for c in candidates:
        if "error" in c:
            results.append({**c, "deleted": False, "error": c["error"]})
            continue
        if args.apply:
            try:
                os.remove(c["path"])
                total_freed += c.get("size_bytes", 0)
                results.append({**c, "deleted": True})
            except OSError as e:
                results.append({**c, "deleted": False, "error": str(e)})
        else:
            results.append({**c, "deleted": False, "dry_run": True})

    n_candidates = len([r for r in results if "error" not in r])
    n_deleted = len([r for r in results if r.get("deleted")])

    output = {
        "dry_run": not args.apply,
        "max_age_days": args.days,
        "scanned_dirs": ALLOWED_DIRS,
        "candidates": n_candidates,
        "deleted": n_deleted,
        "freed_bytes": total_freed if args.apply else 0,
        "files": results,
    }
    print(json.dumps(output, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
