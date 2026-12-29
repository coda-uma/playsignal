#!/usr/bin/env python3
"""PlaySignal auto-music: pick a matching CC0 track and mix it under the voiceover.

No attribution is required for any track in the library (all CC0 / public domain,
sourced from OpenGameArt.org). Music is ducked under speech with ffmpeg
sidechaincompress and the final mix is normalized to -14 LUFS / -1.5 dBTP.

Usage:
    py -3.12 auto_music.py VIDEO.mp4 [--mood hype|epic|tech|chill|mystery|playful]
        [--category steam_deals|free_games|streaming|tv|movie|patch_notes|dlc]
        [--hint "Marathon sci-fi shooter"] [--track "name or file"]
        [--out OUT.mp4] [--level-db -4.5] [--no-duck] [--force]
        [--credit-file post-kit.txt] [--dry-run] [--list]

Default output: <video-stem>-music.mp4 next to the input video (the input is
never modified). The input video stream is copied (no re-encode); only the
audio is rebuilt. Tracks are cached in %TEMP%/opencode/playsignal/music/tracks
(override with env PLAYSIGNAL_MUSIC_DIR) and downloaded on first use with a
guarded 15s timeout.

From another build script:
    import sys, os
    sys.path.insert(0, os.path.expanduser('~/playsignal/tools'))
    from auto_music import add_music
    add_music(video_path, category='steam_deals', hint='Red Dead Redemption deal')
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# CC0 track library (OpenGameArt.org). license == "CC0": no credit required.
# ---------------------------------------------------------------------------
OGA = "https://opengameart.org/sites/default/files/"
LIBRARY = [
    # --- energetic / deals / free games -----------------------------------
    {"file": "DST-TowerDefenseTheme_1.mp3", "title": "Tower Defense Theme", "moods": ["hype", "tech", "playful"], "license": "CC0", "source": "https://opengameart.org/content/tower-defense-theme"},
    {"file": "level1.mp3", "title": "5 Chiptunes (Action) - Level 1", "moods": ["hype", "playful"], "license": "CC0", "source": "https://opengameart.org/content/5-chiptunes-action"},
    {"file": "level3.mp3", "title": "5 Chiptunes (Action) - Level 3", "moods": ["hype", "playful"], "license": "CC0", "source": "https://opengameart.org/content/5-chiptunes-action"},
    {"file": "Superhero_fullmix_0.ogg", "title": "Adventure Theme (Superhero full mix)", "moods": ["hype", "playful", "epic"], "license": "CC0", "source": "https://opengameart.org/content/adventure-theme"},
    {"file": "fight.ogg", "title": "Fast Fight / Battle Music", "moods": ["hype"], "license": "CC0", "source": "https://opengameart.org/content/fast-fight-battle-music"},
    # --- epic / cinematic / battle ----------------------------------------
    {"file": "CleytonRX - Battle RPG Theme_1.mp3", "title": "Boss Battle Theme", "moods": ["epic", "hype"], "license": "CC0", "source": "https://opengameart.org/content/boss-battle-theme"},
    {"file": "prepare_your_swords.mp3", "title": "Prepare Your Swords", "moods": ["epic"], "license": "CC0", "source": "https://opengameart.org/content/prepare-your-swords"},
    {"file": "the_field_of_dreams.mp3", "title": "The Field Of Dreams", "moods": ["epic", "chill"], "license": "CC0", "source": "https://opengameart.org/content/the-field-of-dreams"},
    {"file": "boss_battle_#2_metal_preview.mp3", "title": "Boss Battle #2 (Symphonic Metal)", "moods": ["epic", "hype"], "license": "CC0", "source": "https://opengameart.org/content/boss-battle-2-symphonic-metal"},
    {"file": "battleThemeA_0.mp3", "title": "Battle Theme A", "moods": ["epic"], "license": "CC0", "source": "https://opengameart.org/content/battle-theme-a"},
    {"file": "Eye of the Storm.mp3", "title": "Eye of the Storm", "moods": ["epic", "mystery"], "license": "CC0", "source": "https://opengameart.org/content/eye-of-the-storm"},
    # --- tech / sci-fi / cyber --------------------------------------------
    {"file": "Cyberpunk Moonlight Sonata v2.mp3", "title": "Cyberpunk Moonlight Sonata", "moods": ["tech", "mystery"], "license": "CC0", "source": "https://opengameart.org/content/cyberpunk-moonlight-sonata"},
    {"file": "MyVeryOwnDeadShip.ogg", "title": "Background Space Track", "moods": ["tech", "mystery"], "license": "CC0", "source": "https://opengameart.org/content/background-space-track"},
    {"file": "OutThere.ogg", "title": "Space Music: Out There", "moods": ["tech", "chill"], "license": "CC0", "source": "https://opengameart.org/content/space-music-out-there"},
    {"file": "GalacticTemple.ogg", "title": "Galactic Temple", "moods": ["tech", "mystery"], "license": "CC0", "source": "https://opengameart.org/content/galactic-temple"},
    {"file": "S31-Night Prowler.ogg", "title": "Night Prowler", "moods": ["tech", "mystery", "hype"], "license": "CC0", "source": "https://opengameart.org/content/night-prowler"},
    # --- chill / streaming / comedy ---------------------------------------
    {"file": "ChillLofiR.mp3", "title": "Chill Lofi Inspired", "moods": ["chill"], "license": "CC0", "source": "https://opengameart.org/content/chill-lofi-inspired"},
    {"file": "8bit Bossa.mp3", "title": "Bossa Nova (8-bit)", "moods": ["chill", "playful"], "license": "CC0", "source": "https://opengameart.org/content/bossa-nova"},
    {"file": "montage-music-20130526@200928.ogg", "title": "Free Music Pack (Montage)", "moods": ["chill", "playful", "epic"], "license": "CC0", "source": "https://opengameart.org/content/free-music-pack"},
    # --- playful / seasonal ------------------------------------------------
    {"file": "Christmas synths.mp3", "title": "Happy Synths Loop (slight Christmas feeling)", "moods": ["playful", "chill"], "license": "CC0", "source": "https://opengameart.org/content/happy-synths-loop-with-slight-christmas-feeling"},
    {"file": "07 Snowfall_1.ogg", "title": "Snowfall", "moods": ["chill", "mystery"], "license": "CC0", "source": "https://opengameart.org/content/snowfall"},
    # --- mystery / dark / ambient -----------------------------------------
    {"file": "Insistent.ogg", "title": "Insistent (background loop)", "moods": ["mystery"], "license": "CC0", "source": "https://opengameart.org/content/insistent-background-loop"},
]

MOODS = ["hype", "epic", "tech", "chill", "mystery", "playful"]

CATEGORY_MOODS = {
    "steam_deals": "hype", "steam-deals": "hype", "deals": "hype", "deal": "hype",
    "free_games": "hype", "free-games": "hype", "free": "hype",
    "streaming": "chill", "streaming_picks": "chill", "tv": "playful", "series": "chill",
    "movie": "epic", "movies": "epic", "film": "epic",
    "patch_notes": "mystery", "patch-notes": "mystery", "patch": "mystery", "dlc": "mystery",
    "update": "mystery", "news": "mystery",
}

# keyword -> mood votes (checked against category + hint + video filename)
HINT_KEYWORDS = {
    "tech": ["space", "sci-fi", "scifi", "cyber", "cyberpunk", "shooter", "mech", "armored core",
             "marathon", "halo", "destiny", "galaxy", "galactic", "robot", "neon", "tech",
             "futuristic", "tau ceti", "bio-cybernetic", "apex", "fps", "spaceship", "starship"],
    "epic": ["rpg", "sword", "fantasy", "boss", "battle", "war", "dragon", "kingdom", "crusader",
             "elden", "souls", "movie", "film", "rocky", "epic", "orchestral", "symphonic",
             "fromsoftware", "fire emblem", "expansion", "dlc"],
    "mystery": ["mystery", "horror", "creepy", "dark", "patch", "update", "leak", "rumor",
                "investigation", "murder", "silent hill", "resident evil", "witch", "vampire",
                "silk", "ai", "controversy", "ban", "anti-cheat", "cheat", "only murders"],
    "playful": ["kids", "animated", "family", "christmas", "holiday", "cute", "funny", "comedy",
                "party", "mario", "pokemon", "fall guys", "spidey", "ted", "spongebob", "cartoon"],
    "chill": ["lofi", "bossa", "chill", "relax", "cozy", "stream", "series", "season", "episode",
              "anime", "documentary", "indie", "peacock", "hulu", "netflix", "disney"],
    "hype": ["deal", "sale", "free", "discount", "% off", "roundup", "drop", "steam", "epic",
             "gta", "red dead", "fortnite", "call of duty", "limited time", "ends tomorrow",
             "half off", "hundred percent off"],
}


# ---------------------------------------------------------------------------
# paths / helpers
# ---------------------------------------------------------------------------
def music_dir() -> Path:
    env = os.environ.get("PLAYSIGNAL_MUSIC_DIR")
    base = Path(env) if env else Path(tempfile.gettempdir()) / "opencode" / "playsignal" / "music"
    (base / "tracks").mkdir(parents=True, exist_ok=True)
    return base


def run(cmd, timeout=600, cwd=None):
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, cwd=cwd)


def probe_duration(path: Path) -> float:
    r = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)], timeout=30)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0


def has_audio(path: Path) -> bool:
    r = run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index",
             "-of", "csv=p=0", str(path)], timeout=30)
    return bool(r.stdout.strip())


def validate_media(path: Path) -> bool:
    if not path.exists() or path.stat().st_size < 1024:
        return False
    return probe_duration(path) > 0.5


def download_track(entry: dict, timeout: int = 15) -> Path | None:
    """Guarded download of one CC0 track into the cache. Never raises."""
    dest = music_dir() / "tracks" / entry["file"]
    if validate_media(dest):
        return dest
    url = OGA + urllib.request.quote(entry["file"])
    tmp = dest.with_suffix(dest.suffix + ".part")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (PlaySignal auto-music)"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                print(f"[auto_music] download failed ({resp.status}) for {entry['title']}; skipping")
                return None
            with open(tmp, "wb") as fh:
                while True:
                    chunk = resp.read(65536)
                    if not chunk:
                        break
                    fh.write(chunk)
        if not validate_media(tmp):
            print(f"[auto_music] downloaded file invalid for {entry['title']}; skipping")
            tmp.unlink(missing_ok=True)
            return None
        os.replace(tmp, dest)
        return dest
    except Exception as exc:  # network, timeout, malformed response -> safe fallback
        print(f"[auto_music] download error ({type(exc).__name__}) for {entry['title']}; trying next track")
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        return None


def load_usage() -> dict:
    p = music_dir() / "usage.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def save_usage(data: dict) -> None:
    p = music_dir() / "usage.json"
    try:
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, p)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# mood matching
# ---------------------------------------------------------------------------
def guess_mood(video: Path, category: str | None = None, hint: str = "") -> str:
    text = " ".join([category or "", hint or "", video.stem]).lower()
    scores = {m: 0.0 for m in MOODS}
    cat = (category or "").strip().lower().replace(" ", "_")
    if cat in CATEGORY_MOODS:
        scores[CATEGORY_MOODS[cat]] += 2.0
    for mood, words in HINT_KEYWORDS.items():
        for w in words:
            if w in text:
                scores[mood] += 1.0
    best = max(MOODS, key=lambda m: (scores[m], -MOODS.index(m)))
    if scores[best] <= 0:
        return CATEGORY_MOODS.get(cat, "hype")
    return best


def pick_track(mood: str, seed: str = "") -> dict | None:
    usage = load_usage()
    candidates = [t for t in LIBRARY if mood in t["moods"] and t.get("license") == "CC0"]
    if not candidates:
        candidates = [t for t in LIBRARY if t.get("license") == "CC0"]
    digest = hashlib.md5(seed.encode("utf-8", "ignore")).hexdigest()
    candidates.sort(key=lambda t: (usage.get(t["file"], ""), hashlib.md5((digest + t["file"]).encode()).hexdigest()))
    return candidates[0] if candidates else None


# ---------------------------------------------------------------------------
# mixing
# ---------------------------------------------------------------------------
def build_filter(total: float, level_db: float, duck: bool, fade_in: float = 0.5, fade_out: float = 1.4,
                 vo_present: bool = True) -> str:
    fo_start = max(0.0, total - fade_out)
    music_chain = (
        f"[1:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
        f"atrim=0:{total},asetpts=PTS-STARTPTS,"
        f"loudnorm=I=-18:TP=-2:LRA=11,aresample=48000,"
        f"volume={level_db}dB,"
        f"afade=t=in:st=0:d={fade_in},afade=t=out:st={fo_start}:d={fade_out}[m]"
    )
    if not vo_present:
        return (
            f"{music_chain};"
            f"[m]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,alimiter=limit=0.89[a]"
        )
    vo_chain = "[0:a:0]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,asplit=2[vo][key]"
    if duck:
        duck_chain = "[m][key]sidechaincompress=threshold=0.03:ratio=5:attack=25:release=400:makeup=1[duck]"
    else:
        duck_chain = "[m]anull[duck]"
    mix_chain = (
        "[vo][duck]amix=inputs=2:normalize=0:duration=first,"
        "loudnorm=I=-14:TP=-1.5:LRA=11,aresample=48000,alimiter=limit=0.89[a]"
    )
    return ";".join([vo_chain, music_chain, duck_chain, mix_chain])


def add_music(video_path, category: str | None = None, hint: str = "", mood: str | None = None,
              track: str | None = None, out_path: str | None = None, level_db: float = -4.5,
              duck: bool = True, force: bool = False, credit_file: str | None = None,
              dry_run: bool = False, quiet: bool = False) -> dict:
    video = Path(video_path).expanduser().resolve()
    if not video.exists():
        raise FileNotFoundError(video)
    if not validate_media(video):
        raise ValueError(f"Unreadable input video: {video}")
    mood_used = (mood or "").strip().lower() or guess_mood(video, category, hint)

    # track selection: explicit --track (title/file substring) else mood match
    chosen, track_path = None, None
    if track:
        needle = track.strip().lower()
        matches = [t for t in LIBRARY if needle in t["file"].lower() or needle in t["title"].lower()]
        if not matches:
            raise ValueError(f"No library track matches {track!r}")
        for cand in matches:
            p = download_track(cand)
            if p:
                chosen, track_path = cand, p
                break
    else:
        ordered, tried = [], set()
        remaining = list(LIBRARY)
        while remaining:
            cand = pick_track(mood_used, seed=video.stem + "|" + str(len(tried)))
            if cand is None or cand["file"] in tried:
                break
            tried.add(cand["file"])
            ordered.append(cand)
            remaining = [t for t in remaining if t["file"] != cand["file"]]
            # after the first pick, rotate through remaining candidates of same mood
            if len(ordered) == 1:
                usage = load_usage()
                others = [t for t in LIBRARY if mood_used in t["moods"] and t["file"] != cand["file"]]
                others.sort(key=lambda t: (usage.get(t["file"], ""), hashlib.md5((video.stem + t["file"]).encode()).hexdigest()))
                ordered.extend(others)
        for cand in ordered:
            p = download_track(cand)
            if p:
                chosen, track_path = cand, p
                break
    if not chosen or not track_path:
        raise RuntimeError("No music track available (all downloads failed). Try again later.")

    total = round(probe_duration(video), 3)
    out = Path(out_path).expanduser().resolve() if out_path else video.with_name(video.stem + "-music.mp4")
    if out == video:
        raise ValueError("Output path must differ from the input video.")
    if dry_run:
        return {"video": str(video), "track": chosen["title"], "track_file": chosen["file"], "mood": mood_used,
                "license": chosen["license"], "source": chosen["source"], "out": str(out), "dry_run": True}
    if out.exists() and not force:
        raise FileExistsError(f"Output exists (use --force to replace): {out}")

    vo_present = has_audio(video)
    filt = build_filter(total, level_db, duck, vo_present=vo_present)
    mdir = music_dir()
    mdir.mkdir(parents=True, exist_ok=True)
    filter_file = mdir / f"filter_{out.stem}.txt"
    filter_file.write_text(filt, encoding="utf-8")

    tmp_out = out.with_name(out.stem + ".tmp.mp4")
    if tmp_out.exists():
        tmp_out.unlink()
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(video),
        "-stream_loop", "-1", "-i", str(track_path),
        "-/filter_complex", str(filter_file),
        "-map", "0:v:0", "-map", "[a]",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k", "-ac", "2", "-ar", "48000",
        "-t", str(total), "-movflags", "+faststart", "-f", "mp4", str(tmp_out),
    ]
    try:
        r = run(cmd, timeout=900)
    except subprocess.TimeoutExpired:
        raise RuntimeError("ffmpeg timed out while mixing music")
    if r.returncode != 0 or not validate_media(tmp_out):
        tmp_out.unlink(missing_ok=True)
        raise RuntimeError("ffmpeg music mix failed: " + (r.stderr or "")[-800:])
    out_dur = probe_duration(tmp_out)
    if abs(out_dur - total) > 0.6:
        tmp_out.unlink(missing_ok=True)
        raise RuntimeError(f"Duration mismatch after mix ({out_dur:.2f}s vs {total:.2f}s)")
    if out.exists() and force:
        backup = out.with_name(out.stem + ".bak" + out.suffix)
        os.replace(out, backup)
    os.replace(tmp_out, out)

    usage = load_usage()
    usage[chosen["file"]] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    save_usage(usage)

    credit_line = f"Music: {chosen['title']} — CC0 / public domain (no attribution required)"
    if credit_file:
        cf = Path(credit_file).expanduser().resolve()
        try:
            existing = cf.read_text(encoding="utf-8") if cf.exists() else ""
            if credit_line not in existing:
                sep = "" if (not existing or existing.endswith("\n")) else "\n"
                with open(cf, "a", encoding="utf-8", newline="\n") as fh:
                    fh.write(sep + credit_line + "\n")
        except OSError as exc:
            print(f"[auto_music] could not update credit file ({type(exc).__name__})")
    if not quiet:
        print(f"[auto_music] {video.name} -> {out}")
        print(f"[auto_music] track: {chosen['title']} | mood: {mood_used} | license: {chosen['license']} (no credit required)")
        print(f"[auto_music] duration: {out_dur:.2f}s | duck: {'on' if (duck and vo_present) else 'off'} | music trim: {level_db} dB")
    return {"video": str(video), "out": str(out), "track": chosen["title"], "track_file": chosen["file"],
            "mood": mood_used, "license": chosen["license"], "source": chosen["source"],
            "duration": out_dur, "credit": credit_line}


def main(argv=None):
    ap = argparse.ArgumentParser(description="Auto-add matching CC0 music to a PlaySignal video.")
    ap.add_argument("videos", nargs="*", help="input video(s)")
    ap.add_argument("--mood", choices=MOODS, help="force a mood")
    ap.add_argument("--category", help="content category (steam_deals, free_games, streaming, movie, patch_notes, dlc...)")
    ap.add_argument("--hint", default="", help="title / keywords used to match the mood")
    ap.add_argument("--track", help="force a library track by title or filename substring")
    ap.add_argument("--out", help="output path (single input only)")
    ap.add_argument("--level-db", type=float, default=-4.5, help="music trim after -18 LUFS normalize (default -4.5)")
    ap.add_argument("--no-duck", action="store_true", help="disable sidechain ducking under the voiceover")
    ap.add_argument("--credit-file", help="append the no-attribution music note to this text file")
    ap.add_argument("--force", action="store_true", help="overwrite existing output (keeps .bak backup)")
    ap.add_argument("--dry-run", action="store_true", help="print the chosen track without mixing")
    ap.add_argument("--list", action="store_true", help="list library tracks and exit")
    args = ap.parse_args(argv)
    if args.list:
        for t in LIBRARY:
            print(f"{t['title']} | {t['license']} | moods: {','.join(t['moods'])} | {t['file']}")
        return 0
    if not args.videos:
        ap.error("provide at least one video path (or --list)")
    if args.out and len(args.videos) > 1:
        ap.error("--out only works with a single video")
    rc = 0
    for v in args.videos:
        try:
            res = add_music(v, category=args.category, hint=args.hint, mood=args.mood, track=args.track,
                            out_path=args.out, level_db=args.level_db, duck=not args.no_duck,
                            force=args.force, credit_file=args.credit_file, dry_run=args.dry_run)
            if args.dry_run:
                print(f"[auto_music] {Path(v).name}: mood={res['mood']} -> {res['track']} ({res['license']})")
        except Exception as exc:
            print(f"[auto_music] ERROR {Path(v).name}: {type(exc).__name__}: {exc}")
            rc = 1
    return rc


if __name__ == "__main__":
    sys.exit(main())
