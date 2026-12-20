"""Regressionstest der Metriken gegen echte Spieldaten.

Die uebrigen Parser-Tests bauen synthetische DataFrames. Sie halten die
gefundenen Korrekturen fest, haetten die Fehler aber nicht finden koennen -
sie bringen genau die Annahme mit, die falsch war. Gefunden wurde jeder der
fuenf Fehler durch Messen an echten Demos.

Dieser Test schliesst die Luecke: er laesst die vollstaendige Kette gegen
eine aufgezeichnete echte Demo laufen (siehe replay_parser.py) und nagelt
die Kennzahlen fest. Die Werte stammen aus dem Stand vom 16.09.2026, der
gegen alle 63 Exporte als metrics_version 1 bestaetigt wurde.

Aendert sich hier ein Wert, ist das entweder ein Fehler - oder eine
gewollte Korrektur, die METRICS_VERSION hochzaehlen muss.
"""

from __future__ import annotations

import pytest

from tests.replay_parser import parse_recorded_demo


@pytest.fixture(scope="module")
def result():
    return parse_recorded_demo()


@pytest.fixture(scope="module")
def player(result):
    return result.player_stats


# ── Die Aufzeichnung selbst ──────────────────────────────────────────

def test_fixture_ist_das_erwartete_match(result):
    """Schuetzt davor, dass ein Fixture-Tausch unbemerkt alles verschiebt."""
    assert result.map_name == "Inferno"
    assert (result.score_team1, result.score_team2) == (5, 10)
    assert result.total_rounds == 15
    assert result.match_date == "2026-08-17"
    assert result.player_stats.name == "deej0t"
    assert result.source == "valve" and result.voice == {}   # Schema 8: Valve-MM ohne Voice


def test_opening_duels_zaehlen_killer_und_opfer(result, player):
    """Metrics 2: vorher bekam das Opfer des ersten Kills nie seinen Opening Death (6/0)."""
    assert (player.opening_kills, player.opening_deaths) == (6, 4)
    assert sum(p.opening_kills for p in result.all_players) == 15


# ── Der Gesamtstand ──────────────────────────────────────────────────

def test_kennzahlen_unveraendert(player, result):
    """Gesamtabgleich. Faellt bei jeder Bedeutungsaenderung auf."""
    assert (player.kills, player.deaths, player.assists) == (10, 10, 2)
    assert player.damage == 1041
    assert player.rounds_played == 15
    assert player.adr == pytest.approx(69.4, abs=0.05)
    assert player.accuracy == pytest.approx(20.0, abs=0.05)
    assert player.kast_pct == pytest.approx(66.667, abs=0.05)
    assert player.headshot_pct == pytest.approx(40.0, abs=0.05)
    assert player.survival_rate == pytest.approx(33.333, abs=0.05)
    assert result.rating == pytest.approx(0.75, abs=0.005)   # Metrics 2: Opening Deaths (vorher 0.95)


# ── Die einzelnen Korrekturen, je mit ihrem Fehlerbild ───────────────

def test_adr_bleibt_gedeckelt(player):
    """Ungedeckelt lag der ADR 18 bis 47 Prozent hoeher.

    dmg_health meldet den rohen Waffenschaden: ein toedlicher Treffer auf
    ein Opfer mit 20 HP taucht als 108 auf. Faellt die Deckelung in
    _process_damage() weg, steigt die Schadenssumme deutlich.
    """
    assert player.damage == 1041
    # Obergrenze aus der Spielmechanik: mehr als 100 HP je Gegner und
    # Runde sind nicht entfernbar, bei maximal 5 Gegnern.
    assert player.damage <= 100 * 5 * player.rounds_played


def test_counter_strafing_zaehlt_alle_schuesse(player):
    """Vor der Korrektur wurde nur ueber Treffer gemessen.

    Die Quote kam aus bullet_damage.inaccuracy_move, das nur bei Treffern
    feuert - 81 Prozent der Schuesse fehlten. Die Summe aus stehenden und
    laufenden Schuessen muss daher allen Schuessen entsprechen (175), nicht
    nur den Treffern (35).
    """
    assert player.shots_standing + player.shots_running == player.shots_fired
    assert player.shots_fired == 175
    assert player.total_shots_hit == 35
    assert player.counter_strafe_score == pytest.approx(70.286, abs=0.05)


def test_counter_strafing_aufgeteilt(player):
    """Schema 7: Gewehre/SMGs auf sichtbare Gegner (Leetify-Definition) und Pistolen.

    Faellt approximate_spotted_by weg (Aufzeichnung fehlt, Spalte leer), bliebe
    der Gewehr-Wert stumm None - darum die Anzahl festhalten, nicht nur die Quote.
    """
    assert player.cs_rifle_seen_shots == 32
    assert player.cs_rifle_seen_standing == 27
    assert player.cs_pistol_shots == 11
    assert player.cs_pistol_standing == 3
    # Teilmengen aller Schuesse
    assert player.cs_rifle_seen_shots + player.cs_pistol_shots <= player.shots_fired


def test_accuracy_ohne_granaten_und_messer(player):
    """Granaten und Messer koennen keinen bullet_damage erzeugen.

    Lagen sie im Nenner, fiel die Accuracy rund zwei Punkte zu schlecht
    aus. Der Spieler wirft hier 10 Granaten (0.667 je Runde), die nicht
    unter shots_fired auftauchen duerfen.
    """
    assert player.accuracy == pytest.approx(
        player.total_shots_hit / player.shots_fired * 100, abs=0.01)
    assert player.utility_per_round == pytest.approx(0.667, abs=0.005)


def test_crosshair_median_statt_mittel(player):
    """Die Verteilung ist stark rechtsschief - hier um das Dreifache.

    Genau deshalb wird der Median bewertet: das Mittel meldet 6.5 Grad
    ("auffaellig"), der Median 2.1 ("ok"). Beide bleiben erhalten, die
    Bewertung haengt am Median.
    """
    assert player.crosshair_placement_median == pytest.approx(2.14, abs=0.01)
    assert player.crosshair_placement_avg == pytest.approx(6.46, abs=0.01)
    assert player.crosshair_placement_median < player.crosshair_placement_avg
    assert player.crosshair_placement_kills == 10
    buckets = (player.crosshair_placement_excellent,
               player.crosshair_placement_good,
               player.crosshair_placement_average,
               player.crosshair_placement_poor)
    assert buckets == (7, 1, 2, 0)
    assert sum(buckets) == player.crosshair_placement_kills


def test_fadenkreuz_beim_ersten_sehen(player):
    """Schema 5: Winkelfehler, wenn ein Gegner neu in Sicht kommt.

    Die Messung faengt Parser-Fehler ab wie die uebrigen auch - fehlte die
    Aufzeichnung des parse_ticks-Aufrufs, bliebe die Liste still leer.
    Deshalb ist hier die Anzahl festgenagelt, nicht nur der Median.
    Gegengeprueft mit der Ad-hoc-Messung vom 13.11. (15 Sichtungen).
    """
    assert len(player.first_sight_errors) == 15
    assert player.first_sight_median == pytest.approx(3.10, abs=0.01)


def test_callouts_an_den_kill_positionen(result):
    """Schema 5: Callout aus dem Nav-Mesh je Kill - Grundlage der Zonen-Auswertung.

    Fehlte last_place_name in der Aufzeichnung, faende der Parser das
    Event gar nicht und alle Kill-Positionen fehlten - daher auch die Anzahl.
    """
    kp = result.kill_positions
    assert len(kp) == 37
    assert all(k["attacker_place"] and k["victim_place"] for k in kp)
    assert {k["victim_place"] for k in kp} >= {"BombsiteA", "TopofMid"}


def test_spray_zaehlt_treffer_nicht_kills(player):
    """Frueher burst_kills/spray_kills benannt, gezaehlt wurden Treffer.

    Die Summe muss deshalb ueber den Kills liegen duerfen - hier 25
    Treffer bei 10 Kills.
    """
    assert (player.burst_hits, player.spray_hits) == (23, 2)
    assert player.burst_hits + player.spray_hits > player.kills


# ── Positionsdaten, die in den Export wandern ────────────────────────

def test_positionen_vollstaendig(result):
    """Grundlage von 2D-Karte, Utility-Karte und Demo-Sprung."""
    assert len(result.kill_positions) == 37
    assert len(result.utility_positions) == 72
    assert all("tick" in kp for kp in result.kill_positions)


def test_granatenschaden_und_wurfzeitpunkt(player, result):
    """Schema 4: HE- und Feuerschaden am Gegner, Sekunden seit Rundenstart.

    In diesem Match trafen die drei eigenen HE niemanden; das Feuer machte
    18 Schaden. Der Gesamtschaden (ADR) bleibt davon unberuehrt.
    """
    assert player.he_thrown == 3
    assert player.he_damage == 0
    assert player.fire_damage == 18
    assert player.damage == 1041
    own_he = [(u["round"], u["seconds"]) for u in result.utility_positions
              if u["type"] == "he" and u["player_id"] == player.steam_id]
    assert own_he == [(2, 17.2), (5, 8.5), (7, 9.1)]
    assert all(u["seconds"] is not None and u["seconds"] >= 0
               for u in result.utility_positions)


def test_kaufart_und_todeszeitpunkt_je_runde(result):
    """Schema 6: Grundlage von "fruehe Granate im Full Buy".

    Kaufart wie in der Economy-Auswertung (Ausruestungswert bei Freeze-Ende),
    Todessekunde ab Freeze-Ende - dieselbe Uhr wie "s" an den Granaten.
    """
    tl = result.round_timeline
    assert [e.get("buy") for e in tl].count("fullbuy") == 7
    assert tl[0]["buy"] == "pistol" and tl[12]["buy"] == "pistol"
    assert tl[3]["death_s"] == 16.9
    assert tl[1]["death_s"] is None and not tl[1]["player_died"]
