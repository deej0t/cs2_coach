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
