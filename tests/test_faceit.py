"""FACEIT: .dem.zst entpacken, Herkunft, Sprachanteil."""
import os

import pytest


def test_unpack_keeps_mtime_and_prefixes_faceit(tmp_path):
    zstd = pytest.importorskip("compression.zstd")
    from cs2_coach.demo_unpack import unpack_folder
    name = "1-6f4272b3-85d8-4050-8c1d-165ba85e9a59-1-1.dem.zst"
    src = tmp_path / name
    src.write_bytes(zstd.compress(b"PBDEMS2\x00" + b"x" * 1000))
    os.utime(src, (1_766_000_000, 1_766_000_000))
    (tmp_path / "kaputt.dem.zst").write_bytes(zstd.compress(b"keine demo"))
    logs = []
    out = unpack_folder(tmp_path, log=logs.append)
    assert [p.name for p in out] == ["faceit_" + name[:-4]]
    assert int(out[0].stat().st_mtime) == 1_766_000_000
    assert not src.exists()
    assert not (tmp_path / "kaputt.dem").exists() and any("fehlgeschlagen" in m for m in logs)


def test_demo_source():
    from cs2_coach.parser import demo_source
    assert demo_source("FACEIT.com register to play here") == "faceit"
    assert demo_source("Valve Counter-Strike 2 eu_north Server (srcds2005-sto1.182.106)") == "valve"
    assert demo_source("") == "valve"
    assert demo_source("Mein Server") == "other"


def test_voice_summary_share_rank_rounds():
    from cs2_coach.voice import summarize
    teams = {"me": "2", "a": "2", "b": "2", "x": "3"}
    packets = ([{"tick": 50, "steamid": "me"}] * 9          # vor Match-Start: zaehlt nicht
               + [{"tick": 150, "steamid": "me"}] * 2 + [{"tick": 250, "steamid": "me"}]
               + [{"tick": 150, "steamid": "a"}] * 5 + [{"tick": 150, "steamid": "x"}] * 7)
    v = summarize(packets, teams, "me", round_ticks=[200, 300], start_tick=100)
    assert v["own"] == 3 and v["team_total"] == 8 and v["own_share"] == 0.375
    assert v["team_rank"] == 2 and v["speakers"] == 3
    assert v["own_by_round"] == [2, 1]
    assert summarize([], teams, "me", [200]) == {}


def test_voice_route_never_5xx():
    from cs2_coach.web.app import create_app
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = False
    c = app.test_client()
    assert c.get("/api/replay3d-voice/gibtsnicht_coach.json/1").status_code == 404
    assert c.get("/api/replay3d-voice/..%2Fconfig.yaml/1").status_code == 404


def test_round_voice_only_own_team_and_cached(tmp_path, monkeypatch):
    import json

    import numpy as np
    import pandas as pd
    from cs2_coach import demo_cache, round_voice, voice_audio

    edir = tmp_path / "vault" / "CS2-Coach" / "exports"
    edir.mkdir(parents=True)
    (tmp_path / "demos").mkdir()
    (tmp_path / "demos" / "f.dem").write_bytes(b"")
    for name, source in (("f_coach.json", "faceit"), ("v_coach.json", "valve")):
        (edir / name).write_text(json.dumps({"match": {"demo_file": "f.dem", "source": source}}), encoding="utf-8")
    cfg = {"obsidian_vault_path": str(tmp_path / "vault"), "demo_folder": str(tmp_path / "demos"), "steam_id": "1"}

    class Fake:
        match_start_tick = 100

        def parse_event(self, name):
            return pd.DataFrame({"tick": [1000, 2000]})

        def parse_player_info(self):
            return pd.DataFrame({"steamid": [1, 2, 3], "team_number": [2, 2, 3]})

        def parse_voice(self):
            return []

    seen = {}
    monkeypatch.setattr(demo_cache, "cached_parser", lambda demo: Fake())
    monkeypatch.setattr(voice_audio, "render", lambda packets, sids, t0, t1: (seen.update(sids=sids, t=(t0, t1)), np.ones(10, np.int16))[1])
    monkeypatch.setattr(voice_audio, "to_ogg", lambda pcm: b"OggS")

    assert round_voice.build(cfg, "v_coach.json", 1)[0] is None          # Valve: keine Voice
    assert round_voice.build(cfg, "f_coach.json", 3)[2] == "Runde nicht gefunden"
    cfgp = tmp_path / "config.yaml"
    assert round_voice.cached(cfg, cfgp, "f_coach.json", 2) == (b"OggS", 1000, "")
    assert seen["sids"] == ["1", "2"] and seen["t"] == (1000, 2000 + 4 * 64)   # Gegner (3) bleibt stumm
    monkeypatch.setattr(voice_audio, "render", lambda *a: 1 / 0)               # zweiter Abruf aus dem Cache
    assert round_voice.cached(cfg, cfgp, "f_coach.json", 2) == (b"OggS", 1000, "")


def test_clutch_talk_counts_dead_mates_in_1vx():
    from cs2_coach.voice import clutch_talk, clutch_windows
    team = {"me": "2", "a": "2", "b": "2", "x": "3", "y": "3"}
    deaths = [(150, "a"), (160, "b"), (250, "y"), (260, "me"), (270, "b")]
    w = clutch_windows(deaths, team, [100, 210], [200, 300])
    assert w == [("2", "me", 160, 200), ("3", "x", 250, 300), ("2", "a", 270, 300)]
    pk = [{"tick": 170, "steamid": "a"}] * 50 + [{"tick": 280, "steamid": "me"}] * 150
    assert clutch_talk(pk, team, "me", w) == {"mates_clutches": 1, "own_talked_in": 1, "own_talk_seconds": 1.5,
                                              "own_clutches": 1, "mates_talk_seconds": 0.5}


def test_voice_section_only_with_recorded_voice():
    from types import SimpleNamespace
    from cs2_coach.coach import _voice_section
    clutch = {"mates_clutches": 9, "own_talked_in": 0, "own_talk_seconds": 0.0, "own_clutches": 3, "mates_talk_seconds": 0.0}
    assert _voice_section(SimpleNamespace(voice={"team_total": 100, "clutch": clutch})) == ""   # 1 s: Aufnahme aus
    out = _voice_section(SimpleNamespace(voice={"team_total": 9000, "own_seconds": 25.0, "own_share": 0.28,
                                               "team_rank": 2, "clutch": dict(clutch, own_talked_in=2, own_talk_seconds=3.9)}))
    assert "28 % deines Teams" in out and "In 2 von 9 Clutches" in out


def test_calls_route_never_5xx():
    from cs2_coach.web.app import create_app
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = False
    c = app.test_client()
    assert c.get("/api/replay3d-calls/gibtsnicht_coach.json/1").status_code == 404
    assert c.get("/api/replay3d-calls/..%2Fconfig.yaml/1").status_code == 404


def test_transcript_prompt_and_report_facts(tmp_path):
    import json
    from cs2_coach import voice_transcript as vt
    from cs2_coach.report_ai import _comms_lines
    assert "banana" in vt.prompt("de_inferno") and "fall back" in vt.prompt("Inferno")
    p = vt.path_for(tmp_path / "config.yaml", "faceit_x.dem", "1")
    p.parent.mkdir()
    p.write_text(json.dumps({"version": vt.VERSION, "calls": [{"round": 2, "tick": 9, "dur": 1.0, "text": "Go B"}]}))
    calls = vt.load(tmp_path / "config.yaml", "faceit_x.dem", "1")
    assert calls[0]["text"] == "Go B"
    lines = _comms_lines({"team_total": 9000, "own_seconds": 69.4, "own_share": 0.35,
                          "clutch": {"mates_clutches": 7, "own_talked_in": 2, "own_talk_seconds": 3.9}}, calls)
    assert any("2 von 7" in x for x in lines) and lines[-1] == "  R2: Go B"
    assert _comms_lines({"team_total": 10}, calls) == []          # Aufnahme aus


def test_speakers_route_never_5xx():
    from cs2_coach.web.app import create_app
    app = create_app()
    app.config["PROPAGATE_EXCEPTIONS"] = False
    c = app.test_client()
    r = c.get("/api/replay3d-speakers/gibtsnicht_coach.json/1")
    assert r.status_code == 200 and r.get_json() == []


def test_transcript_chunks_split_on_pause_and_length():
    from cs2_coach.voice_transcript import chunks
    words = [(0.0, 0.2, " Go"), (0.25, 0.4, " B,"), (2.0, 2.3, " one"), (2.35, 2.6, " ramp")] + \
            [(3.5 + i * 0.1, 3.55 + i * 0.1, f" w{i}") for i in range(9)]
    out = chunks(words, start_tick=1000)
    assert out[0] == (1000, 0.4, "Go B,")
    assert out[1][0] == 1000 + 128 and out[1][2] == "one ramp"
    assert [len(t.split()) for _, _, t in out[2:]] == [7, 2]


def test_chunked_upload_assembles_unpacks_and_keeps_date(tmp_path, monkeypatch):
    import io
    import os

    zstd = pytest.importorskip("compression.zstd")
    from flask import Flask
    from cs2_coach.web import upload_page

    demos = tmp_path / "demos"
    demos.mkdir()
    started = []
    monkeypatch.setattr(upload_page, "start_analysis", lambda cfgp, d, name: started.append(name))
    app = Flask(__name__)
    app.register_blueprint(upload_page.create_blueprint(lambda: {"demo_folder": str(demos)},
                                                        lambda: tmp_path / "config.yaml"))
    c = app.test_client()
    blob = zstd.compress(b"PBDEMS2\x00" + os.urandom(3000))
    name = "1-bf5c9320-9383-43e2-bda5-228d6f42ea3b-1-1.dem.zst"
    parts = [blob[:1000], blob[1000:2000], blob[2000:]]
    for i, part in enumerate(parts):
        r = c.post("/api/upload-chunk", data={"id": "abcdef123456", "name": name, "index": i, "total": 3,
                                              "last_modified": 1_766_400_000_000,
                                              "chunk": (io.BytesIO(part), "blob")})
        assert r.status_code == 200, r.get_json()
    assert r.get_json()["done"] and started == ["faceit_1-bf5c9320-9383-43e2-bda5-228d6f42ea3b-1-1.dem"]
    dem = demos / started[0]
    assert dem.read_bytes().startswith(b"PBDEMS2") and int(dem.stat().st_mtime) == 1_766_400_000
    assert not (demos / name).exists() and not list((demos / ".upload").iterdir())
    bad = c.post("/api/upload-chunk", data={"id": "abcdef123456", "name": "x.exe", "index": 0, "total": 1,
                                            "chunk": (io.BytesIO(b"x"), "blob")})
    assert bad.status_code == 400
    assert c.get("/api/upload-status/" + started[0]).get_json() == {"done": False, "export": None}
