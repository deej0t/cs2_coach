"""3D-Replay einer ganzen Runde (web/round3d_page.py) und geteilte Szenen-Einblendungen (scene_hud)."""

from __future__ import annotations

import json
import math

import pandas as pd
import pytest

from cs2_coach import scene_hud
from cs2_coach.web import round3d_page as r3

ME, MATE, ENEMY = "76561190000000001", "76561190000000002", "76561190000000003"


class FakeParser:
    """Nur was build_round_scene liest: Events als DataFrame, Tick-Felder fuer scan_3d."""

    def __init__(self, events: dict | None = None):
        self.events = events or {}

    def parse_event(self, name):
        return pd.DataFrame(self.events.get(name, []))

    def parse_ticks(self, fields, ticks=None):
        rows = []
        for t in ticks:
            for sid, side in ((ME, 3), (MATE, 3), (ENEMY, 2)):
                rows.append({"tick": t, "steamid": sid, **{f: 0 for f in fields}, "X": 1.0, "Y": 2.0, "Z": 3.0,
                             "health": 100, "team_num": side, "inventory": ["AK-47"], "balance": 800})
        return pd.DataFrame(rows)


def test_round_strip_is_clickable_by_round():
    """Das 3D-Replay nutzt den gemeinsamen Rundenstreifen (ui.round_strip) - jede Kachel kennt ihre Runde."""
    from flask import render_template_string

    from cs2_coach import match_summary
    from cs2_coach.web.app import create_app
    strip = match_summary.strip({"round_timeline": [{"round": 1, "side": "CT", "won": False},
                                                    {"round": 2, "side": "T", "won": True, "player_kills": 2}]})
    assert [r["round"] for r in strip] == [1, 2] and strip[0]["gap"]       # Seitenwechsel = Luecke
    with create_app().test_request_context():
        html = render_template_string("{% import '_partials/ui.html' as ui with context %}{{ ui.round_strip(s, legend=False, big=True) }}", s=strip)
        plain = render_template_string("{% import '_partials/ui.html' as ui with context %}{{ ui.round_strip(s) }}",
                                       s=[{"won": True, "side": "CT", "gap": False, "kills": 0, "title": "x"}])
    assert 'data-round="1"' in html and 'data-round="2"' in html and "rstrip--big" in html
    assert "data-round" not in plain and "rstrip--big" not in plain           # bisherige Aufrufe unveraendert


def test_kad_before_counts_only_earlier_rounds_without_warmup():
    """Aufwaermphase (vor dem ersten Freeze-Ende) zaehlt nicht; Selbstmord = nur Tod; NaN-Assist ignoriert."""
    p = FakeParser({
        "round_freeze_end": [{"tick": 1000}, {"tick": 5000}],
        "player_death": [
            {"tick": 500, "user_steamid": ME, "attacker_steamid": ENEMY, "assister_steamid": math.nan},      # Warmup
            {"tick": 2000, "user_steamid": ENEMY, "attacker_steamid": ME, "assister_steamid": MATE},
            {"tick": 3000, "user_steamid": ME, "attacker_steamid": ME, "assister_steamid": math.nan},        # Selbstmord
            {"tick": 6000, "user_steamid": MATE, "attacker_steamid": ENEMY, "assister_steamid": math.nan},   # diese Runde
        ],
    })
    assert r3.kad_before(p, 5000) == {ME: [1, 0, 1], ENEMY: [0, 0, 1], MATE: [0, 1, 0]}
    assert r3.kad_before(FakeParser(), 5000) == {}


def test_flag_kills_never_passes_nan_as_assister():
    """Ohne Assist liefert demoparser NaN (float) - im Killfeed darf daraus keine SteamID 'nan' werden."""
    p = FakeParser({"player_death": [
        {"tick": 10, "user_steamid": ENEMY, "headshot": True, "penetrated": False, "attackerblind": False,
         "thrusmoke": False, "noscope": False, "assister_steamid": math.nan},
        {"tick": 20, "user_steamid": MATE, "headshot": False, "penetrated": True, "attackerblind": False,
         "thrusmoke": False, "noscope": False, "assister_steamid": ENEMY}]})
    kills = [{"tick": 10, "victim": ENEMY}, {"tick": 20, "victim": MATE}]
    scene_hud.flag_kills(p, kills)
    assert kills[0]["assister"] == "" and kills[0]["headshot"] is True
    assert kills[1]["assister"] == ENEMY and kills[1]["penetrated"] is True


@pytest.fixture
def setup(tmp_path, monkeypatch):
    """Export + (leere) Demo-Datei in tmp, Replay und Parser gefaelscht."""
    edir = tmp_path / "vault" / "CS2-Coach" / "exports"
    edir.mkdir(parents=True)
    (tmp_path / "demos").mkdir()
    (tmp_path / "demos" / "m.dem").write_bytes(b"")
    (edir / "m_coach.json").write_text(json.dumps({"match": {"map": "de_mirage", "demo_file": "m.dem"}}), encoding="utf-8")
    cfg = {"obsidian_vault_path": str(tmp_path / "vault"), "demo_folder": str(tmp_path / "demos"), "steam_id": ME}
    calls = []

    def fake_replay(demo, round_num, me, map_key):
        calls.append(round_num)
        if round_num > 2:
            return {"error": "Runde nicht gefunden"}
        return {"round": round_num, "start_tick": 1000, "end_tick": 1100, "fps": 8, "duration_s": 1.6, "utility": [],
                "players": [{"steamid": s, "name": s[-1], "is_target": s == ME, "side": side, "team": team}
                            for s, side, team in ((MATE, "CT", "mate"), (ME, "CT", "self"), (ENEMY, "T", "enemy"))],
                "frames": [{"t": t, "p": []} for t in range(1000, 1100, 8)],
                "kills": [{"tick": 1050, "attacker": ME, "victim": ENEMY, "weapon": "ak47"}]}
    from cs2_coach import demo_cache, nades3d
    from cs2_coach.web import replay_builders
    monkeypatch.setattr(replay_builders, "build_round_replay", fake_replay)
    monkeypatch.setattr(demo_cache, "cached_parser", lambda demo: FakeParser({"round_freeze_end": [{"tick": 1000}]}))
    monkeypatch.setattr(nades3d, "scan", lambda *a, **k: {"list": []})
    import cs2_coach.web.round3d_page as mod
    monkeypatch.setitem(mod.MAP_RADAR_DATA, "de_mirage", {"scale": 5.0})
    return cfg, tmp_path / "config.yaml", calls


def test_build_round_scene_covers_whole_round(setup):
    cfg, cfgp, _ = setup
    scene, status = r3.build_round_scene(cfg, cfgp, "m_coach.json", 1)
    assert status == 200, scene
    mo = scene["moment"]
    # Fokus = du (nicht der erste Spieler), kein Duellgegner, Ausschnitt = ganze Runde, Strahl bei jedem Kill
    assert mo["me_idx"] == 1 and mo["killer_idx"] is None and mo["all_tracers"] is True
    assert mo["clip"] == [0, len(scene["frames"]) - 1]
    ticks = sorted(int(t) for t in scene["view3d"])
    assert ticks[0] == 1000 and ticks[-1] == 1100 and len(ticks) == 51       # 32 Hz von Freeze-Ende bis Rundenende
    assert {r[0] for r in scene["view3d"][1000]} == {0, 1, 2}                 # alle Spieler, Index wie im Replay
    assert scene["kad_before"] == {} and "hud" in scene and scene["nades"] == {"list": []}


def test_build_round_scene_errors(setup):
    cfg, cfgp, _ = setup
    assert r3.build_round_scene(cfg, cfgp, "gibtsnicht_coach.json", 1)[1] == 404
    assert r3.build_round_scene(cfg, cfgp, "../config.yaml", 1)[1] == 404
    assert r3.build_round_scene(cfg, cfgp, "m_coach.json", 9)[1] == 400
    assert r3.build_round_scene({**cfg, "demo_folder": str(cfgp.parent / "leer")}, cfgp, "m_coach.json", 1)[1] == 404


def test_cached_round_builds_once_and_never_caches_errors(setup):
    cfg, cfgp, calls = setup
    blob, _, status = r3.cached_round(cfg, cfgp, "m_coach.json", 2)
    assert status == 200 and blob
    blob2, _, _ = r3.cached_round(cfg, cfgp, "m_coach.json", 2)
    assert blob2 == blob and calls == [2]
    assert r3.cached_round(cfg, cfgp, "m_coach.json", 9)[2] == 400
    assert not r3._cache_file(cfgp, "m_coach.json", 9).exists()


def test_replay3d_routes_never_5xx():
    from cs2_coach.web.app import create_app
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = False
    c = app.test_client()
    assert c.get("/replay3d?file=gibtsnicht_coach.json&r=x").status_code in (200, 302)
    assert c.get("/api/replay3d/gibtsnicht_coach.json/1").status_code == 404
    assert c.get("/api/replay3d/..%2Fconfig.yaml/1").status_code == 404


def test_arena_view_is_wired_into_round_player():
    """Arena: Modul vor dem 3D-Player geladen (der erzeugt sie in init), Ansicht im Runden-Player waehlbar."""
    from pathlib import Path
    tpl = Path(__file__).resolve().parent.parent / "cs2_coach" / "web" / "templates" / "_partials"
    rt = (tpl / "round_theater.html").read_text(encoding="utf-8")
    assert rt.index("moment_arena_js.html") < rt.index("moment_3d_js.html")
    assert "('arena', _('Arena')" in rt
    js = (tpl / "moment_3d_js.html").read_text(encoding="utf-8")
    assert "window.kmArena.create(" in js and "arena.update(" in js and "arena.leave(camera)" in js
    # freie Kamera in der Arena: WASD loest vom Kreisflug, Flugsteuerung greift dann auch dort
    assert "function flyOn()" in js and "arena.free" in js
    assert "this.free = true" in (tpl / "moment_arena_js.html").read_text(encoding="utf-8")
    # Moment-Player bietet keine Arena an - dort gibt es kein Folgen und keine Teamleisten
    assert "'arena'" not in (tpl / "moment_theater.html").read_text(encoding="utf-8")


def test_figures_turn_upper_body_before_feet():
    """Figur: Beine haben eine eigene Richtung (Totzone, Nachdrehen), der Oberkoerper dreht zum Blick; Ducken weich."""
    from pathlib import Path
    js = (Path(__file__).resolve().parent.parent / "cs2_coach" / "web" / "templates" / "_partials"
          / "moment_models_js.html").read_text(encoding="utf-8")
    assert "updateFeet(" in js and "this.root.rotation.set(0, 0, this.footYaw" in js
    assert "rotateWorld(this.bones.spine_1, _up, twist" in js
    assert "add('idle_crouch', ground * (1 - moving) * dk" in js      # Ducken als Blend, nicht als Schalter
    # 8 Richtungen, Gehen/In-der-Luft aus der Demo, fehlende Clips mit Rueckfall (nie Grundpose)
    assert "const DIR8 = ['n', 'nw', 'w', 'sw', 's', 'se', 'e', 'ne']" in js and "function clipName(" in js
    assert "this.walk = ease(this.walk, p.walk" in js and "this.air = ease(this.air, p.air" in js
    # gemessene Clip-Tempi (Standfuss): mit den alten 64 u/s rutschte er beim Rennen mit 217 u/s
    assert "const CLIP_SPEED = { run: 210, crouch: 87, walk: 113 }" in js
    # Oberkoerper-Ebene: Aktionen nur auf Knochen ab der Wirbelsaeule, gesteuert aus der Demo
    assert "UPPER_CLIP.test(name) && this.upperBones" in js
    js3 = (Path(__file__).resolve().parent.parent / "cs2_coach" / "web" / "templates" / "_partials"
           / "moment_3d_js.html").read_text(encoding="utf-8")
    assert "p.reloadAt = lastBefore(data.reloadsBy[i]" in js3 and "p.throwAt = lastBefore(data.throwsBy[i]" in js3
    # Nachdrehen im Stand trippelt (Seitschritt-Anteil) statt steif zu schwenken
    assert "const step = this.turning ? 0.6 * (1 - moving) : 0" in js


def test_shots_take_exact_origin_and_match_hits_once():
    """Schuesse aus fire_bullets (Abgabepunkt/Winkel exakt), Treffer aus player_hurt desselben Schuetzen im selben
    oder naechsten Tick - je Treffer genau ein Schuss; Granatenschaden ist nie ein Schusstreffer."""
    players = [{"steamid": ME}, {"steamid": ENEMY}]
    fb = [{"tick": t, "user_steamid": ME, "origin_x": 1.04, "origin_y": 2.0, "origin_z": 64.0, "angles_x": 1.5, "angles_y": 90.0}
          for t in (100, 101, 102)] + [{"tick": 500, "user_steamid": ME, "origin_x": math.nan, "origin_y": 0.0, "origin_z": 0.0,
                                         "angles_x": 0.0, "angles_y": 0.0}]
    hurt = [{"tick": 101, "attacker_steamid": ME, "user_steamid": ENEMY, "hitgroup": "head", "weapon": "ak47"},     # gehoert zu Schuss 100
            {"tick": 102, "attacker_steamid": ME, "user_steamid": ENEMY, "hitgroup": "chest", "weapon": "hegrenade"}]
    out = scene_hud.shots(FakeParser({"fire_bullets": fb, "player_hurt": hurt}), players, 0, 1000)
    assert [s[1] for s in out] == [100, 101, 102]                     # NaN-Abgabepunkt verworfen
    assert out[0][2:7] == [1.0, 2.0, 64.0, 1.5, 90.0]
    assert [(s[7], s[8]) for s in out] == [(1, 1), (-1, 0), (-1, 0)]   # Treffer nur einmal, Granate nie
    assert scene_hud.shots(FakeParser(), players, 0, 1000) == []      # aeltere Demos ohne fire_bullets
    assert scene_hud.reloads(FakeParser({"weapon_reload": [{"tick": 50, "user_steamid": ENEMY}]}), players, 0, 99) == [[1, 50]]


def test_shots_are_loaded_by_both_players():
    from pathlib import Path
    tpl = Path(__file__).resolve().parent.parent / "cs2_coach" / "web" / "templates" / "_partials"
    for name in ("moment_theater.html", "round_theater.html"):
        src = (tpl / name).read_text(encoding="utf-8")
        assert src.index("moment_shots_js.html") < src.index("moment_3d_js.html"), name
    js = (tpl / "moment_3d_js.html").read_text(encoding="utf-8")
    assert "shots.update(tNow)" in js and "p.kick = shotKick(i, tNow)" in js
