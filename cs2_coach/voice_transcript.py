"""Eigene Calls aus Demos mit Voice (FACEIT) abschreiben - lokal mit faster-whisper.

Nur die Stimme des eigenen Spielers, nie Mitspieler oder Gegner. Laeuft im Sync vor
der KI-Nachbesprechung (report_ai bekommt die Calls als Fakten) und speichert je
Demo ``voice_transcripts/<demo>_<steamid>.json`` neben der Config.

Gemessen 2026-12-20 (Inferno, 35 min Match, 69 s eigene Sprache, 24-Kern-Server):
"small" 22 s, aber "be city" statt "B site"; "medium" mit Callout-Prompt 55 s und
brauchbar ("Go B, if it's ok.", "ramp one, banana again", "I got the bomb, one ramp").
"""

from __future__ import annotations

import json
import os
from bisect import bisect_left
from pathlib import Path

VERSION = 1
MODEL = "medium"
DIR = "voice_transcripts"
PER_SYNC = 3                 # ~1 min je Match - der Sync soll nicht ewig laufen

_COMMON = ("rotate, push, fall back, flash, smoke, molly, drop, eco, force, save, plant, defuse, "
           "one, two, three, lit, low HP, AWP, CT, T spawn, mid")
CALLOUTS = {
    "mirage": "A site, B site, ramp, palace, tetris, jungle, connector, stairs, window, short, apps, "
              "market, kitchen, van, bench, underpass, top mid, firebox, ticket, CT",
    "inferno": "A site, B site, banana, apps, apartments, pit, graveyard, library, arch, boiler, car, "
               "coffins, second mid, short, long, balcony, construction, dark, new box",
    "anubis": "A site, B site, canal, water, connector, palace, main, heaven, street, bridge, ruins, "
              "alley, walkway, pillar, camera",
    "ancient": "A site, B site, donut, cave, temple, ramp, elbow, red room, mid, house, jaguar, "
               "lane, main, pillar",
    "nuke": "A site, B site, ramp, outside, secret, heaven, hut, squeaky, vents, silo, garage, "
            "lobby, mini, trophy",
    "dust2": "A site, B site, long, short, cat, catwalk, tunnels, upper, lower, doors, goose, pit, "
             "car, xbox, window",
    "train": "A site, B site, ivy, pop dog, connector, heaven, ladder, olof, Z, ebox, sandwich",
    "overpass": "A site, B site, monster, connector, short, long, bathrooms, party, heaven, pillar, "
                "water, toilets, fountain",
    "vertigo": "A site, B site, ramp, stairs, elevator, mid, ladder, headshot, sandbags",
    "cache": "A site, B site, main, quad, mid, checkers, highway, truck, vents, sun room, heaven",
}


def path_for(config_path: Path, demo_file: str, sid: str) -> Path:
    return Path(config_path).parent / DIR / f"{Path(demo_file).stem}_{sid}.json"


def load(config_path: Path, demo_file: str, sid: str) -> list[dict] | None:
    p = path_for(config_path, demo_file, sid)
    if not p.exists():
        return None
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return d.get("calls") if d.get("version") == VERSION else None


def prompt(map_key: str) -> str:
    key = map_key.lower().replace("de_", "")
    return f"Counter-Strike {key.capitalize()} callouts: {CALLOUTS.get(key, '')}, {_COMMON}."


def transcribe(demo_path, sid: str, map_key: str, model) -> list[dict]:
    """[{round, tick, dur, text}] der eigenen Calls, chronologisch."""
    import numpy as np
    from . import demo_cache, voice_audio
    p = demo_cache.cached_parser(demo_path)
    start = getattr(p, "match_start_tick", 0)
    ends = sorted(int(t) for t in p.parse_event("round_end")["tick"])
    if not ends:
        return []
    pcm = voice_audio.render(p.parse_voice() or [], [sid], start, ends[-1])
    if not pcm.any():
        return []
    audio = pcm[::3].astype(np.float32) / 32768          # 48 -> 16 kHz (Sprache, reicht)
    segs, _info = model.transcribe(audio, vad_filter=True, beam_size=5, initial_prompt=prompt(map_key),
                                   condition_on_previous_text=False)
    out = []
    for s in segs:
        text = s.text.strip()
        if not text:
            continue
        tick = start + int(s.start * voice_audio.TICKRATE)
        out.append({"round": min(bisect_left(ends, tick), len(ends) - 1) + 1, "tick": tick,
                    "dur": round(s.end - s.start, 1), "text": text})
    return out


def run_pending(cfg: dict, config_path: Path, log=print, limit: int = PER_SYNC) -> int:
    """Fehlende Abschriften fuer FACEIT-Exporte des eigenen Spielers, neueste zuerst."""
    # vor dem Import: huggingface_hub liest HF_HOME beim Laden (Modell ~1,5 GB, persistent)
    os.environ.setdefault("HF_HOME", str(Path(config_path).parent / "whisper"))
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return 0
    from .obsidian import export_sort_key
    sid = str(cfg.get("steam_id") or "")
    vault = cfg.get("obsidian_vault_path", "")
    edir = Path(vault) / cfg.get("coach_subfolder", "CS2-Coach") / "exports"
    demos = Path(cfg.get("demo_folder") or "")
    if not sid or not vault or not edir.is_dir() or not demos.is_dir():
        return 0
    todo = []
    for f in sorted(edir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            m = json.loads(f.read_text(encoding="utf-8")).get("match") or {}
        except (OSError, ValueError):
            continue
        demo = demos / (m.get("demo_file") or "-")
        if m.get("source") == "faceit" and demo.exists() and load(config_path, demo.name, sid) is None:
            todo.append((demo, m.get("map", "")))
        if len(todo) >= limit:
            break
    if not todo:
        return 0
    model = WhisperModel(MODEL, device="cpu", compute_type="int8", cpu_threads=min(8, os.cpu_count() or 4))
    for demo, map_key in todo:
        try:
            calls = transcribe(demo, sid, map_key, model)
        except Exception as e:  # noqa: BLE001 - eine Demo haelt die anderen nicht auf
            log(f"Abschrift fehlgeschlagen ({demo.name}): {e}")
            continue
        out = path_for(config_path, demo.name, sid)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps({"version": VERSION, "model": MODEL, "calls": calls}, ensure_ascii=False),
                       encoding="utf-8")
        log(f"Calls abgeschrieben: {demo.name} ({len(calls)})")
    return len(todo)
