#!/usr/bin/env python3
"""Autonomous slot wrapper: refresh data safely, then build one daily video.

Scheduled by the three PlaySignal video automations (morning/midday/evening).
Never crashes the schedule on a network hiccup: stale or unchanged data still
lets make_video.py pick the best live card (expired cards are filtered out).

Also regenerates the posting calendar, short-link pages, and link registry so
the built video/post kit always uses the current short domain and slugs.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data.json"


def run(cmd: list[str], timeout: int) -> subprocess.CompletedProcess | None:
    try:
        return subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except Exception as exc:
        print(f"[daily] {' '.join(cmd[:2])} skipped ({type(exc).__name__})")
        return None


def data_age_hours() -> float:
    try:
        d = json.loads(DATA.read_text(encoding="utf-8"))
        ts = str(d.get("updatedAt") or "").replace("Z", "+00:00")
        when = dt.datetime.fromisoformat(ts)
        return (dt.datetime.now(dt.timezone.utc) - when).total_seconds() / 3600
    except Exception:
        return 999.0


def main() -> int:
    argv = list(sys.argv[1:])
    slot = "midday"
    passthrough: list[str] = []
    i = 0
    while i < len(argv):
        if argv[i] == "--slot" and i + 1 < len(argv):
            slot = argv[i + 1]
            i += 2
            continue
        passthrough.append(argv[i])
        i += 1
    # 1) pull fresh data/calendar if a remote is configured (best effort)
    pull = run(["git", "pull", "--ff-only"], timeout=60)
    if pull is not None and pull.returncode != 0:
        print("[daily] git pull unavailable; using local data")
    # 2) if local data is stale, refresh directly (best effort)
    refreshed = False
    if data_age_hours() > 5.0:
        r = run([sys.executable, str(ROOT / "update_data.py")], timeout=240)
        refreshed = r is not None and r.returncode == 0
        if r is not None and r.returncode != 0:
            print("[daily] data refresh failed; continuing with existing data.json")
    # 3) keep calendar + short-link pages/registry in sync (best effort)
    for script in ("make_calendar.py", "build_short_links.py"):
        r = run([sys.executable, str(ROOT / script)], timeout=120)
        if r is not None and r.returncode != 0:
            print(f"[daily] {script} failed; continuing with existing pages")
    # 4) build the slot video (respects queue overrides + tracker; extra flags forwarded e.g. --force)
    r = run([sys.executable, str(ROOT / "make_video.py"), "--auto", "--slot", slot, *passthrough], timeout=600)
    if r is not None:
        sys.stdout.write(r.stdout or "")
        sys.stderr.write(r.stderr or "")
        return r.returncode
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
