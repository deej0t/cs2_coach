"""Daten fuer 2D-Viewer, Map-/Gegner-/Waffen-Statistik, Gegnerstaerke und Zeitraum-Vergleiche.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from ..obsidian import export_sort_key
from ..maps import MAP_RADAR_DATA, game_to_radar


def _build_viewer_data(cfg: dict) -> dict:
    """Build aggregated kill/death positions across all exports for the 2D viewer."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return {"has_data": False}

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return {"has_data": False}

    # Aggregate per-map positions from all exports
    maps_data: dict[str, dict] = {}  # map -> {dots, matches}
    match_index: list[dict] = []  # list of matches for filter UI

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        positions = data.get("kill_positions", [])
        match_info = data.get("match", {})
        map_name = match_info.get("map", "").lower()
        if not map_name or map_name not in MAP_RADAR_DATA:
            continue

        match_date = match_info.get("date", "")
        result_str = match_info.get("result", "")
        score = f"{match_info.get('score_own', 0)}:{match_info.get('score_enemy', 0)}"
        match_id = len(match_index)

        match_index.append({
            "id": match_id,
            "date": match_date,
            "map": map_name,
            "result": result_str,
            "score": score,
        })

        if map_name not in maps_data:
            maps_data[map_name] = {"dots": [], "matches": []}

        maps_data[map_name]["matches"].append(match_id)

        for pos in positions:
            px = game_to_radar(pos["x"], pos["y"], map_name)
            epx = game_to_radar(pos.get("ex", 0), pos.get("ey", 0), map_name)
            if not px:
                continue

            dot = {
                "x": round(px[0], 1),
                "y": round(px[1], 1),
                "type": "kill" if pos.get("t") == "k" else "death",
                "weapon": pos.get("w", "").replace("weapon_", ""),
                "headshot": pos.get("hs", False),
                "round": pos.get("r", 0),
                "enemy": pos.get("e", ""),
                "match": match_id,
            }
            if epx:
                dot["ex"] = round(epx[0], 1)
                dot["ey"] = round(epx[1], 1)
            maps_data[map_name]["dots"].append(dot)

    if not maps_data:
        return {"has_data": False}

    # Pick the map with the most data as default
    default_map = max(maps_data, key=lambda m: len(maps_data[m]["dots"]))

    # Summary per map
    map_summaries = []
    for m in sorted(maps_data.keys()):
        dots = maps_data[m]["dots"]
        kills = sum(1 for d in dots if d["type"] == "kill")
        deaths = sum(1 for d in dots if d["type"] == "death")
        map_summaries.append({
            "name": m,
            "kills": kills,
            "deaths": deaths,
            "matches": len(maps_data[m]["matches"]),
            "kd": round(kills / deaths, 2) if deaths else kills,
        })

    return {
        "has_data": True,
        "maps_data": maps_data,
        "map_summaries": map_summaries,
        "default_map": default_map,
        "match_index": match_index,
    }


def _get_map_stats(exports: list[dict]) -> list[dict]:
    """Aggregate per-map statistics from exports."""
    if not exports:
        return []

    by_map: dict[str, list[dict]] = {}
    for e in exports:
        m = e.get("map", "?")
        by_map.setdefault(m, []).append(e)

    result = []
    for map_name, matches in sorted(by_map.items()):
        n = len(matches)
        wins = sum(1 for m in matches if m.get("result") == "Sieg")
        losses = sum(1 for m in matches if m.get("result") == "Niederlage")
        draws = n - wins - losses

        avg_rating = round(sum(m.get("rating", 0) for m in matches) / n, 2)
        avg_kd = round(sum(m.get("kd", 0) for m in matches) / n, 2)
        avg_adr = round(sum(m.get("adr", 0) for m in matches) / n, 1)
        avg_kast = round(sum(m.get("kast", 0) for m in matches) / n, 1)
        avg_hs = round(sum(m.get("hs_pct", 0) for m in matches) / n, 1)
        total_kills = sum(m.get("kills", 0) for m in matches)
        total_deaths = sum(m.get("deaths", 0) for m in matches)
        win_rate = round(wins / n * 100, 1)

        result.append({
            "map": map_name,
            "matches": n,
            "wins": wins,
            "losses": losses,
            "draws": draws,
            "win_rate": win_rate,
            "avg_rating": avg_rating,
            "avg_kd": avg_kd,
            "avg_adr": avg_adr,
            "avg_kast": avg_kast,
            "avg_hs": avg_hs,
            "total_kills": total_kills,
            "total_deaths": total_deaths,
        })

    return sorted(result, key=lambda x: -x["matches"])


def _build_opponent_stats(cfg: dict) -> list[dict]:
    """Aggregate duel statistics across all exports per opponent."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return []

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return []

    from collections import defaultdict
    opp = defaultdict(lambda: {
        "kills": 0, "deaths": 0, "hs_kills": 0, "hs_deaths": 0,
        "matches": 0, "weapons_used": defaultdict(int), "maps": [],
        "results": [],
    })

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        dm = data.get("duel_matrix", [])
        match_map = data.get("match", {}).get("map", "?")
        match_result = data.get("match", {}).get("result", "?")
        for d in dm:
            name = d.get("name", "?")
            opp[name]["kills"] += d.get("kills", 0)
            opp[name]["deaths"] += d.get("deaths", 0)
            opp[name]["hs_kills"] += d.get("hs_kills", 0)
            opp[name]["hs_deaths"] += d.get("hs_deaths", 0)
            opp[name]["matches"] += 1
            opp[name]["maps"].append(match_map)
            opp[name]["results"].append(match_result)
            for w in d.get("top_weapons", []):
                opp[name]["weapons_used"][w] += 1

    result = []
    for name, s in opp.items():
        total = s["kills"] + s["deaths"]
        if total < 3:
            continue
        kd = round(s["kills"] / max(s["deaths"], 1), 2)
        hs_pct = round(s["hs_kills"] / max(s["kills"], 1) * 100, 1)
        top_weapons = sorted(s["weapons_used"].items(), key=lambda x: -x[1])[:3]
        wins_vs = sum(1 for r in s["results"] if r == "Sieg")
        losses_vs = sum(1 for r in s["results"] if r == "Niederlage")

        # Classify threat level
        if s["deaths"] > s["kills"] + 2 and total >= 6:
            threat = "nemesis"
        elif s["kills"] > s["deaths"] + 2 and total >= 6:
            threat = "victim"
        else:
            threat = "even"

        result.append({
            "name": name, "kills": s["kills"], "deaths": s["deaths"],
            "kd": kd, "hs_pct": hs_pct, "total_duels": total,
            "matches": s["matches"], "threat": threat,
            "top_weapons": [w[0] for w in top_weapons],
            "maps": list(set(s["maps"])),
            "wins_vs": wins_vs, "losses_vs": losses_vs,
        })

    return sorted(result, key=lambda x: -x["total_duels"])


def _build_opponent_strength(cfg: dict) -> dict:
    """Analyze performance by opponent strength tier using enemy team ratings."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return {"has_data": False}

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return {"has_data": False}

    # Tiers: weak (<0.85 avg enemy rating), average (0.85-1.05), strong (>1.05)
    tiers = {
        "weak": {"label": "Schwach", "threshold": "< 0.85", "color": "#4ade80",
                 "matches": 0, "wins": 0, "rating_sum": 0, "kd_sum": 0,
                 "adr_sum": 0, "enemy_rating_sum": 0},
        "average": {"label": "Mittel", "threshold": "0.85 – 1.05", "color": "#fbbf24",
                    "matches": 0, "wins": 0, "rating_sum": 0, "kd_sum": 0,
                    "adr_sum": 0, "enemy_rating_sum": 0},
        "strong": {"label": "Stark", "threshold": "> 1.05", "color": "#f87171",
                   "matches": 0, "wins": 0, "rating_sum": 0, "kd_sum": 0,
                   "adr_sum": 0, "enemy_rating_sum": 0},
    }
    match_details = []

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        sb = data.get("scoreboard", [])
        match = data.get("match", {})
        player = data.get("player", {})
        if not sb or not player:
            continue

        target_idx = next((i for i, s in enumerate(sb) if s.get("is_target")), None)
        if target_idx is None:
            continue

        enemy_start = 5 if target_idx < 5 else 0

        # Compute enemy team average KD and ADR (rating not always available for enemies)
        enemy_kds = []
        enemy_adrs = []
        for i in range(enemy_start, enemy_start + 5):
            if i >= len(sb):
                continue
            s = sb[i]
            enemy_kds.append(s.get("kd", 0))
            enemy_adrs.append(s.get("adr", 0))

        if not enemy_kds:
            continue

        avg_enemy_kd = sum(enemy_kds) / len(enemy_kds)
        avg_enemy_adr = sum(enemy_adrs) / len(enemy_adrs)
        # Use enemy K/D as proxy for strength (more reliable than rating which may be 0)
        enemy_strength = avg_enemy_kd

        my_rating = player.get("rating", 0)
        my_kd = player.get("kd", 0)
        my_adr = player.get("adr", 0)
        won = match.get("result") == "Sieg"

        if enemy_strength < 0.85:
            tier_key = "weak"
        elif enemy_strength <= 1.05:
            tier_key = "average"
        else:
            tier_key = "strong"

        t = tiers[tier_key]
        t["matches"] += 1
        t["wins"] += 1 if won else 0
        t["rating_sum"] += my_rating
        t["kd_sum"] += my_kd
        t["adr_sum"] += my_adr
        t["enemy_rating_sum"] += enemy_strength

        match_details.append({
            "date": match.get("date", ""),
            "map": match.get("map", "?"),
            "result": match.get("result", "?"),
            "my_rating": my_rating,
            "my_kd": my_kd,
            "enemy_kd": round(avg_enemy_kd, 2),
            "enemy_adr": round(avg_enemy_adr, 1),
            "tier": tier_key,
        })

    total_matches = sum(t["matches"] for t in tiers.values())
    if total_matches < 3:
        return {"has_data": False}

    # Compute tier averages
    tier_list = []
    for key in ["weak", "average", "strong"]:
        t = tiers[key]
        n = t["matches"]
        if n == 0:
            continue
        tier_list.append({
            "key": key,
            "label": t["label"],
            "threshold": t["threshold"],
            "color": t["color"],
            "matches": n,
            "win_rate": round(t["wins"] / n * 100, 1),
            "avg_rating": round(t["rating_sum"] / n, 2),
            "avg_kd": round(t["kd_sum"] / n, 2),
            "avg_adr": round(t["adr_sum"] / n, 1),
            "avg_enemy_kd": round(t["enemy_rating_sum"] / n, 2),
        })

    # Tips
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    tips = []

    return {
        "has_data": True,
        "total_matches": total_matches,
        "tiers": tier_list,
        "tips": tips[:4],
        "matches": match_details[:30],
    }


def _build_period_comparison(exports: list[dict]) -> list[dict]:
    """Group exports by month and compute per-period stats for comparison."""
    if not exports:
        return []

    by_month: dict[str, list[dict]] = {}
    for e in exports:
        month = e.get("date", "?")[:7]  # YYYY-MM
        if month and month != "?":
            by_month.setdefault(month, []).append(e)

    periods = []
    for month in sorted(by_month.keys(), reverse=True):
        matches = by_month[month]
        n = len(matches)
        wins = sum(1 for m in matches if m.get("result") == "Sieg")
        losses = sum(1 for m in matches if m.get("result") == "Niederlage")

        avg_rating = round(sum(m.get("rating", 0) for m in matches) / n, 2)
        avg_kd = round(sum(m.get("kd", 0) for m in matches) / n, 2)
        avg_adr = round(sum(m.get("adr", 0) for m in matches) / n, 1)
        avg_hs = round(sum(m.get("hs_pct", 0) for m in matches) / n, 1)
        avg_kast = round(sum(m.get("kast", 0) for m in matches) / n, 1)
        total_kills = sum(m.get("kills", 0) for m in matches)

        periods.append({
            "month": month, "matches": n, "wins": wins, "losses": losses,
            "draws": n - wins - losses,
            "win_rate": round(wins / n * 100, 1),
            "avg_rating": avg_rating, "avg_kd": avg_kd, "avg_adr": avg_adr,
            "avg_hs": avg_hs, "avg_kast": avg_kast, "total_kills": total_kills,
        })

    # Compute deltas vs previous month
    for i in range(len(periods) - 1):
        curr = periods[i]
        prev = periods[i + 1]
        curr["delta_rating"] = round(curr["avg_rating"] - prev["avg_rating"], 2)
        curr["delta_kd"] = round(curr["avg_kd"] - prev["avg_kd"], 2)
        curr["delta_adr"] = round(curr["avg_adr"] - prev["avg_adr"], 1)
        curr["delta_hs"] = round(curr["avg_hs"] - prev["avg_hs"], 1)
        curr["delta_wr"] = round(curr["win_rate"] - prev["win_rate"], 1)

    return periods


def _build_compare_achievements(exports: list[dict], cfg: dict) -> list[dict]:
    """Check which achievements have been unlocked (simple list for compare page)."""
    n = len(exports)
    if not n:
        return []

    total_kills = sum(e.get("kills", 0) for e in exports)
    wins = sum(1 for e in exports if e.get("result") == "Sieg")

    # Win streaks
    max_win_streak = 0
    cur = 0
    for e in reversed(exports):
        if e.get("result") == "Sieg":
            cur += 1
            max_win_streak = max(max_win_streak, cur)
        else:
            cur = 0

    # Per-match records
    max_kills = max(e.get("kills", 0) for e in exports)
    max_rating = max(e.get("rating", 0) for e in exports)
    max_hs = max(e.get("hs_pct", 0) for e in exports)
    max_adr = max(e.get("adr", 0) for e in exports)
    max_kd = max(e.get("kd", 0) for e in exports)

    # Multi-kill check from JSON exports
    has_ace = False
    has_4k = False
    max_clutches_in_match = 0
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if vault_path:
        export_dir = Path(vault_path) / subfolder / "exports"
        if export_dir.exists():
            for f in export_dir.glob("*_coach.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    p = data.get("player", {})
                    mk = p.get("multikills", {})
                    if mk:
                        if mk.get("5k", 0) > 0:
                            has_ace = True
                        if mk.get("4k", 0) > 0:
                            has_4k = True
                    cl = p.get("clutches", {})
                    if cl:
                        max_clutches_in_match = max(max_clutches_in_match, cl.get("wins", 0))
                except (json.JSONDecodeError, OSError):
                    continue

    # KAST streaks
    kast_70_streak = 0
    kast_70_max = 0
    for e in reversed(exports):
        if e.get("kast", 0) >= 70:
            kast_70_streak += 1
            kast_70_max = max(kast_70_max, kast_70_streak)
        else:
            kast_70_streak = 0

    # Rating > 1.0 streak
    rating_1_streak = 0
    rating_1_max = 0
    for e in reversed(exports):
        if e.get("rating", 0) >= 1.0:
            rating_1_streak += 1
            rating_1_max = max(rating_1_max, rating_1_streak)
        else:
            rating_1_streak = 0

    # Define achievements
    achievements = [
        # Grind
        {"id": "first", "cat": "Grind", "name": "Erste Schritte", "desc": "Erstes Match analysiert", "icon": "play", "unlocked": n >= 1},
        {"id": "five", "cat": "Grind", "name": "Am Ball", "desc": "5 Matches analysiert", "icon": "repeat", "unlocked": n >= 5},
        {"id": "ten", "cat": "Grind", "name": "Dedicated", "desc": "10 Matches analysiert", "icon": "bar-chart-3", "unlocked": n >= 10},
        {"id": "twenty", "cat": "Grind", "name": "Grinder", "desc": "20 Matches analysiert", "icon": "flame", "unlocked": n >= 20},
        {"id": "fifty", "cat": "Grind", "name": "Veteran", "desc": "50 Matches analysiert", "icon": "award", "unlocked": n >= 50},
        {"id": "hundred", "cat": "Grind", "name": "Centurion", "desc": "100 Matches analysiert", "icon": "crown", "unlocked": n >= 100},
        # Aim
        {"id": "k200", "cat": "Aim", "name": "Killer", "desc": "200 Gesamt-Kills", "icon": "crosshair", "unlocked": total_kills >= 200},
        {"id": "k500", "cat": "Aim", "name": "Terminator", "desc": "500 Gesamt-Kills", "icon": "zap", "unlocked": total_kills >= 500},
        {"id": "k1000", "cat": "Aim", "name": "Tausend Tode", "desc": "1000 Gesamt-Kills", "icon": "skull", "unlocked": total_kills >= 1000},
        {"id": "bomb30", "cat": "Aim", "name": "30-Bombe", "desc": "30+ Kills in einem Match", "icon": "bomb", "unlocked": max_kills >= 30},
        {"id": "bomb40", "cat": "Aim", "name": "40-Bombe", "desc": "40+ Kills in einem Match", "icon": "rocket", "unlocked": max_kills >= 40},
        {"id": "hs_god", "cat": "Aim", "name": "Headshot-Maschine", "desc": "60%+ HS in einem Match", "icon": "target", "unlocked": max_hs >= 60},
        {"id": "ace", "cat": "Aim", "name": "Ace!", "desc": "5 Kills in einer Runde", "icon": "star", "unlocked": has_ace},
        {"id": "quad", "cat": "Aim", "name": "Quad Kill", "desc": "4 Kills in einer Runde", "icon": "sparkles", "unlocked": has_4k},
        # Performance
        {"id": "rat12", "cat": "Performance", "name": "Elite", "desc": "Rating 1.20+ in einem Match", "icon": "trending-up", "unlocked": max_rating >= 1.20},
        {"id": "rat13", "cat": "Performance", "name": "MVP", "desc": "Rating 1.30+ in einem Match", "icon": "medal", "unlocked": max_rating >= 1.30},
        {"id": "adr100", "cat": "Performance", "name": "Damage Dealer", "desc": "100+ ADR in einem Match", "icon": "flame", "unlocked": max_adr >= 100},
        {"id": "kd2", "cat": "Performance", "name": "Dominator", "desc": "K/D 2.0+ in einem Match", "icon": "shield", "unlocked": max_kd >= 2.0},
        # Consistency
        {"id": "kast5", "cat": "Consistency", "name": "Konstant", "desc": "5 Spiele in Folge KAST > 70%", "icon": "activity", "unlocked": kast_70_max >= 5},
        {"id": "kast10", "cat": "Consistency", "name": "Fels in der Brandung", "desc": "10 Spiele in Folge KAST > 70%", "icon": "mountain", "unlocked": kast_70_max >= 10},
        {"id": "rat5", "cat": "Consistency", "name": "Formtief? Nein!", "desc": "5 Spiele in Folge Rating > 1.0", "icon": "thumbs-up", "unlocked": rating_1_max >= 5},
        # Wins
        {"id": "win3", "cat": "Siege", "name": "Hot Streak", "desc": "3 Siege in Folge", "icon": "flame", "unlocked": max_win_streak >= 3},
        {"id": "win5", "cat": "Siege", "name": "Unaufhaltbar", "desc": "5 Siege in Folge", "icon": "zap", "unlocked": max_win_streak >= 5},
        {"id": "win10", "cat": "Siege", "name": "Unbesiegbar", "desc": "10 Siege in Folge", "icon": "crown", "unlocked": max_win_streak >= 10},
        {"id": "wins50", "cat": "Siege", "name": "Winner", "desc": "50 Siege gesamt", "icon": "trophy", "unlocked": wins >= 50},
        # Clutch
        {"id": "clutch3", "cat": "Clutch", "name": "Clutch-Koenig", "desc": "3+ Clutch-Wins in einem Match", "icon": "shield-check", "unlocked": max_clutches_in_match >= 3},
    ]

    return achievements


def _build_weapon_stats(cfg: dict) -> list[dict]:
    """Build per-weapon statistics from round_timeline kill/death events."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return []

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return []

    from collections import defaultdict
    stats = defaultdict(lambda: {"kills": 0, "deaths": 0, "hs": 0, "matches": 0})

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        tl = data.get("round_timeline", [])
        seen = set()
        for r in tl:
            for e in r.get("events", []):
                if e.get("type") == "kill":
                    w = e.get("weapon", "unknown")
                    stats[w]["kills"] += 1
                    stats[w]["hs"] += 1 if e.get("headshot") else 0
                    seen.add(w)
                elif e.get("type") == "death":
                    w = e.get("weapon", "unknown")
                    stats[w]["deaths"] += 1
        for w in seen:
            stats[w]["matches"] += 1

    # Weapon display names and categories
    weapon_meta = {
        "ak47": ("AK-47", "Rifle"), "m4a1_silencer": ("M4A1-S", "Rifle"),
        "m4a1": ("M4A4", "Rifle"), "galilar": ("Galil AR", "Rifle"),
        "famas": ("FAMAS", "Rifle"), "aug": ("AUG", "Rifle"), "sg556": ("SG 553", "Rifle"),
        "awp": ("AWP", "Sniper"), "ssg08": ("Scout", "Sniper"),
        "deagle": ("Desert Eagle", "Pistol"), "usp_silencer": ("USP-S", "Pistol"),
        "glock": ("Glock-18", "Pistol"), "p250": ("P250", "Pistol"),
        "hkp2000": ("P2000", "Pistol"), "elite": ("Dual Berettas", "Pistol"),
        "tec9": ("Tec-9", "Pistol"), "cz75a": ("CZ75-Auto", "Pistol"),
        "fiveseven": ("Five-SeveN", "Pistol"), "revolver": ("R8 Revolver", "Pistol"),
        "mac10": ("MAC-10", "SMG"), "mp5sd": ("MP5-SD", "SMG"),
        "mp7": ("MP7", "SMG"), "mp9": ("MP9", "SMG"), "ump45": ("UMP-45", "SMG"),
        "p90": ("P90", "SMG"), "bizon": ("PP-Bizon", "SMG"),
        "mag7": ("MAG-7", "Heavy"), "nova": ("Nova", "Heavy"),
        "xm1014": ("XM1014", "Heavy"), "sawedoff": ("Sawed-Off", "Heavy"),
        "negev": ("Negev", "Heavy"), "m249": ("M249", "Heavy"),
        "hegrenade": ("HE Grenade", "Utility"), "inferno": ("Molotov/Inc.", "Utility"),
        "molotov": ("Molotov", "Utility"),
        "knife": ("Knife", "Melee"), "knife_t": ("Knife", "Melee"),
    }

    result = []
    for weapon, s in stats.items():
        if weapon in ("world",):
            continue
        name, cat = weapon_meta.get(weapon, (weapon, "Other"))
        kills = s["kills"]
        deaths = s["deaths"]
        kd = round(kills / max(deaths, 1), 2)
        hs_pct = round(s["hs"] / max(kills, 1) * 100, 1)

        # Recommendation
        rec = None
        if cat == "Rifle" and kills >= 10:
            if hs_pct < 35:
                rec = "HS% niedrig — Crosshair auf Kopfhoehe halten"
            elif hs_pct > 55:
                rec = "Starke HS% — gutes Crosshair Placement"
        elif cat == "Sniper" and kills >= 5:
            if kd >= 2.0:
                rec = "Starke AWP-Performance — dominant"
            elif kd < 1.0:
                rec = "K/D unter 1.0 — ueberleg ob Rifle besser passt"
        elif cat == "Pistol" and kills >= 5:
            if hs_pct > 50:
                rec = "Gute Pistol-Praezision"
            elif hs_pct < 30:
                rec = "Pistol-HS% niedrig — uebe Headshots mit USP/Glock"

        result.append({
            "weapon": weapon, "name": name, "category": cat,
            "kills": kills, "deaths": deaths, "kd": kd,
            "hs": s["hs"], "hs_pct": hs_pct, "matches": s["matches"],
            "rec": rec,
        })

    return sorted(result, key=lambda x: -x["kills"])
