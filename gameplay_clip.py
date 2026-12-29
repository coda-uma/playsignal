#!/usr/bin/env python3
"""Auto-source relevant footage for a PlaySignal video.

Games: search YouTube for gameplay/combat clips (chosen from the card's
description), download short candidate sections into a scratch pool, score
them for sustained on-screen motion, and cache the best clip. Trailers are
used for movie/TV cards instead of looking for nonexistent "gameplay".

The middle segment then cuts to the highest-motion moments from the cached
clip, so videos avoid random dialogue/car-ride shots. Every network step is
guarded and failures return None so a video build never breaks.
"""
from __future__ import annotations

import json
import math
import os
import random
import re
import shutil
import subprocess
from pathlib import Path

YTDLP = shutil.which("yt-dlp") or "yt-dlp"
FFMPEG = shutil.which("ffmpeg") or "ffmpeg"
FFPROBE = shutil.which("ffprobe") or "ffprobe"
SECTION_SECONDS = 72.0
MIN_CLIP_SECONDS = 18.0
CACHE_VERSION = 4
CANDIDATES_TO_TRY = 2
POOL_BUDGET_GB = 100
ANALYSIS_W, ANALYSIS_H = 160, 90
ANALYSIS_FPS = 2

TITLE_STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "of", "on", "or",
    "the", "to", "with", "i", "you", "can", "s",
}
ACTION_TERMS = (
    "combat", "action", "shooter", "open-world", "open world", "rpg",
    "boss", "fighting", "battle", "survival", "roguelike", "souls", "fps",
)
FOCUS_WORDS = (
    "combat", "boss", "fight", "action", "battle", "stealth kills",
    "police", "mantis", "smg", "warfare", "firefight",
)
# Titles that often contain driving, dialogue or padded longplay footage:
# rank them below focused combat/gameplay showcases when motion is similar.
PASSIVE_WORDS = (
    "free roam", "free-roam", "raw ", "1 hour", "walkthrough", "longplay",
    "full game", "part ", "no editing", "story", "movie",
)


def title_quality_factor(title: str) -> float:
    t = str(title or "").lower()
    focus = sum(1 for w in FOCUS_WORDS if w in t)
    passive = sum(1 for w in PASSIVE_WORDS if w in t)
    return max(0.45, (1.0 + 0.25 * focus) * max(0.45, 1.0 - 0.25 * passive))


def _run(cmd: list[str], timeout: int):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    except Exception:
        return None


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").lower().replace("'", "")).strip("-")[:40] or "game"


def probe_duration(path: Path) -> float:
    r = _run([FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", str(path)], 30)
    try:
        return float((r.stdout or "").strip().splitlines()[0]) if r is not None else 0.0
    except Exception:
        return 0.0


def title_tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", str(text or "").lower().replace("'", ""))
    return [w for w in words if w not in TITLE_STOPWORDS and (len(w) >= 2 or w.isdigit())]


def matches_title(title: str, candidate: str) -> bool:
    """Reject lookalikes (e.g. 'Pocky & Rocky' for 'I Play Rocky')."""
    required = title_tokens(title)
    if not required:
        return True
    have = set(re.findall(r"[a-z0-9]+", str(candidate or "").lower().replace("'", "")))
    return all(tok in have for tok in required)


def clean_title(title: str, card_id: str = "") -> str:
    base = re.split(r"\s*[·|]\s*", str(title or ""))[0].strip()
    return base or str(title or "").strip() or str(card_id or "game")


def query_plan(title: str, card_id: str, hint_text: str, category: str) -> list[dict]:
    """Pick search queries that match the card and narration topic."""
    base = clean_title(title, card_id)
    if str(category or "").lower() == "streaming" or str(card_id or "").startswith(("movie-", "tv-")):
        return [{"query": f"{base} official trailer", "mode": "trailer"}]
    text = f"{hint_text} {title}".lower()
    queries: list[dict] = []
    if any(term in text for term in ACTION_TERMS):
        queries.append({"query": f"{base} combat gameplay no commentary", "mode": "gameplay"})
        queries.append({"query": f"{base} action gameplay no commentary", "mode": "gameplay"})
    queries.append({"query": f"{base} gameplay no commentary", "mode": "gameplay"})
    seen: set[str] = set()
    out = []
    for q in queries:
        if q["query"].lower() not in seen:
            seen.add(q["query"].lower())
            out.append(q)
    return out


def search_candidates(title: str, limit: int = 8, query: str = "", mode: str = "gameplay") -> list[dict]:
    q = query or f"{title} gameplay no commentary"
    r = _run([YTDLP, "--no-warnings", "--flat-playlist", "--print", "%(id)s\t%(duration)s\t%(title)s", f"ytsearch{limit}:{q}"], 75)
    out: list[dict] = []
    if r is None:
        return out
    bad = ["shorts", "#shorts", "review", "reaction"]
    if mode != "trailer":
        bad += ["trailer", "teaser", "cutscene", "cinematic", "movie mode", "all cutscenes"]
    min_dur = 30.0 if mode == "trailer" else 90.0
    for line in (r.stdout or "").splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        vid, dur_s, name = parts[0].strip(), parts[1].strip(), "\t".join(parts[2:]).strip()
        try:
            dur = float(dur_s)
        except Exception:
            continue
        if dur < min_dur or not vid:
            continue
        t = name.lower()
        if any(b in t for b in bad):
            continue
        if not matches_title(title, name):
            continue
        out.append({"id": vid, "duration": dur, "title": name, "query": q, "mode": mode})

    def rank(c: dict):
        t = c["title"].lower()
        focus = sum(1 for w in FOCUS_WORDS if w in t)
        gameplay_terms = sum(1 for w in ("gameplay", "no commentary", "walkthrough", "longplay", "playthrough") if w in t)
        plan_bonus = 2 if ("combat" in q.lower() or mode == "trailer") else 0
        focused_len = 1 if 90 <= c["duration"] <= 2400 else 0
        return (2 * focus + 1.5 * gameplay_terms + plan_bonus + focused_len, -abs(c["duration"] - 600.0))

    out.sort(key=rank, reverse=True)
    return out


def collect_candidates(title: str, card_id: str, hint_text: str, category: str) -> list[dict]:
    clean = clean_title(title, card_id)
    seen: set[str] = set()
    pool: list[dict] = []
    for plan in query_plan(title, card_id, hint_text, category):
        for cand in search_candidates(clean, limit=8, query=plan["query"], mode=plan["mode"]):
            if cand["id"] in seen:
                continue
            seen.add(cand["id"])
            pool.append(cand)
    return pool


# ------------------------------------------------------------ motion scoring --
def _frame_motion(path: Path) -> tuple[list[float], list[float]]:
    """Return (motion diffs, mean brightness) for frames sampled at ANALYSIS_FPS."""
    try:
        r = subprocess.run(
            [FFMPEG, "-v", "error", "-i", str(path),
             "-vf", f"fps={ANALYSIS_FPS},scale={ANALYSIS_W}:{ANALYSIS_H},format=gray",
             "-f", "rawvideo", "-"],
            capture_output=True, timeout=90,
        )
        if r.returncode != 0:
            return [], []
        raw = r.stdout
    except Exception:
        return [], []
    frame_size = ANALYSIS_W * ANALYSIS_H
    frames = [raw[i:i + frame_size] for i in range(0, len(raw) - frame_size + 1, frame_size)]
    if len(frames) < 3:
        return [], []
    bright = [sum(fr) / frame_size for fr in frames]
    diffs = [0.0]
    for a, b in zip(frames, frames[1:]):
        diffs.append(sum(abs(x - y) for x, y in zip(a, b)) / frame_size)
    return diffs, bright


def pick_starts(clip_duration: float, mid: float, count: int = 4, path: Path | None = None) -> list[float]:
    """Pick the highest-motion non-overlapping shots; fall back to spread starts."""
    count = max(1, int(count))
    shot = max(0.6, float(mid) / count)
    if path is not None:
        diff, bright = _frame_motion(Path(path))
        dur = probe_duration(Path(path)) or clip_duration
        if diff and dur >= shot + 0.5:
            candidates: list[tuple[float, float]] = []
            t = 0.2
            while t + shot <= dur - 0.1:
                i0 = int(round(t * ANALYSIS_FPS))
                i1 = min(len(diff), int(math.ceil((t + shot) * ANALYSIS_FPS)) + 1)
                vals = [v for v in diff[max(1, i0 + 1):i1] if v >= 0]
                if vals:
                    ordered = sorted(vals)
                    core = ordered[1:-1] if len(ordered) >= 4 else ordered
                    motion = (sum(core) / len(core)) + 0.25 * (sum(vals) / len(vals))
                    b = bright[i0:i1]
                    if b and (sum(b) / len(b) < 14 or sum(b) / len(b) > 246):
                        motion *= 0.5
                    candidates.append((t, motion))
                t += 0.2
            if candidates:
                chosen: list[float] = []
                for min_gap in (max(shot * 1.05, 0.5), shot * 0.65, 0.0):
                    chosen = []
                    for start, _score in sorted(candidates, key=lambda x: x[1], reverse=True):
                        if all(abs(start - old) >= min_gap for old in chosen):
                            chosen.append(start)
                            if len(chosen) >= count:
                                break
                    if len(chosen) >= count:
                        break
                if chosen:
                    return sorted(round(min(max(0.0, c), max(0.0, dur - shot - 0.1)), 2) for c in chosen)
    # Fallback: spread random starts across the clip.
    latest = max(0.0, clip_duration - shot - 0.6)
    if latest <= 1.0:
        return [0.0] * count
    rng = random.SystemRandom()
    step = latest / count
    starts = []
    for i in range(count):
        lo = i * step
        hi = min(latest, lo + step * 0.85)
        starts.append(round(rng.uniform(lo, max(lo + 0.2, hi)), 2))
    return sorted(starts)


def _clip_quality(path: Path, mid: float, count: int) -> tuple[list[float], float]:
    starts = pick_starts(probe_duration(path), mid, count, path=path)
    diff, _bright = _frame_motion(path)
    if not diff or not starts:
        return starts, 0.0
    shot = max(0.6, mid / max(1, count))
    scores = []
    for t in starts:
        i0 = int(round(t * ANALYSIS_FPS))
        i1 = min(len(diff), int(math.ceil((t + shot) * ANALYSIS_FPS)) + 1)
        vals = diff[max(1, i0 + 1):i1]
        if vals:
            scores.append(sum(vals) / len(vals))
    return starts, (sum(scores) / len(scores) if scores else 0.0)


# --------------------------------------------------------------- pool --------
def _pool_dir(trailers_dir: Path) -> Path:
    pool = trailers_dir.parent / "gameplay_pool"
    pool.mkdir(parents=True, exist_ok=True)
    return pool


def _prune_pool(pool: Path) -> None:
    try:
        budget = POOL_BUDGET_GB * (1024 ** 3)
        files = sorted([p for p in pool.glob("*.mp4") if p.is_file()], key=lambda p: p.stat().st_mtime)
        total = sum(p.stat().st_size for p in files)
        for old in files:
            if total <= budget:
                break
            size = old.stat().st_size
            old.unlink(missing_ok=True)
            total -= size
    except Exception:
        pass


def _download_section(cand: dict, dest: Path) -> bool:
    dur = float(cand.get("duration") or 0)
    if cand.get("mode") == "trailer":
        seg_len = min(SECTION_SECONDS, max(18.0, dur * 0.5)) if dur else SECTION_SECONDS
        start = min(max(0.0, dur * 0.08), max(0.0, dur - seg_len - 1.0)) if dur else 0.0
    else:
        seg_len = min(SECTION_SECONDS, max(24.0, dur * 0.2))
        start = min(max(5.0, min(dur * 0.25, 900.0)), max(0.0, dur - seg_len - 2.0))
    tmp = dest
    cmd = [
        YTDLP, "--no-warnings", "--no-playlist", "--retries", "2", "--socket-timeout", "15",
        "-f", "bv*[height<=1080][ext=mp4]/bv*[height<=1080]/b[ext=mp4]/b",
        "--download-sections", f"*{start:.0f}-{start + seg_len:.0f}",
        "--force-keyframes-at-cuts", "-o", str(tmp),
        f"https://www.youtube.com/watch?v={cand['id']}",
    ]
    _run(cmd, timeout=260)
    return tmp.exists() and tmp.stat().st_size >= 50_000 and probe_duration(tmp) >= MIN_CLIP_SECONDS


def find_gameplay(title: str, card_id: str, mid: float, trailers_dir: Path, refresh: bool = False,
                  hint_text: str = "", category: str = "") -> dict | None:
    """Return {"path", "clip_starts", ...} or None. Never raises."""
    tmp_files: list[Path] = []
    try:
        trailers_dir = Path(trailers_dir)
        trailers_dir.mkdir(parents=True, exist_ok=True)
        slug = slugify(title) or slugify(card_id)
        path = trailers_dir / f"{slug}.mp4"
        meta_path = trailers_dir / f"{slug}.source.json"
        meta: dict = {}
        try:
            loaded = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                meta = loaded
        except Exception:
            meta = {}

        if not refresh and path.exists() and meta.get("version") == CACHE_VERSION:
            d = probe_duration(path)
            if d >= MIN_CLIP_SECONDS:
                starts = pick_starts(d, mid, path=path)
                return {"path": path, "clip_starts": starts, "cached": True,
                        "source": meta.get("title", ""), "query": meta.get("query", "")}

        candidates = collect_candidates(title, card_id, hint_text, category)
        pool = _pool_dir(trailers_dir)
        _prune_pool(pool)
        best = None
        for idx, cand in enumerate(candidates[:CANDIDATES_TO_TRY]):
            dest = pool / f".{slug}.{idx}.{cand['id']}.{os.getpid()}.part.mp4"
            tmp_files.append(dest)
            if not _download_section(cand, dest):
                continue
            starts, quality = _clip_quality(dest, mid, 4)
            if not starts:
                continue
            bonus = title_quality_factor(cand["title"])
            score = quality * bonus
            if best is None or score > best["score"]:
                if best is not None:
                    try:
                        best["tmp"].unlink(missing_ok=True)
                    except OSError:
                        pass
                best = {"cand": cand, "tmp": dest, "starts": starts, "score": score, "duration": probe_duration(dest)}

        if best is None:
            # Offline/search fallback: keep using an older valid cache if we have one.
            if path.exists() and probe_duration(path) >= MIN_CLIP_SECONDS:
                d = probe_duration(path)
                return {"path": path, "clip_starts": pick_starts(d, mid, path=path), "cached": True,
                        "stale": True, "source": meta.get("title", ""), "query": meta.get("query", "")}
            return None

        if path.exists():
            try:
                shutil.copy2(path, path.with_suffix(".mp4.bak"))
            except OSError:
                pass
        best["tmp"].replace(path)
        try:
            tmp_files.remove(best["tmp"])
        except ValueError:
            pass
        meta = {
            "version": CACHE_VERSION,
            "title": best["cand"]["title"],
            "id": best["cand"]["id"],
            "source": f"https://www.youtube.com/watch?v={best['cand']['id']}",
            "query": best["cand"].get("query", ""),
            "mode": best["cand"].get("mode", "gameplay"),
            "duration": best["duration"],
            "actionScore": round(best["score"], 3),
        }
        try:
            meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
        except OSError:
            pass
        return {"path": path, "clip_starts": best["starts"], "cached": False,
                "source": best["cand"]["title"], "query": best["cand"].get("query", "")}
    except Exception:
        return None
    finally:
        for tmp in tmp_files:
            try:
                if tmp.exists():
                    tmp.unlink()
            except OSError:
                pass
