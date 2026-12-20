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


def _window(cfg: dict, filename: str, round_num: int):
    """(parser, t0, t1, mates, names, fehler) - dieselbe Zeitachse fuer Ton und Sprecher."""
    edir = _export_dir(cfg)
    data = _load(edir, filename) if edir else None
    if data is None:
        return None, 0, 0, [], {}, "Export nicht gefunden"
    match = data.get("match") or {}
    if match.get("source", "valve") == "valve":
        return None, 0, 0, [], {}, "Valve-Demos enthalten keine Sprachaufnahmen"
    demo = Path(cfg.get("demo_folder", "")) / (match.get("demo_file") or "-")
    if not demo.exists():
        return None, 0, 0, [], {}, f"Demo fehlt: {match.get('demo_file')}"
    p = demo_cache.cached_parser(demo)
    start = getattr(p, "match_start_tick", 0)
    ends = sorted(int(t) for t in p.parse_event("round_end")["tick"])
    if not 1 <= round_num <= len(ends):
        return None, 0, 0, [], {}, "Runde nicht gefunden"
    t0 = ends[round_num - 2] if round_num > 1 else start
    t1 = ends[round_num - 1] + _TAIL_TICKS
    info = list(p.parse_player_info().itertuples())
    team = {str(r.steamid): str(r.team_number) for r in info}
    me = _me(cfg, data)
    mates = [sid for sid, t in team.items() if t == team.get(me)]
    return p, t0, t1, mates, {str(r.steamid): str(getattr(r, "name", "?")) for r in info}, ""


def build(cfg: dict, filename: str, round_num: int) -> tuple[bytes | None, int, str]:
    p, t0, t1, mates, _names, err = _window(cfg, filename, round_num)
    if p is None:
        return None, 0, err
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


def speakers(cfg: dict, cfg_path: Path, filename: str, round_num: int) -> list[dict]:
    """Wer wann spricht: [{sid, name, tick, end}] je Satz - Zeitachse wie voice_audio.render
    (Satz ab erstem Tick, Dauer = Pakete x 10 ms). Ohne Dekodieren, gecacht."""
    import json
    path = _cache(cfg_path, filename, round_num).with_suffix(".speakers.json")
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    p, t0, t1, mates, names, err = _window(cfg, filename, round_num)
    if p is None:
        return []
    per_packet = voice_audio.TICKRATE * 480 / voice_audio.SAMPLE_RATE      # 10 ms in Ticks
    out, cur = [], {}
    for pk in p.parse_voice() or []:
        sid, t = str(pk["steamid"]), int(pk["tick"])
        if sid not in mates or t < t0 or t > t1:
            continue
        b = cur.get(sid)
        if b is None or t - b["last"] > voice_audio.GAP_TICKS:
            b = cur[sid] = {"sid": sid, "name": names.get(sid, "?"), "tick": t, "n": 0, "last": t}
            out.append(b)
        b["n"] += 1
        b["last"] = t
    res = [{"sid": b["sid"], "name": b["name"], "tick": b["tick"], "end": round(b["tick"] + b["n"] * per_packet)}
           for b in out]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(res), encoding="utf-8")
    return res
