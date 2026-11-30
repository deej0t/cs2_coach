"""Daten fuer Bookmarks und die Utility-Analyse.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from ..obsidian import export_sort_key
from ..utility_analysis import he_effectiveness, throw_relevance


# ── Replay Bookmarks ─────────────────────────────────────
def _build_bookmarks(cfg: dict) -> dict:
    """Auto-generate replay review bookmarks from round timeline data."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    all_bookmarks = []

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True)[:30]:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        match = data.get("match", {})
        timeline = data.get("round_timeline", [])
        if not timeline:
            continue

        demo_file = match.get("demo_file", "")
        map_name = match.get("map", "?")
        match_date = match.get("date", "?")
        match_label = f"{map_name} {match.get('score_own', '?')}:{match.get('score_enemy', '?')}"

        match_bookmarks = []

        for rd in timeline:
            rnum = rd.get("round", 0)
            events = rd.get("events", [])
            side = rd.get("side", "?")
            won = rd.get("won", False)
            kills_in_round = rd.get("player_kills", 0)
            died = rd.get("player_died", False)

            death_events = [e for e in events if e.get("type") == "death"]

            bookmark = None

            # Clutch situations (1vN)
            clutch_events = [e for e in events if e.get("type") == "clutch"]
            for ce in clutch_events:
                vs = ce.get("vs", 0)
                clutch_won = ce.get("won", False)
                if clutch_won:
                    bookmark = {
                        "type": "clutch_win", "priority": 1,
                        "icon": "trophy", "color": "#4ade80",
                        "label": f"Clutch 1v{vs} gewonnen",
                        "tip": "Schau dir an was du richtig gemacht hast — Positioning, Timing, Utility.",
                    }
                elif vs >= 2:
                    bookmark = {
                        "type": "clutch_loss", "priority": 2,
                        "icon": "x-circle", "color": "#f87171",
                        "label": f"Clutch 1v{vs} verloren",
                        "tip": "Was haette anders laufen koennen? Hast du Utility genutzt?",
                    }

            # Ace / 4K+ rounds
            if not bookmark and kills_in_round >= 4:
                bookmark = {
                    "type": "multi_kill", "priority": 1,
                    "icon": "flame", "color": "#fbbf24",
                    "label": f"{kills_in_round}K Runde" + (" — ACE!" if kills_in_round >= 5 else ""),
                    "tip": "Highlight-Runde — was hat zum Erfolg gefuehrt?",
                }

            # Opening death without trade (died first, team lost)
            if not bookmark and died and death_events:
                de = death_events[0]
                pct = de.get("pct", 50)
                if pct < 20 and not won:
                    bookmark = {
                        "type": "early_death", "priority": 3,
                        "icon": "skull", "color": "#f87171",
                        "label": f"Frueh gestorben ({pct}% der Runde) — Runde verloren",
                        "tip": f"Zu aggressiv gepeekt? Utility vor dem Push nutzen. Getoetet von {de.get('killer', '?')} mit {de.get('weapon', '?').replace('weapon_', '')}.",
                    }

            # 0 impact rounds — no kills, no assists, died
            if not bookmark and kills_in_round == 0 and died and not won:
                assists_in_round = rd.get("player_assists", 0)
                if assists_in_round == 0:
                    bookmark = {
                        "type": "invisible", "priority": 4,
                        "icon": "eye-off", "color": "#75798c",
                        "label": "Invisible Round — kein Impact",
                        "tip": "Konntest du Utility einsetzen oder Trade-Position einnehmen?",
                    }

            # Team had advantage but lost (throw)
            if not bookmark and not won and kills_in_round >= 1:
                team_kills = sum(1 for e in events if e.get("type") == "kill")
                team_deaths = sum(1 for e in events if e.get("type") == "death")
                if team_kills >= team_deaths + 1 and died:
                    bookmark = {
                        "type": "throw", "priority": 3,
                        "icon": "alert-triangle", "color": "#fb923c",
                        "label": f"Vorteil verspielt ({team_kills}K vs {team_deaths}D) — trotzdem verloren",
                        "tip": "Post-Plant Positioning? Zu aggressiv nach Vorteil?",
                    }

            if bookmark:
                bookmark["round"] = rnum
                bookmark["side"] = side
                bookmark["won"] = won
                match_bookmarks.append(bookmark)

        if match_bookmarks:
            # Sort by priority
            match_bookmarks.sort(key=lambda b: b["priority"])
            all_bookmarks.append({
                "match_label": match_label,
                "date": match_date,
                "map": map_name,
                "demo_file": demo_file,
                "result": match.get("result", "?"),
                "bookmarks": match_bookmarks[:8],
                "total_bookmarks": len(match_bookmarks),
            })

    if not all_bookmarks:
        return {"has_data": False}

    # Summary stats
    total_bm = sum(m["total_bookmarks"] for m in all_bookmarks)
    type_counts = {}
    for m in all_bookmarks:
        for b in m["bookmarks"]:
            type_counts[b["type"]] = type_counts.get(b["type"], 0) + 1

    return {
        "has_data": True,
        "matches": all_bookmarks,
        "total_bookmarks": total_bm,
        "total_matches": len(all_bookmarks),
        "type_counts": type_counts,
    }


def _build_utility_analysis(cfg: dict) -> dict:
    """Build comprehensive utility/grenade analysis across all matches."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return {"has_data": False}

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return {"has_data": False}

    from collections import defaultdict

    # Accumulators
    matches_data = []  # per-match utility data for trends
    map_util = defaultdict(lambda: {"matches": 0, "total": 0, "flashes": 0, "smokes": 0,
                                     "he": 0, "molotovs": 0, "rounds": 0,
                                     "enemies_blinded": 0, "teammates_blinded": 0,
                                     "blind_dur_sum": 0.0, "blind_dur_count": 0,
                                     "wins": 0, "losses": 0, "ratings": []})
    side_util = {"ct": {"total": 0, "rounds": 0}, "t": {"total": 0, "rounds": 0}}

    raw_exports = []

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        # Fuer die Relevanz je Granatentyp wird das rohe Dict gebraucht
        # (utility_positions), nicht die hier aggregierten Zaehler.
        raw_exports.append(data)
        match = data.get("match", {})
        player = data.get("player", {})
        util = player.get("utility", {})
        flash_eff = player.get("flash_effectiveness", {})
        total_rounds = match.get("total_rounds", 0)
        if not total_rounds:
            continue

        map_name = match.get("map", "?")
        result = match.get("result", "?")
        rating = player.get("rating", 0)
        date_str = match.get("date", match.get("datetime", "?"))

        flashes = util.get("flashes", 0)
        smokes = util.get("smokes", 0)
        he = util.get("he", 0)
        molotovs = util.get("molotovs", 0)
        total_util = util.get("total", flashes + smokes + he + molotovs)
        per_round = round(total_util / max(total_rounds, 1), 2)

        enemies_blinded = flash_eff.get("enemies_blinded", 0)
        teammates_blinded = flash_eff.get("teammates_blinded", 0)
        avg_blind_dur = flash_eff.get("avg_enemy_duration", 0)

        # Per-match record
        matches_data.append({
            "date": date_str,
            "map": map_name,
            "result": result,
            "rating": rating,
            "total": total_util,
            "per_round": per_round,
            "flashes": flashes,
            "smokes": smokes,
            "he": he,
            "molotovs": molotovs,
            "rounds": total_rounds,
            "enemies_blinded": enemies_blinded,
            "teammates_blinded": teammates_blinded,
            "avg_blind_dur": avg_blind_dur,
            "flash_ratio": round(enemies_blinded / max(flashes, 1), 2),
        })

        # Map aggregation
        m = map_util[map_name]
        m["matches"] += 1
        m["total"] += total_util
        m["flashes"] += flashes
        m["smokes"] += smokes
        m["he"] += he
        m["molotovs"] += molotovs
        m["rounds"] += total_rounds
        m["enemies_blinded"] += enemies_blinded
        m["teammates_blinded"] += teammates_blinded
        if avg_blind_dur > 0:
            m["blind_dur_sum"] += avg_blind_dur
            m["blind_dur_count"] += 1
        m["ratings"].append(rating)
        if result == "Sieg":
            m["wins"] += 1
        elif result == "Niederlage":
            m["losses"] += 1

        # Side aggregation from round_timeline
        for rd in data.get("round_timeline", []):
            side = rd.get("side", "").lower()
            if side in ("ct", "t"):
                side_util[side]["rounds"] += 1
                # Count utility events in this round (kills with utility weapons)
                # We approximate per-side total from overall split

    if not matches_data:
        return {"has_data": False}

    # ── Overall stats ──
    total_matches = len(matches_data)
    total_grenades = sum(m["total"] for m in matches_data)
    total_flashes = sum(m["flashes"] for m in matches_data)
    total_smokes = sum(m["smokes"] for m in matches_data)
    total_he = sum(m["he"] for m in matches_data)
    total_molotovs = sum(m["molotovs"] for m in matches_data)
    total_rounds_all = sum(m["rounds"] for m in matches_data)
    total_enemies_blinded = sum(m["enemies_blinded"] for m in matches_data)
    total_teammates_blinded = sum(m["teammates_blinded"] for m in matches_data)

    avg_per_round = round(total_grenades / max(total_rounds_all, 1), 2)
    avg_flashes_pr = round(total_flashes / max(total_rounds_all, 1), 2)
    avg_smokes_pr = round(total_smokes / max(total_rounds_all, 1), 2)
    avg_he_pr = round(total_he / max(total_rounds_all, 1), 2)
    avg_molotovs_pr = round(total_molotovs / max(total_rounds_all, 1), 2)

    # Flash effectiveness overall
    flash_hit_rate = round(total_enemies_blinded / max(total_flashes, 1) * 100, 1)
    friendly_flash_rate = round(total_teammates_blinded / max(total_flashes, 1) * 100, 1)
    blind_durations = [m["avg_blind_dur"] for m in matches_data if m["avg_blind_dur"] > 0]
    avg_blind_duration = round(sum(blind_durations) / max(len(blind_durations), 1), 2)

    # ── Distribution (pie chart data) ──
    distribution = [
        {"label": "Flash", "value": total_flashes, "color": "#fbbf24"},
        {"label": "Smoke", "value": total_smokes, "color": "#94a3b8"},
        {"label": "HE", "value": total_he, "color": "#f87171"},
        {"label": "Molotov", "value": total_molotovs, "color": "#fb923c"},
    ]

    # ── Trend (last 20 matches) ──
    trend = []
    for m in matches_data[-20:]:
        trend.append({
            "date": m["date"],
            "map": m["map"],
            "result": m["result"],
            "per_round": m["per_round"],
            "flash_ratio": m["flash_ratio"],
        })

    # Compare first half vs second half for trend direction
    if len(matches_data) >= 6:
        half = len(matches_data) // 2
        first_half_pr = sum(m["per_round"] for m in matches_data[:half]) / half
        second_half_pr = sum(m["per_round"] for m in matches_data[half:]) / (len(matches_data) - half)
        util_trend = round(second_half_pr - first_half_pr, 2)
    else:
        util_trend = 0.0

    # ── Per-map stats ──
    map_stats = []
    for map_name, m in sorted(map_util.items()):
        if m["matches"] < 1:
            continue
        map_stats.append({
            "map": map_name,
            "matches": m["matches"],
            "per_round": round(m["total"] / max(m["rounds"], 1), 2),
            "flashes_pr": round(m["flashes"] / max(m["rounds"], 1), 2),
            "smokes_pr": round(m["smokes"] / max(m["rounds"], 1), 2),
            "he_pr": round(m["he"] / max(m["rounds"], 1), 2),
            "molotovs_pr": round(m["molotovs"] / max(m["rounds"], 1), 2),
            "flash_hit_rate": round(m["enemies_blinded"] / max(m["flashes"], 1) * 100, 1),
            "friendly_rate": round(m["teammates_blinded"] / max(m["flashes"], 1) * 100, 1),
            "avg_blind_dur": round(m["blind_dur_sum"] / max(m["blind_dur_count"], 1), 2),
            "avg_rating": round(sum(m["ratings"]) / max(len(m["ratings"]), 1), 2),
            "wins": m["wins"],
            "losses": m["losses"],
        })
    map_stats.sort(key=lambda x: x["per_round"], reverse=True)

    # ── Utility-Rating correlation ──
    # Split matches into high/low utility usage and compare ratings
    sorted_by_util = sorted(matches_data, key=lambda x: x["per_round"])
    third = max(len(sorted_by_util) // 3, 1)
    low_util = sorted_by_util[:third]
    high_util = sorted_by_util[-third:]
    low_avg_rating = round(sum(m["rating"] for m in low_util) / max(len(low_util), 1), 2)
    high_avg_rating = round(sum(m["rating"] for m in high_util) / max(len(high_util), 1), 2)

    low_avg_wr = round(sum(1 for m in low_util if m["result"] == "Sieg") / max(len(low_util), 1) * 100, 1)
    high_avg_wr = round(sum(1 for m in high_util if m["result"] == "Sieg") / max(len(high_util), 1) * 100, 1)

    correlation = {
        "low_util_pr": round(sum(m["per_round"] for m in low_util) / max(len(low_util), 1), 2),
        "low_rating": low_avg_rating,
        "low_wr": low_avg_wr,
        "high_util_pr": round(sum(m["per_round"] for m in high_util) / max(len(high_util), 1), 2),
        "high_rating": high_avg_rating,
        "high_wr": high_avg_wr,
        "rating_diff": round(high_avg_rating - low_avg_rating, 2),
        "wr_diff": round(high_avg_wr - low_avg_wr, 1),
    }

    # ── Benchmarks (typical CS2 values for comparison) ──
    benchmarks = [
        {"label": "Utility/Runde", "value": avg_per_round, "benchmark": 1.5,
         "desc": "Durchschnittliche Granaten pro Runde", "unit": "",
         "rank": "Gut" if avg_per_round >= 1.5 else "Unterdurchschnittlich" if avg_per_round < 1.0 else "Durchschnitt"},
        {"label": "Flash-Trefferquote", "value": flash_hit_rate, "benchmark": 60,
         "desc": "Prozent der Flashes die Gegner blenden", "unit": "%",
         "rank": "Stark" if flash_hit_rate >= 60 else "Schwach" if flash_hit_rate < 35 else "Durchschnitt"},
        {"label": "Team-Flash-Rate", "value": friendly_flash_rate, "benchmark": 30,
         "desc": "Prozent der Flashes die Teammates blenden (niedriger = besser)", "unit": "%",
         "rank": "Gut" if friendly_flash_rate <= 25 else "Zu hoch" if friendly_flash_rate > 45 else "Durchschnitt",
         "invert": True},
        {"label": "Blind-Dauer", "value": avg_blind_duration, "benchmark": 2.0,
         "desc": "Durchschnittliche Blendzeit bei Gegnern", "unit": "s",
         "rank": "Effektiv" if avg_blind_duration >= 2.0 else "Zu kurz" if avg_blind_duration < 1.2 else "OK"},
    ]

    # ── Coaching insights ──
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    insights = []

    return {
        "has_data": True,
        "throw_relevance": throw_relevance(raw_exports),
        "he_effect": he_effectiveness(raw_exports),
        "total_matches": total_matches,
        "total_grenades": total_grenades,
        "total_rounds": total_rounds_all,
        "avg_per_round": avg_per_round,
        "avg_flashes_pr": avg_flashes_pr,
        "avg_smokes_pr": avg_smokes_pr,
        "avg_he_pr": avg_he_pr,
        "avg_molotovs_pr": avg_molotovs_pr,
        "total_flashes": total_flashes,
        "total_smokes": total_smokes,
        "total_he": total_he,
        "total_molotovs": total_molotovs,
        "flash_hit_rate": flash_hit_rate,
        "friendly_flash_rate": friendly_flash_rate,
        "avg_blind_duration": avg_blind_duration,
        "total_enemies_blinded": total_enemies_blinded,
        "total_teammates_blinded": total_teammates_blinded,
        "distribution": distribution,
        "trend": trend,
        "util_trend": util_trend,
        "map_stats": map_stats,
        "correlation": correlation,
        "benchmarks": benchmarks,
        "insights": insights,
    }
