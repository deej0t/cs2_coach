"""Team-Comms einer Runde fuer das 3D-Replay (/replay3d) als Ogg/Opus.

Nur Demos mit Voice (FACEIT; Valve-MM nimmt keine auf) und nur das eigene Team.
Fenster: Ende der Vorrunde bis 4 s nach Rundenende; der Player legt den Ton ueber
``X-Start-Tick`` auf seine Zeitachse. Ergebnis je Runde im Szenen-Cache
(~0,4 MB fuer 2 min), weil Dekodieren + Kodieren einige Sekunden kostet.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import demo_cache, voice_audio
from .web.moments_page import CACHE_DIR, _export_dir, _load, _me

VOICE_VERSION = 1
_TAIL_TICKS = 4 * voice_audio.TICKRATE


def _cache(cfg_path: Path, filename: str, round_num: int) -> Path:
    key = hashlib.sha1(f"{filename}|{round_num}|v{VOICE_VERSION}".encode()).hexdigest()[:24]
    return Path(cfg_path).parent / CACHE_DIR / "voice" / f"{key}.ogg"


def build(cfg: dict, filename: str, round_num: int) -> tuple[bytes | None, int, str]:
    edir = _export_dir(cfg)
    data = _load(edir, filename) if edir else None
    if data is None:
        return None, 0, "Export nicht gefunden"
    match = data.get("match") or {}
    if match.get("source", "valve") == "valve":
        return None, 0, "Valve-Demos enthalten keine Sprachaufnahmen"
    demo = Path(cfg.get("demo_folder", "")) / (match.get("demo_file") or "-")
    if not demo.exists():
        return None, 0, f"Demo fehlt: {match.get('demo_file')}"
    p = demo_cache.cached_parser(demo)
    start = getattr(p, "match_start_tick", 0)
    ends = sorted(int(t) for t in p.parse_event("round_end")["tick"])
    if not 1 <= round_num <= len(ends):
        return None, 0, "Runde nicht gefunden"
    t0 = ends[round_num - 2] if round_num > 1 else start
    t1 = ends[round_num - 1] + _TAIL_TICKS
    team = {str(r.steamid): str(r.team_number) for r in p.parse_player_info().itertuples()}
    me = _me(cfg, data)
    mates = [sid for sid, t in team.items() if t == team.get(me)]
    packets = p.parse_voice() or []
    pcm = voice_audio.render(packets, mates, t0, t1)
    if not pcm.any():
        return None, 0, "In dieser Runde hat dein Team nichts gesagt"
    return voice_audio.to_ogg(pcm), t0, ""


def cached(cfg: dict, cfg_path: Path, filename: str, round_num: int) -> tuple[bytes | None, int, str]:
    path = _cache(cfg_path, filename, round_num)
    tick = path.with_suffix(".tick")
    if path.exists() and tick.exists():
        return path.read_bytes(), int(tick.read_text()), ""
    blob, t0, err = build(cfg, filename, round_num)
    if blob is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(blob)
        tick.write_text(str(t0))
    return blob, t0, err
