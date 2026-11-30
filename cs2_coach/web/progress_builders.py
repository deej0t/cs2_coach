"""Daten fuer Economy-IQ, Achievements, Habits, Highlights, Map-Veto/-Mastery, Warm-up und Briefing.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from ..obsidian import export_sort_key
from ..evidence import MIN_PER_GROUP, compare_rates


def _build_economy_iq(exports: list[dict], cfg: dict) -> dict:
    """Aggregate economy data across all exports for the Economy-IQ page."""
    if not exports:
        return {"has_data": False}

    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / subfolder / "exports" if vault_path else None

    cats = {"pistol": [], "eco": [], "force": [], "fullbuy": []}
    cat_meta = {
        "pistol": {"label": "Pistol", "icon": "hand", "desc": "Pistolrunden (Runde 1 & 13)", "color": "#fbbf24"},
        "eco": {"label": "Eco", "icon": "piggy-bank", "desc": "Sparrunden (<$1500 Ausruestung)", "color": "#f87171"},
        "force": {"label": "Force-Buy", "icon": "zap", "desc": "Forcekauf ($1500–$3700)", "color": "#fb923c"},
        "fullbuy": {"label": "Full-Buy", "icon": "shield", "desc": "Vollkauf (>$3700)", "color": "#4ade80"},
    }
    per_match = []  # per-match economy breakdown for trend

    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        eco = data.get("economy", {})
        if not eco:
            continue
        match_info = data.get("match", {})
        match_entry = {
            "date": match_info.get("date", "?"),
            "map": match_info.get("map", "?"),
            "result": match_info.get("result", "?"),
        }
        for cat_key in cats:
            if cat_key in eco:
                cats[cat_key].append(eco[cat_key])
                match_entry[cat_key] = eco[cat_key]
        per_match.append(match_entry)

    # Aggregate per category
    summary = {}
    for cat_key, entries in cats.items():
        if not entries:
            continue
        total_rounds = sum(e.get("rounds", 0) for e in entries)
        total_kills = sum(e.get("kills", 0) for e in entries)
        total_deaths = sum(e.get("deaths", 0) for e in entries)
        total_won = sum(e.get("rounds_won", 0) for e in entries)
        total_damage = sum(e.get("adr", 0) * e.get("rounds", 1) for e in entries)
        n_matches = len(entries)
        summary[cat_key] = {
            **cat_meta.get(cat_key, {}),
            "total_rounds": total_rounds,
            "total_kills": total_kills,
            "total_deaths": total_deaths,
            "kd": round(total_kills / max(total_deaths, 1), 2),
            "adr": round(total_damage / max(total_rounds, 1), 1),
            "win_rate": round(total_won / max(total_rounds, 1) * 100, 1),
            "rounds_won": total_won,
            "rounds_lost": total_rounds - total_won,
            "matches": n_matches,
        }

    # Best/worst category
    best_cat = max(summary, key=lambda c: summary[c]["win_rate"]) if summary else None
    worst_cat = min(summary, key=lambda c: summary[c]["win_rate"]) if summary else None

    # Per-match trend data for chart (last 20)
    trend = per_match[-20:]

    # Recommendations
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    tips = []

    # Overall eco efficiency score (weighted win rate)
    total_rounds_all = sum(s["total_rounds"] for s in summary.values())
    eco_iq = round(sum(s["win_rate"] * s["total_rounds"] for s in summary.values()) / max(total_rounds_all, 1), 1) if summary else 0

    return {
        "has_data": True,
        "summary": summary,
        "best_cat": best_cat,
        "worst_cat": worst_cat,
        "trend": trend,
        "tips": tips,
        "eco_iq": eco_iq,
        "total_rounds": total_rounds_all,
        "total_matches": len(per_match),
    }


def _build_achievements(exports: list[dict], cfg: dict) -> dict:
    """Build achievement data from all exports (reads full JSONs for multikills)."""
    if not exports:
        return {"unlocked": [], "locked": [], "total": 0, "earned": 0, "points": 0, "max_points": 0}

    # Read full export JSONs for multikill / round_timeline data
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    full_exports = []
    if export_dir and export_dir.exists():
        for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
            try:
                full_exports.append(json.loads(f.read_text(encoding="utf-8")))
            except Exception:
                pass

    # Aggregate stats
    n = len(exports)
    total_kills = sum(e["kills"] for e in exports)
    total_assists = sum(e.get("assists", 0) for e in exports)
    total_clutch_wins = sum(e.get("clutch_wins", 0) for e in exports)
    wins = sum(1 for e in exports if e["result"] == "Sieg")
    max_kills = max((e["kills"] for e in exports), default=0)
    max_rating = max((e["rating"] for e in exports), default=0)
    max_adr = max((e["adr"] for e in exports), default=0)
    max_hs = max((e["hs_pct"] for e in exports), default=0)
    maps_played = set(e["map"] for e in exports)

    # Multikills from full exports
    total_3k = sum(d.get("player", {}).get("multikills", {}).get("3k", 0) for d in full_exports)
    total_4k = sum(d.get("player", {}).get("multikills", {}).get("4k", 0) for d in full_exports)
    total_5k = sum(d.get("player", {}).get("multikills", {}).get("5k", 0) for d in full_exports)
    total_2k = sum(d.get("player", {}).get("multikills", {}).get("2k", 0) for d in full_exports)

    # Win/loss streaks
    best_win_streak = 0
    cur = 0
    for e in sorted(exports, key=lambda x: x["date"]):
        if e["result"] == "Sieg":
            cur += 1
            best_win_streak = max(best_win_streak, cur)
        else:
            cur = 0

    # KAST streaks
    kast_70_streak = 0
    best_kast_70 = 0
    for e in sorted(exports, key=lambda x: x["date"]):
        if e.get("kast", 0) >= 70:
            kast_70_streak += 1
            best_kast_70 = max(best_kast_70, kast_70_streak)
        else:
            kast_70_streak = 0

    # Rating above 1.0 streak
    rating_streak = 0
    best_rating_streak = 0
    for e in sorted(exports, key=lambda x: x["date"]):
        if e.get("rating", 0) >= 1.0:
            rating_streak += 1
            best_rating_streak = max(best_rating_streak, rating_streak)
        else:
            rating_streak = 0

    # Has a 13-0 or 0-13?
    has_shutout_win = any(
        d.get("match", {}).get("score_own", 0) >= 13 and d.get("match", {}).get("score_enemy", 0) == 0
        for d in full_exports
    )

    # Flawless match (0 deaths)
    has_flawless = any(e["deaths"] == 0 for e in exports)

    # 30-bomb, 40-bomb
    has_30_bomb = max_kills >= 30
    has_40_bomb = max_kills >= 40

    # Session days (unique dates)
    unique_dates = set(e["date"][:10] for e in exports)
    days_played = len(unique_dates)

    # Define all achievements
    categories = {
        "Erste Schritte": "rocket",
        "Aim": "crosshair",
        "Consistency": "shield-check",
        "Clutch & Impact": "zap",
        "Grind": "flame",
        "Spezial": "sparkles",
    }

    all_achievements = [
        # Erste Schritte
        {"id": "first_match", "name": "Erste Analyse", "desc": "Analysiere dein erstes Match", "cat": "Erste Schritte", "tier": "bronze", "pts": 10, "check": n >= 1},
        {"id": "five_matches", "name": "Warm gelaufen", "desc": "5 Matches analysiert", "cat": "Erste Schritte", "tier": "bronze", "pts": 10, "check": n >= 5},
        {"id": "ten_matches", "name": "Datensammler", "desc": "10 Matches analysiert", "cat": "Erste Schritte", "tier": "silber", "pts": 20, "check": n >= 10},
        {"id": "twenty_five", "name": "Statistik-Nerd", "desc": "25 Matches analysiert", "cat": "Erste Schritte", "tier": "gold", "pts": 30, "check": n >= 25},
        {"id": "fifty_matches", "name": "Datenkoenig", "desc": "50 Matches analysiert", "cat": "Erste Schritte", "tier": "platin", "pts": 50, "check": n >= 50},
        {"id": "hundred_matches", "name": "Analyst", "desc": "100 Matches analysiert", "cat": "Erste Schritte", "tier": "diamant", "pts": 100, "check": n >= 100},
        {"id": "first_win", "name": "Erster Sieg", "desc": "Gewinne dein erstes Match", "cat": "Erste Schritte", "tier": "bronze", "pts": 10, "check": wins >= 1},

        # Aim
        {"id": "thirty_bomb", "name": "30-Bombe", "desc": "30+ Kills in einem Match", "cat": "Aim", "tier": "silber", "pts": 30, "check": has_30_bomb},
        {"id": "forty_bomb", "name": "40-Bombe", "desc": "40+ Kills in einem Match", "cat": "Aim", "tier": "diamant", "pts": 80, "check": has_40_bomb},
        {"id": "hs_machine", "name": "Headshot-Maschine", "desc": "60%+ HS in einem Match", "cat": "Aim", "tier": "gold", "pts": 40, "check": max_hs >= 60},
        {"id": "triple_kill", "name": "Triple Kill", "desc": "Erste 3K-Runde", "cat": "Aim", "tier": "bronze", "pts": 10, "check": total_3k >= 1},
        {"id": "triple_master", "name": "Triple-Meister", "desc": "10 3K-Runden insgesamt", "cat": "Aim", "tier": "silber", "pts": 25, "check": total_3k >= 10},
        {"id": "quad_kill", "name": "Quad Kill", "desc": "Erste 4K-Runde", "cat": "Aim", "tier": "silber", "pts": 25, "check": total_4k >= 1},
        {"id": "quad_master", "name": "Quad-Meister", "desc": "5 4K-Runden insgesamt", "cat": "Aim", "tier": "gold", "pts": 50, "check": total_4k >= 5},
        {"id": "ace", "name": "ACE!", "desc": "Alle 5 Gegner in einer Runde eliminiert", "cat": "Aim", "tier": "platin", "pts": 75, "check": total_5k >= 1},
        {"id": "kill_century", "name": "100 Kills", "desc": "Insgesamt 100 Kills", "cat": "Aim", "tier": "bronze", "pts": 10, "check": total_kills >= 100},
        {"id": "kill_500", "name": "500 Kills", "desc": "Insgesamt 500 Kills", "cat": "Aim", "tier": "silber", "pts": 25, "check": total_kills >= 500},
        {"id": "kill_1000", "name": "1000 Kills", "desc": "Insgesamt 1000 Kills", "cat": "Aim", "tier": "gold", "pts": 50, "check": total_kills >= 1000},

        # Consistency
        {"id": "kast_70_5", "name": "Konsistent", "desc": "5 Spiele in Folge KAST > 70%", "cat": "Consistency", "tier": "silber", "pts": 30, "check": best_kast_70 >= 5},
        {"id": "kast_70_10", "name": "Fels in der Brandung", "desc": "10 Spiele in Folge KAST > 70%", "cat": "Consistency", "tier": "gold", "pts": 50, "check": best_kast_70 >= 10},
        {"id": "rating_1_5", "name": "Ueberdurchschnittlich", "desc": "5 Spiele in Folge Rating >= 1.0", "cat": "Consistency", "tier": "silber", "pts": 30, "check": best_rating_streak >= 5},
        {"id": "rating_1_10", "name": "Leistungstraeger", "desc": "10 Spiele in Folge Rating >= 1.0", "cat": "Consistency", "tier": "gold", "pts": 50, "check": best_rating_streak >= 10},
        {"id": "rating_high", "name": "MVP", "desc": "Rating 1.30+ in einem Match", "cat": "Consistency", "tier": "gold", "pts": 40, "check": max_rating >= 1.30},
        {"id": "adr_100", "name": "Damage Dealer", "desc": "ADR 100+ in einem Match", "cat": "Consistency", "tier": "silber", "pts": 25, "check": max_adr >= 100},

        # Clutch & Impact
        {"id": "first_clutch", "name": "Clutch-Spieler", "desc": "Gewinne deinen ersten Clutch", "cat": "Clutch & Impact", "tier": "bronze", "pts": 15, "check": total_clutch_wins >= 1},
        {"id": "clutch_5", "name": "Nervenstark", "desc": "5 Clutches insgesamt gewonnen", "cat": "Clutch & Impact", "tier": "silber", "pts": 30, "check": total_clutch_wins >= 5},
        {"id": "clutch_10", "name": "Clutch-Koenig", "desc": "10 Clutches insgesamt gewonnen", "cat": "Clutch & Impact", "tier": "gold", "pts": 50, "check": total_clutch_wins >= 10},
        {"id": "clutch_25", "name": "Clutch-Legende", "desc": "25 Clutches insgesamt gewonnen", "cat": "Clutch & Impact", "tier": "platin", "pts": 75, "check": total_clutch_wins >= 25},
        {"id": "multikill_50", "name": "Multi-Kill-Maschine", "desc": "50 Multi-Kill-Runden (2K+)", "cat": "Clutch & Impact", "tier": "gold", "pts": 40, "check": (total_2k + total_3k + total_4k + total_5k) >= 50},
        {"id": "shutout", "name": "Shutout", "desc": "Gewinne 13:0", "cat": "Clutch & Impact", "tier": "platin", "pts": 60, "check": has_shutout_win},

        # Grind
        {"id": "win_streak_3", "name": "Auf dem Weg", "desc": "3 Siege in Folge", "cat": "Grind", "tier": "bronze", "pts": 15, "check": best_win_streak >= 3},
        {"id": "win_streak_5", "name": "Heisse Phase", "desc": "5 Siege in Folge", "cat": "Grind", "tier": "silber", "pts": 30, "check": best_win_streak >= 5},
        {"id": "win_streak_10", "name": "Unaufhaltbar", "desc": "10 Siege in Folge", "cat": "Grind", "tier": "platin", "pts": 60, "check": best_win_streak >= 10},
        {"id": "five_maps", "name": "Kartograph", "desc": "5 verschiedene Maps gespielt", "cat": "Grind", "tier": "silber", "pts": 20, "check": len(maps_played) >= 5},
        {"id": "seven_maps", "name": "Globetrotter", "desc": "7 verschiedene Maps gespielt", "cat": "Grind", "tier": "gold", "pts": 35, "check": len(maps_played) >= 7},
        {"id": "days_7", "name": "Wochenspieler", "desc": "An 7 verschiedenen Tagen gespielt", "cat": "Grind", "tier": "silber", "pts": 20, "check": days_played >= 7},
        {"id": "days_30", "name": "Monatsspieler", "desc": "An 30 verschiedenen Tagen gespielt", "cat": "Grind", "tier": "gold", "pts": 40, "check": days_played >= 30},

        # Spezial
        {"id": "flawless", "name": "Unverwundbar", "desc": "0 Tode in einem Match", "cat": "Spezial", "tier": "diamant", "pts": 100, "check": has_flawless},
        {"id": "assist_king", "name": "Team-Player", "desc": "100 Assists insgesamt", "cat": "Spezial", "tier": "silber", "pts": 25, "check": total_assists >= 100},
    ]

    # Tier styling
    tier_colors = {
        "bronze": {"bg": "rgba(205,127,50,0.12)", "border": "rgba(205,127,50,0.3)", "color": "#cd7f32"},
        "silber": {"bg": "rgba(192,192,192,0.12)", "border": "rgba(192,192,192,0.3)", "color": "#c0c0c0"},
        "gold": {"bg": "rgba(255,215,0,0.12)", "border": "rgba(255,215,0,0.3)", "color": "#ffd700"},
        "platin": {"bg": "rgba(110,200,230,0.12)", "border": "rgba(110,200,230,0.3)", "color": "#6ec8e6"},
        "diamant": {"bg": "rgba(185,142,255,0.12)", "border": "rgba(185,142,255,0.3)", "color": "#b98eff"},
    }

    unlocked = []
    locked = []
    for a in all_achievements:
        a["tier_style"] = tier_colors.get(a["tier"], tier_colors["bronze"])
        if a["check"]:
            unlocked.append(a)
        else:
            locked.append(a)

    total_pts = sum(a["pts"] for a in all_achievements)
    earned_pts = sum(a["pts"] for a in unlocked)

    return {
        "unlocked": unlocked,
        "locked": locked,
        "total": len(all_achievements),
        "earned": len(unlocked),
        "points": earned_pts,
        "max_points": total_pts,
        "categories": categories,
        "tier_colors": tier_colors,
        # Stats for progress display
        "stats": {
            "matches": n,
            "kills": total_kills,
            "wins": wins,
            "clutch_wins": total_clutch_wins,
            "best_streak": best_win_streak,
            "maps": len(maps_played),
            "days": days_played,
            "multikills_3k": total_3k,
            "multikills_4k": total_4k,
            "multikills_5k": total_5k,
        },
    }


def _build_habit_tracker(exports: list[dict]) -> dict:
    """Build habit tracking data from exports — trends of key behavioral metrics."""
    if len(exports) < 2:
        return {"has_data": False, "habits": [], "data_points": []}

    # Sort chronologically (exports come newest-first)
    chronological = sorted(exports, key=lambda x: x["date"])

    # Define habits to track
    habit_defs = [
        {
            "id": "hs_pct", "name": "Headshot %", "key": "hs_pct", "unit": "%",
            "good_direction": "up", "target": 50,
            "tip_low": "Crosshair hoeher halten. Prefire-Maps spielen.",
            "tip_high": "Starke Headshots — halte das Niveau.",
        },
        {
            "id": "kast", "name": "KAST %", "key": "kast", "unit": "%",
            "good_direction": "up", "target": 70,
            "tip_low": "Mehr Trades, Assists und Survival-Runden. Nicht sinnlos sterben.",
            "tip_high": "Du bist konstant involviert — weiter so.",
        },
        {
            "id": "utility", "name": "Utility/Runde", "key": "utility_per_round", "unit": "",
            "good_direction": "up", "target": 2.0,
            "tip_low": "Kaufe Nades und wirf sie! 2-3 Standard-Lineups pro Map lernen.",
            "tip_high": "Gute Utility-Nutzung.",
        },
        {
            "id": "counter_strafe", "name": "Counter-Strafe", "key": "counter_strafe", "unit": "%",
            "good_direction": "up", "target": 85,
            "tip_low": "Uebe Counter-Strafing auf YPRAC Movement Maps.",
            "tip_high": "Dein Counter-Strafing ist stark.",
        },
        {
            "id": "crosshair", "name": "Crosshair Placement", "key": "crosshair_placement", "unit": "°",
            "good_direction": "down", "target": 8,
            "tip_low": "Crosshair auf Kopfhoehe der Angles halten. Prefire-Maps ueben.",
            "tip_high": "Exzellentes Crosshair Placement.",
        },
        {
            "id": "survival", "name": "Survival Rate", "key": "survival_rate", "unit": "%",
            "good_direction": "up", "target": 40,
            "tip_low": "Weniger unnoetige Peeks. Lerne wann du dich zurueckziehen solltest.",
            "tip_high": "Du ueberlebst haeufig — gutes Positionsspiel.",
        },
        {
            "id": "opening_death_rate", "name": "Opening Death Rate", "key": "_opening_death_rate", "unit": "%",
            "good_direction": "down", "target": 15,
            "tip_low": "Zu oft erster Tod. Weniger aggressive Dry-Peeks, mehr Utility vorher.",
            "tip_high": "Du stirbst selten als Erster — gutes Timing.",
        },
        {
            "id": "adr", "name": "ADR", "key": "adr", "unit": "",
            "good_direction": "up", "target": 80,
            "tip_low": "Mehr Fights nehmen, mehr Impact-Damage pro Runde.",
            "tip_high": "Starker Damage-Output.",
        },
    ]

    habits_out = []
    for hd in habit_defs:
        values = []
        labels = []
        for e in chronological:
            if hd["key"] == "_opening_death_rate":
                total_rounds = e.get("deaths", 1) + (e.get("kills", 0) // 2)  # rough approx
                opening_deaths = e.get("opening_deaths", 0) or e.get("deaths_early", 0)
                total_rounds = max(e.get("kills", 0) + e.get("deaths", 0), 1)
                val = round(opening_deaths / max(total_rounds, 1) * 100, 1) if total_rounds else 0
            else:
                val = e.get(hd["key"], 0) or 0
            values.append(round(val, 1))
            labels.append(e["date"][:10])

        if not values:
            continue

        current = values[-1]
        avg_all = round(sum(values) / len(values), 1)
        avg_last5 = round(sum(values[-5:]) / len(values[-5:]), 1) if len(values) >= 5 else avg_all
        avg_first5 = round(sum(values[:5]) / len(values[:5]), 1) if len(values) >= 5 else avg_all

        # Trend: compare last 5 to first 5
        if len(values) >= 5:
            trend_val = round(avg_last5 - avg_first5, 1)
        else:
            trend_val = 0

        # Is this improving?
        if hd["good_direction"] == "up":
            improving = trend_val > 0.5
            worsening = trend_val < -0.5
            at_target = current >= hd["target"]
        else:
            improving = trend_val < -0.5
            worsening = trend_val > 0.5
            at_target = current <= hd["target"]

        tip = hd["tip_high"] if at_target else hd["tip_low"]

        habits_out.append({
            "id": hd["id"],
            "name": hd["name"],
            "unit": hd["unit"],
            "current": current,
            "avg": avg_all,
            "avg_last5": avg_last5,
            "target": hd["target"],
            "at_target": at_target,
            "trend": trend_val,
            "improving": improving,
            "worsening": worsening,
            "good_direction": hd["good_direction"],
            "tip": tip,
            "data_points": values,
            "labels": labels,
        })

    return {
        "has_data": True,
        "habits": habits_out,
        "match_count": len(chronological),
    }


def _build_highlights(cfg: dict) -> dict:
    """Build round highlights across all matches from full export JSONs."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False, "matches": [], "totals": {}}

    all_matches = []
    totals = {"hero": 0, "impact": 0, "invisible": 0, "survivor": 0, "entry": 0, "eco_hero": 0, "total_rounds": 0}

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        match = data.get("match", {})
        player = data.get("player", {})
        timeline = data.get("round_timeline", [])

        if not timeline:
            continue

        # Determine eco/pistol round numbers from economy data
        pistol_rounds = {1, match.get("total_rounds", 24) // 2 + 1} if match.get("total_rounds") else {1, 13}

        classified = []
        for rd in timeline:
            rnum = rd.get("round", 0)
            kills = rd.get("player_kills", 0)
            died = rd.get("player_died", False)
            won = rd.get("won", False)
            early = rd.get("died_early", False)
            events = rd.get("events", [])
            side = rd.get("side", "?")

            kill_events = [e for e in events if e.get("type") == "kill"]

            # First kill in round? (check if first event is a kill by player)
            is_entry = len(kill_events) > 0 and events and events[0].get("type") == "kill"

            # Classify
            tags = []
            if kills >= 3 and won:
                tags.append("hero")
                totals["hero"] += 1
            if kills >= 1 and is_entry and won:
                tags.append("impact")
                totals["impact"] += 1
            if kills == 0 and died and not won:
                tags.append("invisible")
                totals["invisible"] += 1
            if not died and won:
                tags.append("survivor")
                totals["survivor"] += 1
            if is_entry:
                tags.append("entry")
                totals["entry"] += 1
            if kills >= 1 and rnum in pistol_rounds:
                tags.append("eco_hero")
                totals["eco_hero"] += 1

            totals["total_rounds"] += 1

            # Weapon info from kill events
            weapons = [k.get("weapon", "?") for k in kill_events]
            headshots = sum(1 for k in kill_events if k.get("headshot", False))

            classified.append({
                "round": rnum,
                "side": side,
                "won": won,
                "kills": kills,
                "died": died,
                "early": early,
                "tags": tags,
                "weapons": weapons,
                "headshots": headshots,
                "events": events,
            })

        # Match-level highlights
        hero_rounds = [r for r in classified if "hero" in r["tags"]]
        impact_rounds = [r for r in classified if "impact" in r["tags"]]
        invisible_rounds = [r for r in classified if "invisible" in r["tags"]]

        all_matches.append({
            "date": match.get("date", "?"),
            "map": match.get("map", "?"),
            "score": f"{match.get('score_own', '?')}:{match.get('score_enemy', '?')}",
            "result": match.get("result", "?"),
            "rating": player.get("rating", 0),
            "kills": player.get("kills", 0),
            "deaths": player.get("deaths", 0),
            "rounds": classified,
            "hero_count": len(hero_rounds),
            "impact_count": len(impact_rounds),
            "invisible_count": len(invisible_rounds),
            "filename": f.name,
        })

    return {
        "has_data": bool(all_matches),
        "matches": all_matches[:20],  # last 20 matches
        "totals": totals,
    }


def _build_map_veto(map_stats: list[dict], exports: list[dict]) -> dict:
    """Build map veto recommendations from map stats."""
    if not map_stats:
        return {"has_data": False, "picks": [], "bans": [], "maps": []}

    # Pick/Ban nur, wenn die Siegquote einer Map belastbar von deinen
    # uebrigen Maps abweicht. Frueher reichten WR >= 55 % und Rating >= 1.0
    # fuer "Pick" bzw. WR < 40 % fuer "Ban" - bei 6 Matches auf einer Map
    # ist das Rauschen. Die auffaelligste von k Maps ist eine Auswahl aus k
    # Kandidaten, deshalb comparisons=k.
    all_wins = sum(m["wins"] for m in map_stats)
    all_n = sum(m["matches"] for m in map_stats)
    tested = sum(1 for m in map_stats
                 if m["matches"] >= MIN_PER_GROUP and all_n - m["matches"] >= MIN_PER_GROUP)

    # Enrich with side splits and trends
    enriched = []
    for ms in map_stats:
        map_name = ms["map"]
        map_exports = [e for e in exports if e.get("map") == map_name]

        # CT/T side performance
        ct_kills = sum(e.get("ct_kills", 0) for e in map_exports)
        ct_deaths = sum(e.get("ct_deaths", 0) for e in map_exports)
        t_kills = sum(e.get("t_kills", 0) for e in map_exports)
        t_deaths = sum(e.get("t_deaths", 0) for e in map_exports)
        ct_kd = round(ct_kills / max(ct_deaths, 1), 2)
        t_kd = round(t_kills / max(t_deaths, 1), 2)

        # Recent form (last 5 on this map)
        recent = map_exports[:5]
        recent_wins = sum(1 for e in recent if e.get("result") == "Sieg")
        recent_rating = round(sum(e.get("rating", 0) for e in recent) / max(len(recent), 1), 2)

        # Compute a composite score for ranking
        # Weight: 40% win_rate, 30% rating, 15% recent form, 15% K/D
        composite = (
            ms["win_rate"] * 0.4
            + ms["avg_rating"] * 30 * 0.3
            + (recent_wins / max(len(recent), 1) * 100) * 0.15
            + min(ms["avg_kd"], 2.0) * 50 * 0.15
        )

        cmp = compare_rates(ms["wins"], ms["matches"], all_wins - ms["wins"], all_n - ms["matches"],
                            comparisons=max(tested, 1))
        rec_type = "neutral"
        if cmp is None:
            rec = f"Zu wenige Matches für ein Urteil (mindestens {MIN_PER_GROUP})"
        elif cmp.a_better:
            rec, rec_type = f"Siegquote belastbar höher als auf deinen übrigen Maps ({cmp.note()})", "pick"
        elif cmp.b_better:
            rec, rec_type = f"Siegquote belastbar niedriger als auf deinen übrigen Maps ({cmp.note()})", "ban"
        else:
            rec = f"Nicht von deinen übrigen Maps unterscheidbar ({cmp.note()})"

        stronger_side = "CT" if ct_kd > t_kd else ("T" if t_kd > ct_kd else "Ausgeglichen")

        enriched.append({
            **ms,
            "ct_kd": ct_kd,
            "t_kd": t_kd,
            "ct_kills": ct_kills,
            "ct_deaths": ct_deaths,
            "t_kills": t_kills,
            "t_deaths": t_deaths,
            "stronger_side": stronger_side,
            "recent_wins": recent_wins,
            "recent_total": len(recent),
            "recent_rating": recent_rating,
            "composite": composite,
            "recommendation": rec,
            "rec_type": rec_type,
        })

    # Sort by composite score
    ranked = sorted(enriched, key=lambda x: -x["composite"])

    # Top picks and bans
    picks = [m for m in ranked if m["rec_type"] == "pick"]
    bans = [m for m in ranked if m["rec_type"] == "ban"]

    return {
        "has_data": True,
        "maps": ranked,
        "picks": picks,
        "bans": bans,
    }


def _build_map_mastery(exports: list[dict], map_stats: list[dict]) -> dict:
    """Build per-map mastery profiles with radar charts."""
    if not map_stats:
        return {"has_data": False}

    by_map: dict[str, list[dict]] = {}
    for e in exports:
        by_map.setdefault(e.get("map", "?"), []).append(e)

    def _safe_avg(lst):
        return sum(lst) / len(lst) if lst else 0

    global_avg = {
        "rating": _safe_avg([e.get("rating", 0) for e in exports if e.get("rating")]),
        "adr": _safe_avg([e.get("adr", 0) for e in exports if e.get("adr")]),
        "kd": _safe_avg([e.get("kd", 0) for e in exports if e.get("kd")]),
        "kast": _safe_avg([e.get("kast", 0) for e in exports if e.get("kast")]),
    }

    def _norm_score(val, metric):
        ranges = {
            "rating": (0.5, 1.4), "adr": (40, 140), "kd": (0.4, 2.0),
            "kast": (40, 90), "crosshair": (30, 3),
            "counter_strafe": (50, 95), "utility": (0.3, 3.0),
            "win_rate": (0, 100),
        }
        lo, hi = ranges.get(metric, (0, 100))
        if metric == "crosshair":
            pct = (lo - val) / (lo - hi) * 100 if lo != hi else 50
        else:
            pct = (val - lo) / (hi - lo) * 100 if hi != lo else 50
        return max(0, min(100, round(pct)))

    radar_labels = ["Win-Rate", "Rating", "ADR", "K/D", "KAST", "Crosshair", "Utility"]

    maps_result = []
    for ms in map_stats:
        map_name = ms["map"]
        map_exports = by_map.get(map_name, [])
        n = len(map_exports)
        if n == 0:
            continue

        avg_rating = _safe_avg([e.get("rating", 0) for e in map_exports if e.get("rating")])
        avg_adr = _safe_avg([e.get("adr", 0) for e in map_exports if e.get("adr")])
        avg_kd = _safe_avg([e.get("kd", 0) for e in map_exports if e.get("kd")])
        avg_kast = _safe_avg([e.get("kast", 0) for e in map_exports if e.get("kast")])
        avg_cp = _safe_avg([e.get("crosshair_placement", 0) for e in map_exports if e.get("crosshair_placement")])
        avg_cs = _safe_avg([e.get("counter_strafe", 0) for e in map_exports if e.get("counter_strafe")])
        avg_util = _safe_avg([e.get("utility_per_round", 0) for e in map_exports if e.get("utility_per_round")])

        clutch_wins = sum(e.get("clutch_wins", 0) for e in map_exports)
        clutch_attempts = sum(e.get("clutch_attempts", 0) for e in map_exports)
        clutch_rate = round(clutch_wins / clutch_attempts * 100, 1) if clutch_attempts else 0

        od_wins = sum(e.get("opening_kills", 0) for e in map_exports)
        od_losses = sum(e.get("opening_deaths", 0) for e in map_exports)
        od_total = od_wins + od_losses
        opening_wr = round(od_wins / od_total * 100, 1) if od_total else 0

        radar_scores = [
            _norm_score(ms["win_rate"], "win_rate"),
            _norm_score(avg_rating, "rating"),
            _norm_score(avg_adr, "adr"),
            _norm_score(avg_kd, "kd"),
            _norm_score(avg_kast, "kast"),
            _norm_score(avg_cp, "crosshair"),
            _norm_score(avg_util, "utility"),
        ]

        mastery = round(
            radar_scores[0] * 0.25 +
            radar_scores[1] * 0.20 +
            radar_scores[2] * 0.15 +
            radar_scores[3] * 0.15 +
            radar_scores[4] * 0.10 +
            radar_scores[5] * 0.08 +
            radar_scores[6] * 0.07
        )

        deltas = {
            "rating": round(avg_rating - global_avg["rating"], 2),
            "adr": round(avg_adr - global_avg["adr"], 1),
            "kd": round(avg_kd - global_avg["kd"], 2),
            "kast": round(avg_kast - global_avg["kast"], 1),
        }

        recent = map_exports[:5]
        recent_rating = _safe_avg([e.get("rating", 0) for e in recent if e.get("rating")])
        trend = round(recent_rating - avg_rating, 2) if recent else 0

        dim_names = ["Win-Rate", "Rating", "ADR", "K/D", "KAST", "Crosshair", "Utility"]
        weakest_idx = radar_scores.index(min(radar_scores))
        weakest_dim = dim_names[weakest_idx]

        maps_result.append({
            "map": map_name,
            "matches": n,
            "mastery": mastery,
            "radar_scores": radar_scores,
            "win_rate": ms["win_rate"],
            "avg_rating": round(avg_rating, 2),
            "avg_adr": round(avg_adr, 1),
            "avg_kd": round(avg_kd, 2),
            "avg_kast": round(avg_kast, 1),
            "avg_crosshair": round(avg_cp, 1),
            "avg_counter_strafe": round(avg_cs, 0),
            "avg_utility": round(avg_util, 2),
            "clutch_rate": clutch_rate,
            "clutch_wins": clutch_wins,
            "clutch_attempts": clutch_attempts,
            "opening_wr": opening_wr,
            "opening_wins": od_wins,
            "opening_total": od_total,
            "deltas": deltas,
            "trend": trend,
            "weakest_dim": weakest_dim,
        })

    maps_result.sort(key=lambda x: -x["mastery"])

    return {
        "has_data": True,
        "maps": maps_result,
        "radar_labels": radar_labels,
    }


def _build_warmup(exports: list[dict], map_stats: list[dict]) -> dict:
    """Build personalized warm-up protocol based on recent weaknesses."""
    if len(exports) < 3:
        return {"has_data": False, "exercises": [], "focus": "", "duration": 0}

    last5 = exports[:5]
    avg = lambda key: round(sum(e.get(key, 0) for e in last5) / len(last5), 1)

    avg_hs = avg("hs_pct")
    avg_cs = avg("counter_strafe")
    avg_xh = avg("crosshair_placement")
    avg_util = avg("utility_per_round")
    avg_adr = avg("adr")
    avg_kast = avg("kast")
    avg_survival = avg("survival_rate")

    # Identify weaknesses and build exercises
    exercises = []

    # Aim / HS%
    if avg_hs < 45:
        severity = "hoch" if avg_hs < 35 else "mittel"
        exercises.append({
            "id": "aim", "name": "Aim Training", "duration": 5,
            "icon": "crosshair",
            "severity": severity,
            "metric": f"HS% = {avg_hs}%",
            "target": "Ziel: > 45%",
            "steps": [
                "Aim Botz: 100 Kills nur Kopf (AK + M4)",
                "Fokus auf One-Taps, nicht Spray",
                "Langsam anfangen, dann Speed steigern",
            ],
            "workshop": [
                {"name": "Aim Botz", "desc": "Klassisches Aim-Training mit Bots"},
                {"name": "Fast Aim / Reflex Training", "desc": "Schnelle Zielerfassung"},
            ],
        })

    # Counter-Strafe
    if avg_cs < 82:
        severity = "hoch" if avg_cs < 70 else "mittel"
        exercises.append({
            "id": "counterstafe", "name": "Counter-Strafe", "duration": 5,
            "icon": "move",
            "severity": severity,
            "metric": f"Counter-Strafe = {avg_cs}%",
            "target": "Ziel: > 85%",
            "steps": [
                "YPRAC Movement Map: Strafe-Shoot Drills",
                "A-D-Shoot Rhythmus verinnerlichen",
                "Bewusst vor jedem Shot stoppen",
            ],
            "workshop": [
                {"name": "YPRAC Movement", "desc": "Counter-Strafe & Movement Drills"},
                {"name": "Strafe Training", "desc": "A-D-Shoot Mechanik ueben"},
            ],
        })

    # Crosshair Placement
    if avg_xh > 10:
        severity = "hoch" if avg_xh > 18 else "mittel"
        exercises.append({
            "id": "crosshair", "name": "Crosshair Placement", "duration": 5,
            "icon": "target",
            "severity": severity,
            "metric": f"Crosshair = {avg_xh}°",
            "target": "Ziel: < 8°",
            "steps": [
                "Prefire-Map deiner haeufigsten Map laden",
                "Auf Kopfhoehe durch die Map laufen",
                "Jeden Winkel bewusst pre-aimen",
            ],
            "workshop": [
                {"name": "Prefire Maps", "desc": "Prefire-Practice fuer jede Map"},
                {"name": "YPRAC Prefire", "desc": "Gezielte Prefire-Uebungen"},
            ],
        })

    # Utility
    if avg_util < 1.5:
        severity = "hoch" if avg_util < 1.0 else "mittel"
        exercises.append({
            "id": "utility", "name": "Utility Training", "duration": 5,
            "icon": "flame",
            "severity": severity,
            "metric": f"Utility = {avg_util}/Runde",
            "target": "Ziel: > 2.0/Runde",
            "steps": [
                "3 Smoke-Lineups fuer deine beste Map lernen",
                "2 Flash-Spots fuer Entry/Retake",
                "1 Molotov-Lineup pro Map-Seite",
            ],
            "workshop": [
                {"name": "Smoke/Flash Practice", "desc": "Lineup-Training"},
                {"name": "YPRAC Utility", "desc": "Utility-Uebungen pro Map"},
            ],
        })

    # Spray Control (if ADR is low, spray might be an issue)
    if avg_adr < 75:
        exercises.append({
            "id": "spray", "name": "Spray Control", "duration": 5,
            "icon": "zap",
            "severity": "mittel",
            "metric": f"ADR = {avg_adr}",
            "target": "Ziel: > 80 ADR",
            "steps": [
                "Recoil Master: AK-47 Spray 50x",
                "Recoil Master: M4A4/M4A1-S Spray 50x",
                "Dann: Spray-Transfer auf 2 Ziele",
            ],
            "workshop": [
                {"name": "Recoil Master", "desc": "Spray-Pattern Training"},
            ],
        })

    # If survival is very low, add positioning exercise
    if avg_survival < 30:
        exercises.append({
            "id": "positioning", "name": "Positioning Review", "duration": 3,
            "icon": "shield",
            "severity": "mittel",
            "metric": f"Survival = {avg_survival}%",
            "target": "Ziel: > 35%",
            "steps": [
                "Letzte 2 Demos kurz reviewen: Wo bist du gestorben?",
                "Alternative Positionen finden",
                "Regel: Immer einen Rueckzugsweg haben",
            ],
            "workshop": [],
        })

    # Always add a quick deathmatch warm-up
    exercises.append({
        "id": "dm", "name": "Deathmatch", "duration": 5,
        "icon": "swords",
        "severity": "standard",
        "metric": "Aufwaermen",
        "target": "5 Minuten FFA DM",
        "steps": [
            "FFA Deathmatch mit AK/M4",
            "Nur Kopf zielen, nicht sprayen",
            "Fokus: Crosshair auf Kopfhoehe halten",
        ],
        "workshop": [],
    })

    total_duration = sum(ex["duration"] for ex in exercises)

    # Determine focus area
    weaknesses = []
    if avg_hs < 45:
        weaknesses.append(("Aim", avg_hs, "HS%"))
    if avg_cs < 82:
        weaknesses.append(("Counter-Strafe", avg_cs, "%"))
    if avg_xh > 10:
        weaknesses.append(("Crosshair Placement", avg_xh, "°"))
    if avg_util < 1.5:
        weaknesses.append(("Utility", avg_util, "/R"))

    focus = weaknesses[0][0] if weaknesses else "Allgemeines Aufwaermen"

    # Next map suggestion (most played recently)
    from collections import Counter
    recent_maps = Counter(e["map"] for e in last5)
    likely_map = recent_maps.most_common(1)[0][0] if recent_maps else ""

    # Map-specific tip
    map_tip = ""
    for ms in map_stats:
        if ms["map"] == likely_map:
            if ms["win_rate"] < 45:
                map_tip = f"Deine Win-Rate auf {likely_map} ist nur {ms['win_rate']}% — ueberleg ob du veto'st."
            elif ms["avg_rating"] < 0.85:
                map_tip = f"Dein Rating auf {likely_map} ist {ms['avg_rating']} — Prefire-Map fuer {likely_map} ueben."
            else:
                map_tip = f"{likely_map} ist eine deiner staerkeren Maps ({ms['win_rate']}% WR, {ms['avg_rating']} Rating)."
            break

    return {
        "has_data": True,
        "exercises": exercises,
        "focus": focus,
        "duration": total_duration,
        "weaknesses": weaknesses,
        "likely_map": likely_map,
        "map_tip": map_tip,
        "stats": {
            "hs": avg_hs, "cs": avg_cs, "xh": avg_xh,
            "util": avg_util, "adr": avg_adr, "kast": avg_kast,
            "survival": avg_survival,
        },
    }


def _build_briefing(map_name: str | None, exports: list[dict], map_stats: list[dict]) -> dict:
    """Build pre-match briefing for a specific map."""
    available_maps = sorted(set(e["map"] for e in exports))
    if not available_maps:
        return {"has_data": False, "map": None, "maps": []}

    if not map_name:
        map_name = available_maps[0]

    map_exports = [e for e in exports if e["map"] == map_name]
    if not map_exports:
        return {"has_data": False, "map": map_name, "maps": available_maps}

    # Find map stats
    ms = None
    for s in map_stats:
        if s["map"] == map_name:
            ms = s
            break

    if not ms:
        return {"has_data": False, "map": map_name, "maps": available_maps}

    # Recent matches on this map
    recent = map_exports[:5]
    n = len(recent)

    avg = lambda key: round(sum(e.get(key, 0) for e in recent) / n, 1)

    avg_rating = avg("rating")
    avg_kd = avg("kd")
    avg_adr = avg("adr")
    avg_hs = avg("hs_pct")
    avg_util = avg("utility_per_round")
    avg_xh = avg("crosshair_placement")
    avg_survival = avg("survival_rate")

    # Side performance
    ct_kills = sum(e.get("ct_kills", 0) for e in map_exports)
    ct_deaths = sum(e.get("ct_deaths", 0) for e in map_exports)
    t_kills = sum(e.get("t_kills", 0) for e in map_exports)
    t_deaths = sum(e.get("t_deaths", 0) for e in map_exports)
    ct_kd = round(ct_kills / max(ct_deaths, 1), 2)
    t_kd = round(t_kills / max(t_deaths, 1), 2)
    weaker_side = "CT" if ct_kd < t_kd else "T"

    # Tipps mit festen Schwellen entfernt (2026-11-21): Rat nur mit evidence.py
    reminders = []

    # Recent match results for display
    recent_results = []
    for e in recent:
        recent_results.append({
            "date": e["date"][:10],
            "score": e.get("score", "?"),
            "result": e["result"],
            "rating": e["rating"],
            "kills": e["kills"],
            "deaths": e["deaths"],
        })

    return {
        "has_data": True,
        "map": map_name,
        "maps": available_maps,
        "stats": ms,
        "ct_kd": ct_kd,
        "t_kd": t_kd,
        "weaker_side": weaker_side,
        "reminders": reminders,
        "recent": recent_results,
        "avg": {
            "rating": avg_rating, "kd": avg_kd, "adr": avg_adr,
            "hs": avg_hs, "util": avg_util, "xh": avg_xh,
            "survival": avg_survival,
        },
    }
