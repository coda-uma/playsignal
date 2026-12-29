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
    if r is None:
        return 1
    sys.stdout.write(r.stdout or "")
    sys.stderr.write(r.stderr or "")
    rc = r.returncode
    # 5) publish anything freshly built to TikTok through the terminal poster (best effort).
    #    The uploader lives in the PlaySignal assets folder and never blocks a failed upload:
    #    if the browser/profile/sound step fails it logs the error and the next slot retries.
    if rc == 0:
        uploader = Path.home() / "Videos" / "playsignal" / "tiktok_auto.py"
        if uploader.is_file():
            up = run([sys.executable, str(uploader), "upload", "--max-age-hours", "12"], timeout=420)
            if up is not None:
                sys.stdout.write(up.stdout or "")
                sys.stderr.write(up.stderr or "")
            else:
                print("[daily] tiktok upload skipped (uploader timed out or could not start)")
        else:
            print("[daily] tiktok uploader not found; skipping upload")
    # 6) once a day after ANY successful slot build, refresh TikTok stats and format/layout scores
    #    (best effort). Previously gated on the morning slot succeeding, so one failed/busy morning
    #    left the score files blind (measuredPosts stayed 0). A failed pull never affects the build
    #    or upload result; old metrics/scores are kept and the next slot retries.
    if rc == 0:
        stats_script = Path.home() / "Videos" / "playsignal" / "video_stats.py"
        if stats_script.is_file():
            today_utc = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
            pulled_today = False
            try:
                metrics = json.loads((stats_script.parent / "video-metrics.json").read_text(encoding="utf-8"))
                pulled_today = str(metrics.get("updatedAt") or "")[:10] == today_utc
            except Exception:
                pulled_today = False
            if pulled_today:
                print("[daily] tiktok stats already pulled today; skipping")
            else:
                st = run([sys.executable, str(stats_script), "pull", "--limit", "12"], timeout=300)
                if st is not None:
                    sys.stdout.write(st.stdout or "")
                    sys.stderr.write(st.stderr or "")
                else:
                    print("[daily] tiktok stats pull skipped (timed out or could not start)")
    return rc


if __name__ == "__main__":
    raise SystemExit(main())
