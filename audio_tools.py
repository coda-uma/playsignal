#!/usr/bin/env python3
"""PlaySignal audio library manager: music + SFX provenance, credits, Freesound backup.

Default library root: ~/Videos/playsignal (override with PLAYSIGNAL_AUDIO_DIR)
  music/tracks/          music files (YouTube Audio Library main source)
  sfx/                   sound effects, filenames prefixed by role: whoosh_*, tap_*, chime_*, click_*
  audio-library.json     provenance + license + attribution for every registered file
  AUDIO_CREDITS.md       human-readable credits generated from the manifest

Usage:
  py audio_tools.py list
  py audio_tools.py credits
  py audio_tools.py add --kind music --file "C:/Downloads/track.mp3" --title "Track" --artist "Artist" \
      --source youtube-audio-library --license "YouTube Audio Library (attribution not required)"
  py audio_tools.py add --kind sfx --role whoosh --file "C:/Downloads/whoosh.mp3" --title "Soft Whoosh" \
      --artist "Creator" --source youtube-audio-library --license "YouTube Audio Library"
  py audio_tools.py add --kind sfx --role chime --file ... --source freesound --license "CC0 1.0" \
      --source-url "https://freesound.org/s/1234/" --attribution '"Chime" by user (CC0)'
  py audio_tools.py freesound --query "soft whoosh" --role whoosh --license CC0 --max 3
  py audio_tools.py freesound --query "soft whoosh" --license CC0 --search-only      # preview candidates
  py audio_tools.py freesound --ids 12345,67890 --role whoosh --license CC0          # download picks
  py audio_tools.py sync                                                             # register existing tracks

Freesound notes:
  * Set FREESOUND_API_KEY in the environment (never commit it). Get one at freesound.org/apiv2/apply.
  * Only CC0 and CC BY results are accepted; Attribution NonCommercial is rejected.
  * The helper downloads high-quality preview files (no OAuth needed). Original-quality
    downloads require OAuth on freesound.org.
  * Freesound's free API license is for non-commercial use; commercial API use needs an
    agreement with Freesound (UPF). Manual downloads from freesound.org + `add` work too.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

AUDIO_DIR = Path(os.environ.get("PLAYSIGNAL_AUDIO_DIR") or (Path.home() / "Videos" / "playsignal"))
MUSIC_DIR = AUDIO_DIR / "music" / "tracks"
SFX_DIR = AUDIO_DIR / "sfx"
MANIFEST = AUDIO_DIR / "audio-library.json"
CREDITS = AUDIO_DIR / "AUDIO_CREDITS.md"
AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".aac", ".flac"}
ROLES = ("whoosh", "tap", "chime", "click")


def load_manifest() -> dict:
    try:
        raw = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {"music": dict(raw.get("music") or {}), "sfx": dict(raw.get("sfx") or {})}
    except Exception:
        pass
    return {"music": {}, "sfx": {}}


def save_manifest(data: dict) -> None:
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    out = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    tmp = MANIFEST.with_suffix(".json.tmp")
    tmp.write_text(out, encoding="utf-8", newline="\n")
    check = json.loads(tmp.read_text(encoding="utf-8"))
    if not isinstance(check, dict) or "music" not in check or "sfx" not in check:
        raise RuntimeError("manifest validation failed")
    if MANIFEST.exists():
        # keep a fallback copy; if the old manifest is unreadable, preserve it stamped
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        try:
            json.loads(MANIFEST.read_text(encoding="utf-8"))
            backup = MANIFEST.with_name(MANIFEST.name + ".bak")
        except Exception:
            backup = MANIFEST.with_name(f"{MANIFEST.name}.corrupt-{stamp}")
        try:
            if not backup.exists() or backup.read_bytes() != MANIFEST.read_bytes():
                shutil.copy2(MANIFEST, backup)
        except OSError:
            pass
    tmp.replace(MANIFEST)
    write_credits(data)


def safe_name(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", str(text or "").strip()).strip("_") or "audio"


def clean_filename(text: str) -> str:
    """Keep spaces readable for library files, drop path/unsafe characters."""
    base = Path(str(text or "").strip()).name
    return re.sub(r"[^A-Za-z0-9._ #@-]+", "_", base).strip(" ._") or "audio"


def credit_line(name: str, meta: dict) -> str:
    attribution = str(meta.get("attribution") or "").strip()
    if attribution:
        return attribution
    parts = [str(meta.get("title") or name)]
    if meta.get("artist"):
        parts.append(f"by {meta['artist']}")
    tail = " / ".join(str(x) for x in (meta.get("source"), meta.get("license")) if x)
    if meta.get("source_url"):
        tail += f" {meta['source_url']}" if tail else str(meta["source_url"])
    return f"{' '.join(parts)}" + (f" ({tail})" if tail else "")


def write_credits(data: dict | None = None) -> None:
    data = data or load_manifest()
    lines = ["# PlaySignal audio credits", "", "_Generated by audio_tools.py. Keep with the library; paste required credits into video descriptions._", ""]
    for kind, title in (("music", "Music"), ("sfx", "Sound effects")):
        lines += [f"## {title}", ""]
        entries = data.get(kind) or {}
        if not entries:
            lines.append("- none registered yet")
        for name, meta in sorted(entries.items()):
            lic = str(meta.get("license") or "license not recorded")
            lines.append(f"- **{name}**: {credit_line(name, meta)} [{lic}]")
        lines.append("")
    AUDIO_DIR.mkdir(parents=True, exist_ok=True)
    CREDITS.write_text("\n".join(lines), encoding="utf-8")


def add_entry(kind: str, src: Path, meta: dict, role: str = "", name: str = "") -> Path:
    if kind not in ("music", "sfx"):
        raise ValueError("kind must be music or sfx")
    if not src.exists() or not src.is_file() or src.stat().st_size < 64:
        raise ValueError(f"audio file missing or too small: {src.name}")
    if src.suffix.lower() not in AUDIO_EXTS:
        raise ValueError(f"unsupported audio extension: {src.suffix}")
    dest_dir = MUSIC_DIR if kind == "music" else SFX_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    if name:
        fname = clean_filename(name)
        if not Path(fname).suffix:
            fname += src.suffix.lower()
    else:
        fname = clean_filename(src.name)
    if kind == "sfx":
        role = safe_name(role or meta.get("role") or "sfx")
        if not fname.lower().startswith(role.lower() + "_") and not fname.lower().startswith(role.lower() + "."):
            fname = f"{role}_{fname}"
        meta = {**meta, "role": role}
    dest = dest_dir / fname
    if dest.exists() and dest.resolve() != src.resolve():
        if dest.read_bytes() != src.read_bytes():
            stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = dest.with_name(dest.stem + f".bak-{stamp}" + dest.suffix)
            shutil.copy2(dest, backup)
    if dest.resolve() != src.resolve():
        shutil.copy2(src, dest)
    meta = {k: meta[k] for k in ("title", "artist", "source", "license", "license_url", "source_url", "attribution", "role") if meta.get(k)}
    meta["addedAt"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data = load_manifest()
    data[kind][dest.name] = meta
    save_manifest(data)
    print(f"[add] {kind}: {dest.name} -> {dest}")
    print(f"[add] credit: {credit_line(dest.name, meta)}")
    return dest


def cmd_add(args) -> int:
    meta = {
        "title": args.title or Path(args.file).stem, "artist": args.artist, "source": args.source,
        "license": args.license, "license_url": args.license_url, "source_url": args.source_url,
        "attribution": args.attribution,
    }
    try:
        add_entry(args.kind, Path(args.file), meta, role=args.role, name=args.name)
    except Exception as exc:
        print(f"[add] failed ({type(exc).__name__}: {exc})")
        return 1
    return 0


def cmd_list(_args) -> int:
    data = load_manifest()
    for kind, folder in (("music", MUSIC_DIR), ("sfx", SFX_DIR)):
        print(f"{kind.upper()} ({folder})")
        entries = data.get(kind) or {}
        if not entries:
            print("  (none registered)")
        for name, meta in sorted(entries.items()):
            exists = "ok" if (folder / name).exists() else "MISSING FILE"
            print(f"  - {name} [{exists}] | {meta.get('source') or '?'} | {meta.get('license') or 'license ?'} | {credit_line(name, meta)}")
        if folder.exists():
            unregistered = sorted(p.name for p in folder.iterdir() if p.is_file() and p.suffix.lower() in AUDIO_EXTS and p.name not in entries)
            if unregistered:
                print("  unregistered files: " + ", ".join(unregistered))
    return 0


def cmd_credits(_args) -> int:
    write_credits()
    print(f"[credits] wrote {CREDITS}")
    return 0


# ------------------------------------------------------------------ Freesound ---
FREESOUND_LICENSES = {
    "CC0": ("Creative Commons 0", "CC0 1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
    "CC-BY": ("Attribution", "CC BY 4.0", "https://creativecommons.org/licenses/by/4.0/"),
}


def _http_json(url: str, timeout: float = 15.0) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": "PlaySignalAudioTools/1.0", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if getattr(resp, "status", 200) != 200:
            raise ValueError("unexpected status")
        if "json" not in (resp.headers.get_content_type() or "").lower():
            raise ValueError("unexpected content type")
        return json.loads(resp.read(2_000_000).decode("utf-8", errors="replace"))


def _download(url: str, dest: Path, timeout: float = 15.0) -> None:
    req = urllib.request.Request(url, headers={"User-Agent": "PlaySignalAudioTools/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if getattr(resp, "status", 200) != 200:
            raise ValueError("unexpected status")
        ctype = (resp.headers.get_content_type() or "").lower()
        if not (ctype.startswith("audio/") or ctype in ("application/octet-stream", "binary/octet-stream")):
            raise ValueError("unexpected content type")
        raw = resp.read(6_000_000)
    if len(raw) < 1024:
        raise ValueError("empty audio")
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(raw)
    tmp.replace(dest)


FS_FIELDS = "id,name,username,license,duration,previews"


def _print_candidate(item: dict) -> None:
    sid = str(item.get("id"))
    print(f"  [{sid}] {float(item.get('duration') or 0):5.2f}s | {item.get('name') or '?'} | "
          f"by {item.get('username') or '?'} | {item.get('license')} | https://freesound.org/s/{sid}/")


def _save_freesound_sound(item: dict, role: str, lic_key: str, label: str, license_url: str, api_license: str) -> bool:
    if str(item.get("license") or "") != api_license:
        print(f"[freesound] skip {item.get('id')}: license is {item.get('license')!r}, not {api_license!r}")
        return False
    previews = item.get("previews") if isinstance(item.get("previews"), dict) else {}
    preview_url = previews.get("preview-hq-mp3") or previews.get("preview-hq-ogg") or ""
    if not str(preview_url).startswith("http"):
        print(f"[freesound] skip {item.get('id')}: no preview url")
        return False
    ext = ".mp3" if str(preview_url).lower().split("?")[0].endswith(".mp3") else ".ogg"
    sound_id = str(item["id"])
    title = str(item.get("name") or "sound")
    # role prefix must come first so make_video.pick_sfx() finds it
    fname = safe_name(f"{role}_fs{sound_id}_{title}")[:60].rstrip("_") + ext
    dest = SFX_DIR / fname
    if not dest.exists() or dest.stat().st_size < 1024:
        try:
            _download(str(preview_url), dest)
        except Exception as exc:
            print(f"[freesound] skip {sound_id} ({type(exc).__name__})")
            return False
    attribution = ""
    if lic_key == "CC-BY":
        attribution = (f'"{title}" by {item.get("username") or "Freesound user"} '
                       f'(https://freesound.org/s/{sound_id}/) licensed under CC BY 4.0; edited/mixed into video.')
    meta = {
        "title": title, "artist": str(item.get("username") or ""),
        "source": "freesound", "license": label, "license_url": license_url,
        "source_url": f"https://freesound.org/s/{sound_id}/", "attribution": attribution,
    }
    data = load_manifest()
    prev = data["sfx"].get(dest.name) or {}
    meta["addedAt"] = prev.get("addedAt") or dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["sfx"][dest.name] = {**meta, "role": role}
    save_manifest(data)
    print(f"[freesound] + {dest.name} ({float(item.get('duration') or 0):.2f}s) {lic_key} by {item.get('username')}")
    return True


def cmd_freesound(args) -> int:
    token = (os.environ.get("FREESOUND_API_KEY") or "").strip()
    if not token:
        print("[freesound] FREESOUND_API_KEY is not set. Add it to the environment or download sounds manually from freesound.org and use `audio_tools.py add`.")
        return 1
    if args.license not in FREESOUND_LICENSES:
        print("[freesound] --license must be CC0 or CC-BY (CC-BY-NC is not allowed for monetized content)")
        return 1
    api_license, label, license_url = FREESOUND_LICENSES[args.license]
    items: list[dict] = []
    if args.ids:
        for sid in [x.strip() for x in args.ids.split(",") if x.strip()]:
            if not sid.isdigit():
                print(f"[freesound] skip invalid id {sid!r}")
                continue
            url = "https://freesound.org/apiv2/sounds/" + sid + "/?" + urllib.parse.urlencode({"token": token, "fields": FS_FIELDS})
            try:
                payload = _http_json(url)
            except urllib.error.HTTPError as exc:
                print(f"[freesound] lookup {sid} failed: HTTP {exc.code}")
                continue
            except Exception as exc:
                print(f"[freesound] lookup {sid} failed ({type(exc).__name__})")
                continue
            if isinstance(payload, dict) and payload.get("id"):
                items.append(payload)
    else:
        if not args.query:
            print("[freesound] give --query or --ids")
            return 1
        page_size = max(1, min(15, args.max or 3))
        params = {
            "query": args.query, "token": token, "sort": "score", "page_size": page_size,
            "fields": FS_FIELDS + ",url",
            "filter": f'license:"{api_license}" duration:[{args.min_duration} TO {args.max_duration}]',
        }
        url = "https://freesound.org/apiv2/search/?" + urllib.parse.urlencode(params)
        try:
            payload = _http_json(url)
        except urllib.error.HTTPError as exc:
            print(f"[freesound] search failed: HTTP {exc.code}")
            return 1
        except Exception as exc:
            print(f"[freesound] search failed ({type(exc).__name__}); check connectivity or API key")
            return 1
        results = payload.get("results") if isinstance(payload, dict) else None
        if not isinstance(results, list) or not results:
            print("[freesound] no results for that query/filter")
            return 1
        items = [r for r in results if isinstance(r, dict) and r.get("id")]
    if not items:
        print("[freesound] no usable sounds from that request")
        return 1
    if args.search_only:
        print(f"[freesound] candidates ({args.license}, {len(items)} shown):")
        for item in items:
            _print_candidate(item)
        print(f"[freesound] pick ids and download: py audio_tools.py freesound --ids <id,id> --role {args.role} --license {args.license}")
        return 0
    SFX_DIR.mkdir(parents=True, exist_ok=True)
    limit = args.max if args.max is not None else (len(items) if args.ids else 3)
    added = 0
    for item in items:
        if added >= limit:
            break
        if _save_freesound_sound(item, args.role, args.license, label, license_url, api_license):
            added += 1
    print(f"[freesound] added {added} sound(s) under {SFX_DIR}")
    if args.license == "CC-BY" and added:
        print("[freesound] CC-BY selected: keep the generated credit in your video description.")
    return 0 if added else 1


def cmd_sync(_args) -> int:
    """Register files already sitting in the library using tools/auto_music.py's CC0 track list."""
    tools = Path(__file__).resolve().parent / "tools"
    library: list = []
    try:
        if str(tools) not in sys.path:
            sys.path.insert(0, str(tools))
        import auto_music  # type: ignore
        library = list(getattr(auto_music, "LIBRARY", []) or [])
    except Exception as exc:
        print(f"[sync] could not read tools/auto_music.py ({type(exc).__name__}); skipping track metadata")
    added = 0
    for entry in library:
        if not isinstance(entry, dict):
            continue
        fname = Path(str(entry.get("file") or "")).name
        src = MUSIC_DIR / fname
        if not fname or not src.exists():
            continue
        if fname in load_manifest()["music"]:
            continue
        meta = {
            "title": str(entry.get("title") or src.stem),
            "source": "opengameart",
            "license": "CC0 1.0",
            "license_url": "https://creativecommons.org/publicdomain/zero/1.0/",
            "source_url": str(entry.get("source") or ""),
        }
        add_entry("music", src, meta)
        added += 1
    print(f"[sync] registered {added} new track(s)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Manage PlaySignal music/SFX library and credits.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_add = sub.add_parser("add", help="copy an audio file into the library and record its license")
    p_add.add_argument("--kind", choices=("music", "sfx"), required=True)
    p_add.add_argument("--file", required=True)
    p_add.add_argument("--role", default="", help="SFX role: whoosh, tap, chime, click (prefixes filename)")
    p_add.add_argument("--name", default="", help="output filename override")
    p_add.add_argument("--title", default="")
    p_add.add_argument("--artist", default="")
    p_add.add_argument("--source", default="local", help="youtube-audio-library, freesound, or local")
    p_add.add_argument("--license", default="", help="license name as shown by the source")
    p_add.add_argument("--license-url", default="")
    p_add.add_argument("--source-url", default="")
    p_add.add_argument("--attribution", default="", help="exact credit text to show (required for CC-BY)")
    p_add.set_defaults(func=cmd_add)

    sub.add_parser("list", help="show registered + unregistered audio files").set_defaults(func=cmd_list)
    sub.add_parser("credits", help="regenerate AUDIO_CREDITS.md").set_defaults(func=cmd_credits)

    p_fs = sub.add_parser("freesound", help="search Freesound for CC0/CC-BY SFX and save to sfx/")
    p_fs.add_argument("--query", default="")
    p_fs.add_argument("--ids", default="", help="comma-separated Freesound sound ids to download (from --search-only)")
    p_fs.add_argument("--role", default="tap", choices=ROLES)
    p_fs.add_argument("--license", default="CC0", choices=("CC0", "CC-BY"))
    p_fs.add_argument("--max", type=int, default=None, help="max results to list/download (default 3 for search, all for --ids)")
    p_fs.add_argument("--min-duration", type=float, default=0.05)
    p_fs.add_argument("--max-duration", type=float, default=3.0)
    p_fs.add_argument("--search-only", action="store_true", help="list candidates without downloading")
    p_fs.set_defaults(func=cmd_freesound)

    sub.add_parser("sync", help="register library files already on disk (CC0 tracks from tools/auto_music.py)").set_defaults(func=cmd_sync)

    args = ap.parse_args()
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
