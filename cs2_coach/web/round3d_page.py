"""WebUI-Seite /replay3d: eine ganze Runde in 3D - alle zehn Spieler, Killfeed, Teamleisten.

Dieselbe Szene wie bei den Schluesselmomenten (/momente), nur ueber die ganze Runde statt
10 s um einen Tod: 2D-Replay (build_round_replay), 3D-Posen (key_moments.scan_3d, 32 Hz),
Granaten (nades3d) und Einblendungen (scene_hud). Ohne Duell, Aim-Spur und Storyline - das
bleibt Sache des Moment-Players, auf den die Rundenleiste verlinkt.

Gemessen (lokal, Dust2, 210-MB-Demo): eine Runde ~2 s (erste ~4 s, Events), gzip 190-220 KB.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
from pathlib import Path

from flask import Blueprint, Response, jsonify, render_template, request

from .. import demo_cache, key_moments, map3d, map3d_render, match_summary, nades3d, scene_hud
from ..maps import MAP_RADAR_DATA
from ..obsidian import export_sort_key
from .moments_page import CACHE_DIR, MAX_EXPORTS, _export_dir, _load, _me

ROUND3D_VERSION = 5         # erhoehen, wenn sich der Inhalt einer Runden-Szene aendert
_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()
_warming: set[str] = set()


def kad_before(p, round_start: int) -> dict[str, list[int]]:
    """Kills/Assists/Tode je SteamID aus den Runden vor ``round_start`` (ohne Aufwaermphase).

    Gezaehlt ab dem ersten Freeze-Ende - dieselbe Runden-Zuordnung wie build_round_replay.
    Selbstmord/Weltschaden zaehlt nur als Tod. Fehlende Events: leeres dict (Leiste zeigt dann nur die Runde).
    """
    try:
        freezes = sorted(int(x) for x in p.parse_event("round_freeze_end")["tick"])
        deaths = p.parse_event("player_death").to_dict("records")
    except Exception:  # noqa: BLE001
        return {}
    first = freezes[0] if freezes else 0
    out: dict[str, list[int]] = {}

    def add(sid, k: int) -> None:
        if isinstance(sid, str) and sid not in ("", "0", "nan"):
            out.setdefault(sid, [0, 0, 0])[k] += 1
    for r in deaths:
        t = int(r.get("tick") or 0)
        if not first <= t < round_start:
            continue
        victim, attacker = r.get("user_steamid"), r.get("attacker_steamid")
        add(victim, 2)
        if attacker != victim:
            add(attacker, 0)
        add(r.get("assister_steamid"), 1)
    return out


def build_round_scene(cfg: dict, cfg_path: Path, filename: str, round_num: int) -> tuple[dict, int]:
    """Ganze Runde als 3D-Szene. Rueckgabe (Daten, HTTP-Status)."""
    from .replay_builders import build_round_replay
    edir = _export_dir(cfg)
    data = _load(edir, filename) if edir else None
    if data is None:
        return {"error": "Export nicht gefunden"}, 404
    match = data.get("match") or {}
    demo = Path(cfg.get("demo_folder", "")) / (match.get("demo_file") or "-")
    if not demo.exists():
        return {"error": f"Demo fehlt: {match.get('demo_file')}"}, 404
    map_key = (match.get("map") or "").lower()
    if map_key not in MAP_RADAR_DATA:
        return {"error": f"Map ohne Radardaten: {map_key}"}, 400
    me = _me(cfg, data)
    scene = build_round_replay(str(demo), round_num, me, map_key)
    if "error" in scene:
        return scene, 400
    scene["map"] = map_key
    scene["scale"] = MAP_RADAR_DATA[map_key]["scale"]
    t0, t1 = scene["start_tick"], scene["end_tick"]
    me_idx = next((i for i, pl in enumerate(scene["players"]) if pl.get("is_target")), None)
    # Der 3D-Player liest Fokus und Zeitfenster aus "moment" - hier: du, ganze Runde, ohne Gegner
    scene["moment"] = {"me_idx": me_idx, "killer_idx": None, "clip": [0, max(len(scene["frames"]) - 1, 0)],
                       "focus": 0, "marks": [], "notes": [], "events": [], "all_tracers": True}
    p = demo_cache.cached_parser(demo)
    ticks = list(range(t0, t1 + 1, key_moments.VIEW3D_STEP))
    try:
        hud: dict = {}
        scene["view3d"] = key_moments.scan_3d(str(demo), scene["players"], ticks, parser=p, hud=hud)
        scene_hud.fill(p, scene["players"], t0, t0, t1, hud)
        scene["hud"] = hud
    except Exception as e:  # noqa: BLE001 - 2D bleibt
        scene["view3d_error"] = str(e)
    scene_hud.flag_kills(p, scene.get("kills") or [])
    scene["kad_before"] = kad_before(p, t0)
    scene["shots"] = scene_hud.shots(p, scene["players"], t0, t1)
    scene["reloads"] = scene_hud.reloads(p, scene["players"], t0, t1)
    scene["throws"] = scene_hud.throws(p, scene["players"], t0, t1)
    try:
        scene["nades"] = nades3d.scan(str(demo), t0, t1, parser=p)
    except Exception as e:  # noqa: BLE001 - ohne Granaten weiter
        scene["nades_error"] = str(e)
    scene["has_geo"] = map3d.geo_path(cfg, cfg_path, map_key) is not None
    scene["has_render"] = map3d_render.render_parts(cfg, cfg_path, map_key)
    return scene, 200


def _cache_file(cfg_path: Path, filename: str, round_num: int) -> Path:
    key = hashlib.sha1(f"{filename}|{round_num}|r3d{ROUND3D_VERSION}".encode()).hexdigest()[:24]
    return Path(cfg_path).parent / CACHE_DIR / "round" / f"{key}.json.gz"


def cached_round(cfg: dict, cfg_path: Path, filename: str, round_num: int) -> tuple[bytes | None, dict, int]:
    """(gzip-Bytes aus dem Cache oder None, Fehler-dict, Status). Baut und legt nur Erfolge ab."""
    path = _cache_file(cfg_path, filename, round_num)
    with _locks_guard:
        lock = _locks.setdefault(path.name, threading.Lock())
    # Klick und Vorberechnung wollen oft dieselbe Runde: der zweite wartet auf den ersten
    with lock:
        if path.exists():
            return path.read_bytes(), {}, 200
        scene, status = build_round_scene(cfg, cfg_path, filename, round_num)
        if status != 200:
            return None, scene, status
        blob = gzip.compress(json.dumps(scene, separators=(",", ":")).encode(), 5)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(f".{threading.get_ident()}.tmp")
        tmp.write_bytes(blob)
        tmp.replace(path)
        return blob, {}, 200


def prewarm(cfg: dict, cfg_path: Path, filename: str, round_num: int) -> None:
    """Die naechste Runde im Hintergrund vorberechnen - wer eine Runde schaut, will meist die naechste."""
    key = f"{filename}|{round_num}"
    if _cache_file(cfg_path, filename, round_num).exists():
        return
    with _locks_guard:
        if key in _warming:
            return
        _warming.add(key)

    def run():
        try:
            cached_round(cfg, cfg_path, filename, round_num)
        except Exception:  # noqa: BLE001 - Vorberechnung darf nie stoeren
            pass
        finally:
            with _locks_guard:
                _warming.discard(key)
    threading.Thread(target=run, name="replay3d-prewarm", daemon=True).start()


def create_blueprint(load_config, config_path) -> Blueprint:
    bp = Blueprint("round3d_page", __name__)

    @bp.route("/replay3d")
    def page():
        cfg = load_config()
        edir = _export_dir(cfg)
        files = sorted(edir.glob("*_coach.json"), key=export_sort_key, reverse=True)[:MAX_EXPORTS] \
            if edir and edir.exists() else []
        chosen = request.args.get("file") or (files[0].name if files else "")
        data = _load(edir, chosen) if edir and chosen else None
        strip = match_summary.strip(data) if data else []
        try:
            rnd = int(request.args.get("r") or 1)
        except ValueError:
            rnd = 1
        match = (data or {}).get("match") or {}
        map_key = (match.get("map") or "").lower()
        # Kartendateien frisch (koennen nach dem Cachen einer Runde dazugekommen sein)
        maps3d = {"map": map_key,
                  "has_geo": bool(map_key) and map3d.geo_path(cfg, Path(config_path()), map_key) is not None,
                  "has_render": map3d_render.render_parts(cfg, Path(config_path()), map_key) if map_key else 0}
        return render_template("replay3d.html", files=[f.name for f in files], chosen=chosen if data else "",
                               strip=strip, round_num=rnd, match=match, maps3d=maps3d, config=cfg)

    @bp.route("/api/replay3d/<path:filename>/<int:round_num>")
    def scene(filename, round_num):
        cfg = load_config()
        blob, err, status = cached_round(cfg, Path(config_path()), filename, round_num)
        if blob is None:
            return jsonify(err), status
        prewarm(cfg, Path(config_path()), filename, round_num + 1)
        resp = Response(blob, mimetype="application/json")
        resp.headers["Content-Encoding"] = "gzip"
        return resp

    @bp.route("/api/replay3d-voice/<path:filename>/<int:round_num>")
    def voice(filename, round_num):
        """Team-Comms der Runde (round_voice.py, nur Demos mit Voice)."""
        from .. import round_voice
        blob, t0, err = round_voice.cached(load_config(), Path(config_path()), filename, round_num)
        if blob is None:     # voice: Demo hat Voice, nur diese Runde ist still
            return jsonify({"error": err, "voice": err.startswith("In dieser Runde")}), 404
        resp = Response(blob, mimetype="audio/ogg")
        resp.headers["X-Start-Tick"] = str(t0)
        return resp

    @bp.route("/api/replay3d-speakers/<path:filename>/<int:round_num>")
    def speakers(filename, round_num):
        """Wer wann spricht (round_voice.speakers) - Sprecheranzeige im Player."""
        from .. import round_voice
        return jsonify(round_voice.speakers(load_config(), Path(config_path()), filename, round_num))

    @bp.route("/api/replay3d-calls/<path:filename>/<int:round_num>")
    def calls(filename, round_num):
        """Deine abgeschriebenen Calls der Runde (voice_transcript.py) - Untertitel im Player."""
        from .. import voice_transcript
        cfg = load_config()
        edir = _export_dir(cfg)
        data = _load(edir, filename) if edir else None
        if data is None:
            return jsonify([]), 404
        demo = (data.get("match") or {}).get("demo_file") or ""
        got = voice_transcript.load(Path(config_path()), demo, _me(cfg, data)) or [] if demo else []
        return jsonify([c for c in got if c.get("round") == round_num])

    return bp
