"""Tests fuer die Versionierung der Exporte.

Der Kern ist nicht das Schreiben der Zahl, sondern das Erschliessen fuer die
bereits vorhandenen Exporte: sie tragen kein Versionsfeld, sind aber
ueberwiegend aktuell. Wer sie pauschal als veraltet meldet, schickt den
Nutzer 63 Mal durch eine Neuanalyse, die nichts aendert.
"""

from __future__ import annotations

import json

from cs2_coach.export_version import (
    METRICS_VERSION,
    SCHEMA_VERSION,
    demo_status,
    export_status,
    export_versions,
    version_fields,
)


def make(*, median=True, utility=False, tick=False, seconds=False, first_sight=False,
         buy=False, split=False, source=False, **extra) -> dict:
    """Export-Fragment mit genau den Feldern, die die Version ausmachen."""
    kp = {"t": "k", "x": 1.0, "y": 2.0, "r": 1}
    if tick:
        kp["tk"] = 12345
    data = {
        "player": {"crosshair_placement": {"avg_degrees": 6.5}},
        "kill_positions": [kp],
    }
    if median:
        data["player"]["crosshair_placement"]["median_degrees"] = 4.1
    if utility:
        data["utility_positions"] = [{"t": "s", "x": 1.0, "y": 2.0, "r": 1}]
        if seconds:
            data["utility_positions"][0].update({"tk": 4321, "s": 8.5})
    if first_sight:
        data["player"]["first_sight"] = {"median_degrees": 2.6, "sightings": 40}
    if buy:
        data["round_timeline"] = [{"round": 1, "buy": "fullbuy", "death_s": None}]
    if split:
        data["player"]["counter_strafe_split"] = {"rifle_seen_pct": 93.5, "pistol_pct": 59.1}
    if source:
        data.setdefault("match", {})["source"] = "faceit"
    data.update(extra)
    return data


# ── Ableitung fuer Exporte ohne Versionsfeld ─────────────────────────

def test_erschliesst_schema_aus_den_feldern():
    assert export_versions(make(median=False))[0] == 0
    assert export_versions(make())[0] == 1
    assert export_versions(make(utility=True))[0] == 2
    assert export_versions(make(utility=True, tick=True))[0] == 3
    assert export_versions(make(utility=True, tick=True, seconds=True))[0] == 4
    assert export_versions(make(utility=True, tick=True, seconds=True, first_sight=True))[0] == 5
    assert export_versions(make(utility=True, tick=True, seconds=True, first_sight=True,
                                buy=True))[0] == 6
    assert export_versions(make(utility=True, tick=True, seconds=True, first_sight=True,
                                buy=True, split=True))[0] == 7
    assert export_versions(make(utility=True, tick=True, seconds=True, first_sight=True,
                                buy=True, split=True, source=True))[0] == 8


def test_median_degrees_belegt_die_metrik_korrekturen():
    """Das Feld entstand nach ADR-, Accuracy- und Counter-Strafing-Fix."""
    assert export_versions(make(median=True))[1] == 1
    assert export_versions(make(median=False))[1] == 0


def test_fehlender_crosshair_block_faellt_nicht_um():
    assert export_versions({"player": {}}) == (0, 0)
    assert export_versions({}) == (0, 0)
    assert export_versions({"player": {"crosshair_placement": None}}) == (0, 0)


def test_eingetragene_version_schlaegt_die_ableitung():
    """Sonst koennte ein spaeter entferntes Feld die Datei zurueckstufen."""
    data = make(median=False, schema_version=3, metrics_version=1)
    assert export_versions(data) == (3, 1)


# ── Bewertung ────────────────────────────────────────────────────────

def test_aktueller_export_ist_nicht_veraltet():
    st = export_status(make(utility=True, tick=True, seconds=True, first_sight=True,
                                    buy=True, split=True, source=True))
    assert st["is_outdated"] is False
    assert st["needs_reanalysis"] is False
    assert st["missing"] == []
    assert st["unreliable"] == []


def test_fehlende_felder_sind_kein_richtigkeitsproblem():
    """Schema 1: Utility-Karte, Ticks, Granatenschaden und erstes Sehen fehlen,
    die Zahlen stimmen aber (aktuelle Metrik-Version)."""
    st = export_status(make(metrics_version=METRICS_VERSION))
    assert st["is_outdated"] is True
    assert st["needs_reanalysis"] is False
    assert len(st["missing"]) == 7
    assert st["unreliable"] == []


def test_alte_metrik_verlangt_neuanalyse():
    st = export_status(make(median=False))
    assert st["needs_reanalysis"] is True
    assert "ADR" in st["unreliable"][0]


def test_version_fields_entspricht_dem_aktuellen_stand():
    assert version_fields() == {
        "schema_version": SCHEMA_VERSION,
        "metrics_version": METRICS_VERSION,
    }


def test_neuer_export_traegt_die_version():
    """Ein frisch gebauter Export darf sich nie selbst als veraltet melden."""
    st = export_status({**version_fields(), **make(utility=True, tick=True, seconds=True)})
    assert st["is_outdated"] is False


# ── Stapellauf: welche Demo braucht einen erneuten Durchgang ─────────

def write_export(d, name, demo_file, **kw):
    data = make(**kw)
    data.setdefault("match", {})["demo_file"] = demo_file
    (d / f"{name}_coach.json").write_text(
        json.dumps(data), encoding="utf-8")


def test_demo_status_trennt_aktuell_von_veraltet(tmp_path):
    write_export(tmp_path, "alt", "a.dem")
    write_export(tmp_path, "neu", "b.dem", utility=True, tick=True, seconds=True,
                 first_sight=True, buy=True, split=True, source=True)
    st = demo_status(tmp_path)
    assert st["a.dem"]["is_current"] is False
    assert st["b.dem"]["is_current"] is True


def test_demo_mit_mehreren_exporten_ist_nur_ganz_aktuell(tmp_path):
    """Ein veralteter Export je Spieler genuegt, die Demo neu zu lesen."""
    write_export(tmp_path, "spieler1", "a.dem", utility=True, tick=True, seconds=True,
                 first_sight=True, buy=True, split=True, source=True)
    write_export(tmp_path, "spieler2", "a.dem")
    st = demo_status(tmp_path)
    assert st["a.dem"]["exports"] == 2
    assert st["a.dem"]["outdated"] == 1
    assert st["a.dem"]["is_current"] is False


def test_demo_status_uebergeht_unbrauchbare_dateien(tmp_path):
    """Kaputtes JSON und Exporte ohne demo_file duerfen nicht stoppen."""
    write_export(tmp_path, "gut", "a.dem", utility=True, tick=True, seconds=True)
    (tmp_path / "kaputt_coach.json").write_text("{nicht json", encoding="utf-8")
    (tmp_path / "namenlos_coach.json").write_text(
        json.dumps({"match": {}}), encoding="utf-8")
    assert set(demo_status(tmp_path)) == {"a.dem"}


def test_demo_status_ohne_verzeichnis(tmp_path):
    assert demo_status(tmp_path / "gibtsnicht") == {}


def test_vault_export_traegt_counter_strafe_split():
    """22.11.: der Split stand nur im CLI-Export, die Vault-Exporte (obsidian) blieben ohne."""
    from cs2_coach.obsidian import _player_to_json
    from cs2_coach.parser import PlayerStats
    p = PlayerStats(name="x", steam_id="1", team="T", cs_rifle_seen_standing=29, cs_rifle_seen_shots=31,
                    cs_pistol_standing=26, cs_pistol_shots=44)
    split = _player_to_json(p, True)["counter_strafe_split"]
    assert split["rifle_seen_pct"] == 93.5 and split["pistol_pct"] == 59.1
    assert export_versions({"player": {"counter_strafe_split": split}})[0] == 7
