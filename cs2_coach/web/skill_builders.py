"""Daten fuer Mechanik, Rundenverlauf, Zonen (MAP_ZONES) und Muskelgedaechtnis.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from ..obsidian import export_sort_key
from ..evidence import MIN_PER_GROUP, compare_groups
from .export_helpers import _crosshair_value, _spray_count


def _build_mechanics(cfg: dict) -> dict:
    """Build aim/mechanics analysis data across all exports."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / subfolder / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    files = sorted(export_dir.glob("*_coach.json"), key=export_sort_key)
    if not files:
        return {"has_data": False}

    # Accumulators
    crosshair_vals = []
    spray_burst_total = 0
    spray_spray_total = 0
    recoil_vals = []
    cs_scores = []
    accuracy_vals = []
    engage_close = 0
    engage_mid = 0
    engage_long = 0
    engage_avg_vals = []
    death_early = 0
    death_mid = 0
    death_late = 0
    total_kills = 0
    total_deaths = 0
    awp_kills = 0
    rifle_kills = 0
    pistol_kills = 0
    hs_vals = []
    match_entries = []  # per-match mechanics snapshot
    trend_data = []  # chronological for sparklines

    for fp in files:
        try:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue
        player = data.get("player", {})
        match_info = data.get("match", {})
        date_str = match_info.get("date", "")
        map_name = match_info.get("map", "?")

        ch = player.get("crosshair_placement", {})
        sp = player.get("spray_control", {})
        ed = player.get("engagement_distance", {})
        dt = player.get("death_timing", {})
        wp = player.get("weapons", {})
        acc = player.get("accuracy")
        cs_s = player.get("counter_strafe_score")
        hs = player.get("hs_pct")

        if ch:
            crosshair_vals.append(_crosshair_value(ch))
        spray_burst_total += _spray_count(sp, "burst")
        spray_spray_total += _spray_count(sp, "spray")
        if sp.get("avg_recoil_index") is not None:
            recoil_vals.append(sp["avg_recoil_index"])
        if cs_s is not None:
            cs_scores.append(cs_s)
        if acc is not None:
            accuracy_vals.append(acc)
        if hs is not None:
            hs_vals.append(hs)

        engage_close += ed.get("close", 0)
        engage_mid += ed.get("mid", 0)
        engage_long += ed.get("long", 0)
        if ed.get("avg") is not None:
            engage_avg_vals.append(ed["avg"])

        death_early += dt.get("early", 0)
        death_mid += dt.get("mid", 0)
        death_late += dt.get("late", 0)

        k = player.get("kills", 0)
        d = player.get("deaths", 0)
        total_kills += k
        total_deaths += d
        awp_kills += wp.get("awp_kills", 0)
        rifle_kills += wp.get("rifle_kills", 0)
        pistol_kills += wp.get("pistol_kills", 0)

        # Per-match entry
        entry = {
            "date": date_str,
            "map": map_name,
            "crosshair": _crosshair_value(ch),
            "accuracy": acc,
            "cs_score": cs_s,
            "hs_pct": hs,
            "recoil": sp.get("avg_recoil_index"),
        }
        match_entries.append(entry)
        trend_data.append(entry)

    n = len(match_entries)
    if n == 0:
        return {"has_data": False}

    # Compute averages
    avg_crosshair = round(sum(crosshair_vals) / len(crosshair_vals), 1) if crosshair_vals else None
    avg_recoil = round(sum(recoil_vals) / len(recoil_vals), 2) if recoil_vals else None
    avg_cs = round(sum(cs_scores) / len(cs_scores), 1) if cs_scores else None
    avg_accuracy = round(sum(accuracy_vals) / len(accuracy_vals), 1) if accuracy_vals else None
    avg_hs = round(sum(hs_vals) / len(hs_vals), 1) if hs_vals else None
    avg_engage = round(sum(engage_avg_vals) / len(engage_avg_vals), 0) if engage_avg_vals else None

    # Crosshair placement rating
    if avg_crosshair is not None:
        if avg_crosshair <= 5:
            ch_rating = "Exzellent"
        elif avg_crosshair <= 8:
            ch_rating = "Gut"
        elif avg_crosshair <= 12:
            ch_rating = "Durchschnittlich"
        else:
            ch_rating = "Verbesserungswuerdig"
    else:
        ch_rating = "—"

    # Counter-strafe rating
    if avg_cs is not None:
        if avg_cs >= 90:
            cs_rating = "Elite"
        elif avg_cs >= 80:
            cs_rating = "Gut"
        elif avg_cs >= 65:
            cs_rating = "Durchschnittlich"
        else:
            cs_rating = "Schwach"
    else:
        cs_rating = "—"

    # Spray discipline ratio
    total_spray_kills = spray_burst_total + spray_spray_total
    burst_pct = round(spray_burst_total / total_spray_kills * 100, 1) if total_spray_kills > 0 else 0

    # Engagement distance breakdown
    total_engagements = engage_close + engage_mid + engage_long
    engage_breakdown = {
        "close": engage_close,
        "mid": engage_mid,
        "long": engage_long,
        "total": total_engagements,
        "close_pct": round(engage_close / total_engagements * 100) if total_engagements > 0 else 0,
        "mid_pct": round(engage_mid / total_engagements * 100) if total_engagements > 0 else 0,
        "long_pct": round(engage_long / total_engagements * 100) if total_engagements > 0 else 0,
        "avg_distance": avg_engage,
    }

    # Death timing breakdown
    total_death_events = death_early + death_mid + death_late
    death_breakdown = {
        "early": death_early,
        "mid": death_mid,
        "late": death_late,
        "total": total_death_events,
        "early_pct": round(death_early / total_death_events * 100) if total_death_events > 0 else 0,
        "mid_pct": round(death_mid / total_death_events * 100) if total_death_events > 0 else 0,
        "late_pct": round(death_late / total_death_events * 100) if total_death_events > 0 else 0,
    }

    # Weapon split
    total_typed = awp_kills + rifle_kills + pistol_kills
    weapon_split = {
        "awp": awp_kills,
        "rifle": rifle_kills,
        "pistol": pistol_kills,
        "other": total_kills - total_typed if total_kills > total_typed else 0,
        "awp_pct": round(awp_kills / total_typed * 100) if total_typed > 0 else 0,
        "rifle_pct": round(rifle_kills / total_typed * 100) if total_typed > 0 else 0,
        "pistol_pct": round(pistol_kills / total_typed * 100) if total_typed > 0 else 0,
    }

    # Trend (last 10 matches)
    recent = trend_data[-10:]

    # Coaching insights
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    insights = []

    return {
        "has_data": True,
        "matches_analyzed": n,
        "avg_crosshair": avg_crosshair,
        "ch_rating": ch_rating,
        "avg_recoil": avg_recoil,
        "avg_cs": avg_cs,
        "cs_rating": cs_rating,
        "avg_accuracy": avg_accuracy,
        "avg_hs": avg_hs,
        "burst_pct": burst_pct,
        "spray_burst": spray_burst_total,
        "spray_spray": spray_spray_total,
        "engage": engage_breakdown,
        "deaths": death_breakdown,
        "weapons": weapon_split,
        "total_kills": total_kills,
        "trend": recent,
        "matches": sorted(match_entries, key=lambda x: x["date"], reverse=True),
        "insights": insights,
    }


def _build_round_timeline(cfg: dict) -> dict:
    """Build round-by-round timeline data for all matches."""
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / subfolder / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    files = sorted(export_dir.glob("*_coach.json"), key=export_sort_key)
    if not files:
        return {"has_data": False}

    matches = []
    agg_side_rounds = {"ct_won": 0, "ct_total": 0, "t_won": 0, "t_total": 0}
    agg_pistol = {"won": 0, "total": 0}
    agg_post_plant = {"won": 0, "total": 0}
    total_comebacks = 0
    total_chokes = 0
    kill_timeline_all = []  # kills per round across matches for avg

    for fp in files:
        try:
            with open(fp, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            continue

        rt = data.get("round_timeline", [])
        if not rt:
            continue

        match_info = data.get("match", {})
        date_str = match_info.get("date", "")
        map_name = match_info.get("map", "?")
        score_own = match_info.get("score_own", 0)
        score_enemy = match_info.get("score_enemy", 0)
        result = match_info.get("result", "")

        rounds_data = []
        running_own = 0
        running_enemy = 0
        max_deficit = 0
        max_lead = 0

        for r in rt:
            rnum = r.get("round", 0)
            side = r.get("side", "?")
            won = r.get("won", False)
            events = r.get("events", [])
            pk = r.get("player_kills", 0)
            died = r.get("player_died", False)
            died_early = r.get("died_early", False)

            if won:
                running_own += 1
            else:
                running_enemy += 1

            diff = running_own - running_enemy
            if diff < max_deficit:
                max_deficit = diff
            if diff > max_lead:
                max_lead = diff

            # Classify events
            has_bomb_plant = any(e.get("type") == "bomb_plant" for e in events)
            has_bomb_defuse = any(e.get("type") == "bomb_defuse" for e in events)
            player_planted = any(e.get("type") == "bomb_plant" and e.get("is_self") for e in events)
            player_defused = any(e.get("type") == "bomb_defuse" and e.get("is_self") for e in events)

            # Determine buy type for this round based on economy data
            kill_weapons = [e.get("weapon", "") for e in events if e.get("type") == "kill"]

            rounds_data.append({
                "round": rnum,
                "side": side,
                "won": won,
                "kills": pk,
                "died": died,
                "died_early": died_early,
                "bomb_plant": has_bomb_plant,
                "bomb_defuse": has_bomb_defuse,
                "player_planted": player_planted,
                "player_defused": player_defused,
                "score_own": running_own,
                "score_enemy": running_enemy,
                "weapons": kill_weapons,
            })

            # Aggregates
            side_key = side.lower()
            if side_key in ("ct", "t"):
                agg_side_rounds[f"{side_key}_total"] += 1
                if won:
                    agg_side_rounds[f"{side_key}_won"] += 1

            # Pistol rounds
            if rnum in (1, 13):
                agg_pistol["total"] += 1
                if won:
                    agg_pistol["won"] += 1

            # Post-plant
            if has_bomb_plant:
                agg_post_plant["total"] += 1
                if (side == "T" and won) or (side == "CT" and not won):
                    # T planted and won, or CT failed to defuse
                    pass
                if side == "T" and won:
                    agg_post_plant["won"] += 1
                elif side == "CT" and has_bomb_defuse and won:
                    agg_post_plant["won"] += 1

            kill_timeline_all.append(pk)

        # Detect comebacks and chokes
        if max_deficit <= -4 and result == "Sieg":
            total_comebacks += 1
        if max_lead >= 4 and result == "Niederlage":
            total_chokes += 1

        matches.append({
            "date": date_str,
            "map": map_name,
            "score": f"{score_own}:{score_enemy}",
            "result": result,
            "total_rounds": len(rounds_data),
            "rounds": rounds_data,
            "max_deficit": max_deficit,
            "max_lead": max_lead,
        })

    if not matches:
        return {"has_data": False}

    # Aggregated stats
    ct_wr = round(agg_side_rounds["ct_won"] / agg_side_rounds["ct_total"] * 100, 1) if agg_side_rounds["ct_total"] > 0 else 0
    t_wr = round(agg_side_rounds["t_won"] / agg_side_rounds["t_total"] * 100, 1) if agg_side_rounds["t_total"] > 0 else 0
    pistol_wr = round(agg_pistol["won"] / agg_pistol["total"] * 100, 1) if agg_pistol["total"] > 0 else 0
    avg_kills_per_round = round(sum(kill_timeline_all) / len(kill_timeline_all), 2) if kill_timeline_all else 0

    # Round performance by number (which rounds are you best/worst at)
    round_perf = {}
    for m in matches:
        for r in m["rounds"]:
            rn = r["round"]
            if rn not in round_perf:
                round_perf[rn] = {"wins": 0, "total": 0, "kills": 0}
            round_perf[rn]["total"] += 1
            if r["won"]:
                round_perf[rn]["wins"] += 1
            round_perf[rn]["kills"] += r["kills"]

    round_stats = []
    for rn in sorted(round_perf.keys()):
        rp = round_perf[rn]
        if rp["total"] >= 3:
            round_stats.append({
                "round": rn,
                "win_rate": round(rp["wins"] / rp["total"] * 100, 1),
                "avg_kills": round(rp["kills"] / rp["total"], 2),
                "total": rp["total"],
            })

    return {
        "has_data": True,
        "matches_count": len(matches),
        "ct_wr": ct_wr,
        "t_wr": t_wr,
        "ct_rounds": agg_side_rounds,
        "t_rounds": agg_side_rounds,
        "pistol_wr": pistol_wr,
        "pistol_stats": agg_pistol,
        "avg_kpr": avg_kills_per_round,
        "comebacks": total_comebacks,
        "chokes": total_chokes,
        "round_stats": round_stats,
        "matches": sorted(matches, key=lambda x: x["date"], reverse=True),
    }


# ── Positions-Zonen ──────────────────────────────────────────
# Game-coordinate bounding boxes for named zones per map.
# Format: (x_min, x_max, y_min, y_max)
MAP_ZONES: dict[str, dict[str, tuple]] = {
    "mirage": {
        "A-Site":   (-1900, -750, -1000, 200),
        "A-Ramp":   (-1500, -300, 200, 700),
        "Palace":   (-2300, -1550, 300, 1100),
        "Jungle":   (-2400, -1500, -600, 200),
        "CT-Spawn": (-2600, -1600, -2200, -1200),
        "Mid":      (-400, 400, -1200, 600),
        "Top-Mid":  (-400, 400, 600, 1100),
        "B-Site":   (-700, 400, -2300, -1300),
        "B-Apps":   (200, 900, -1600, -400),
        "T-Spawn":  (800, 1700, -200, 800),
    },
    "dust2": {
        "A-Site":    (400, 1500, 2200, 3200),
        "A-Long":    (-200, 700, 500, 2200),
        "A-Short":   (-800, 200, 1800, 2800),
        "Mid":       (-900, -200, 300, 1800),
        "CT-Spawn":  (300, 1200, 3000, 3600),
        "B-Site":    (-2100, -1100, 2200, 3000),
        "B-Tunnel":  (-1900, -900, 800, 2200),
        "T-Spawn":   (-700, 200, -800, 200),
        "Lower-Tunnel": (-1600, -600, 200, 900),
    },
    "inferno": {
        "A-Site":  (1800, 2800, 200, 1100),
        "Apps":    (500, 1600, 100, 1200),
        "Mid":     (100, 900, -700, 200),
        "Banana":  (-100, 600, -2000, -700),
        "B-Site":  (-600, 500, -2800, -2000),
        "CT-Spawn": (2000, 2800, -800, 200),
        "T-Spawn": (-800, 200, 1200, 2200),
        "Arch":    (1200, 2000, -600, 200),
    },
    "ancient": {
        "A-Site":   (-500, 600, -1100, -200),
        "A-Main":   (-500, 500, -200, 700),
        "Mid":      (-1200, -400, -400, 600),
        "B-Site":   (-2000, -1000, -1400, -400),
        "B-Main":   (-1500, -500, 600, 1200),
        "CT-Spawn": (-600, 600, -2000, -1100),
        "T-Spawn":  (-300, 600, 1000, 1800),
    },
    "anubis": {
        "A-Site":   (-500, 600, -1200, -300),
        "A-Main":   (-500, 500, -300, 600),
        "Mid":      (-1000, -200, -600, 400),
        "B-Site":   (-2000, -1000, -1200, -200),
        "B-Main":   (-1500, -400, 400, 1200),
        "CT-Spawn": (-400, 600, -2200, -1200),
        "T-Spawn":  (-200, 600, 1000, 1800),
    },
    "nuke": {
        "Outside":  (-1800, 200, -1200, 600),
        "Ramp":     (-500, 600, 600, 1600),
        "A-Site":   (-400, 700, -1800, -600),
        "B-Site":   (-500, 600, -1800, -600),
        "Lobby":    (600, 1500, -400, 600),
        "CT-Spawn": (-1200, 0, -2600, -1800),
        "T-Spawn":  (500, 1500, 600, 1500),
    },
    "vertigo": {
        "A-Site":   (-400, 600, -400, 500),
        "A-Ramp":   (-1000, -300, -200, 600),
        "Mid":      (-800, 0, -1200, -400),
        "B-Site":   (-1800, -600, -1000, 0),
        "CT-Spawn": (-200, 600, -1800, -800),
        "T-Spawn":  (-400, 600, 600, 1400),
    },
    "overpass": {
        "A-Site":   (-2800, -1600, -1400, -400),
        "A-Long":   (-2200, -1200, -400, 600),
        "Toilets":  (-3400, -2600, -600, 200),
        "Mid":      (-1600, -600, -800, 200),
        "B-Site":   (-800, 400, -2000, -1000),
        "B-Short":  (-600, 200, -1000, -200),
        "CT-Spawn": (-1800, -800, -2200, -1400),
        "T-Spawn":  (-1600, -600, 600, 1400),
    },
}


def _classify_zone(x: float, y: float, map_name: str) -> str:
    """Classify game coordinates into a named zone. Returns 'Other' if no match."""
    zones = MAP_ZONES.get(map_name.lower(), {})
    for zone_name, (x_min, x_max, y_min, y_max) in zones.items():
        if x_min <= x <= x_max and y_min <= y <= y_max:
            return zone_name
    return "Other"


def _build_zone_analysis(cfg: dict) -> dict:
    """Aggregate kill/death positions across all exports, grouped by map and zone."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    # Per-map zone aggregates: map -> zone -> {kills, deaths, hs_kills, hs_deaths}
    map_zones: dict[str, dict[str, dict]] = {}
    total_matches = 0
    total_positions = 0
    maps_seen: set[str] = set()
    raw_exports: list[dict] = []

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        positions = data.get("kill_positions", [])
        if not positions:
            continue
        raw_exports.append(data)

        map_name = data.get("match", {}).get("map", "").lower()
        if not map_name:
            continue

        maps_seen.add(map_name)
        total_matches += 1

        if map_name not in map_zones:
            map_zones[map_name] = {}

        for pos in positions:
            total_positions += 1
            is_kill = pos.get("t") == "k"
            x = pos.get("x", 0)
            y = pos.get("y", 0)
            zone = _classify_zone(x, y, map_name)

            if zone not in map_zones[map_name]:
                map_zones[map_name][zone] = {
                    "kills": 0, "deaths": 0,
                    "hs_kills": 0, "hs_deaths": 0,
                    "weapons_kill": {}, "weapons_death": {},
                }
            z = map_zones[map_name][zone]
            weapon = pos.get("w", "unknown").replace("weapon_", "")

            if is_kill:
                z["kills"] += 1
                if pos.get("hs"):
                    z["hs_kills"] += 1
                z["weapons_kill"][weapon] = z["weapons_kill"].get(weapon, 0) + 1
            else:
                z["deaths"] += 1
                if pos.get("hs"):
                    z["hs_deaths"] += 1
                z["weapons_death"][weapon] = z["weapons_death"].get(weapon, 0) + 1

    if not map_zones:
        return {"has_data": False}

    # Build per-map summaries
    maps_data = {}
    global_tips = []
    worst_zone = None  # (map, zone, kd)
    best_zone = None

    for map_name in sorted(map_zones.keys()):
        zones = map_zones[map_name]
        zone_list = []
        map_kills = 0
        map_deaths = 0

        for zone_name, z in sorted(zones.items(), key=lambda x: x[1]["kills"] + x[1]["deaths"], reverse=True):
            total = z["kills"] + z["deaths"]
            kd = round(z["kills"] / z["deaths"], 2) if z["deaths"] else (z["kills"] if z["kills"] else 0)
            hs_pct = round(z["hs_kills"] / z["kills"] * 100, 1) if z["kills"] else 0
            top_kill_wpn = max(z["weapons_kill"], key=z["weapons_kill"].get) if z["weapons_kill"] else "-"
            top_death_wpn = max(z["weapons_death"], key=z["weapons_death"].get) if z["weapons_death"] else "-"
            map_kills += z["kills"]
            map_deaths += z["deaths"]

            zone_entry = {
                "name": zone_name,
                "kills": z["kills"],
                "deaths": z["deaths"],
                "total": total,
                "kd": kd,
                "hs_pct": hs_pct,
                "top_kill_weapon": top_kill_wpn,
                "top_death_weapon": top_death_wpn,
            }
            zone_list.append(zone_entry)

            # Track global best/worst (minimum 5 events to be relevant)
            if total >= 5:
                if worst_zone is None or kd < worst_zone[2]:
                    worst_zone = (map_name, zone_name, kd, z["kills"], z["deaths"])
                if best_zone is None or kd > best_zone[2]:
                    best_zone = (map_name, zone_name, kd, z["kills"], z["deaths"])

        map_kd = round(map_kills / map_deaths, 2) if map_deaths else 0
        maps_data[map_name] = {
            "zones": zone_list,
            "kills": map_kills,
            "deaths": map_deaths,
            "kd": map_kd,
        }

    # Nur Zonen, deren Duellquote belastbar von deinen uebrigen Duellen
    # auf derselben Map und Seite abweicht (zones.py, Bonferroni je Map).
    # Frueher: K/D < 0.8 bzw. >= 1.5 einer Rechteck-Zone, ohne Unsicherheit.
    from ..live_plan import pretty_place
    from ..zones import analyse as analyse_zones
    for z in [z for z in analyse_zones(raw_exports) if z.solid][:6]:
        global_tips.append({
            "type": "warning" if z.cmp.b_better else "success",
            "text": f"{z.map} {z.side}, {pretty_place(z.place)}: {z.won}/{z.duels} Duelle gewonnen "
                    f"({z.rate} %) gegen {z.rest_rate} % an deinen übrigen Stellen ({z.cmp.note('Duelle')}).",
        })

    # Map list for template selector
    map_list = sorted(maps_data.keys())
    default_map = map_list[0] if map_list else ""

    return {
        "has_data": True,
        "total_matches": total_matches,
        "total_positions": total_positions,
        "maps": maps_data,
        "map_list": map_list,
        "default_map": default_map,
        "tips": global_tips[:6],
        "supported_maps": list(MAP_ZONES.keys()),
    }


# ── Muskelgedaechtnis / Motor Skills Tracker ─────────────
def _build_motor_skills(cfg: dict) -> dict:
    """Track motor skill metrics over time: counter-strafe, crosshair, spray, accuracy."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    entries = []  # chronological match entries with motor skill values

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        match = data.get("match", {})
        player = data.get("player", {})
        if not player:
            continue

        cp = player.get("crosshair_placement", {})
        sp = player.get("spray_control", {})

        entries.append({
            "date": match.get("date", ""),
            "map": match.get("map", "?"),
            "counter_strafe": player.get("counter_strafe_score", 0) or player.get("counter_strafe_pct", 0),
            "crosshair": _crosshair_value(cp),
            "crosshair_kills": cp.get("kills_analyzed", 0),
            "recoil_index": sp.get("avg_recoil_index", 0) if sp else 0,
            "burst_kills": _spray_count(sp, "burst"),
            "spray_kills": _spray_count(sp, "spray"),
            "accuracy": player.get("accuracy", 0),
            "avg_inaccuracy": player.get("avg_inaccuracy_move", 0),
            "hs_pct": player.get("hs_pct", 0),
        })

    if len(entries) < 3:
        return {"has_data": False}

    # Define skills with metadata
    skills = [
        {
            "key": "counter_strafe", "label": "Counter-Strafe",
            "desc": "Anteil stehender Schuesse — misst Bewegungskontrolle",
            "unit": "%", "higher_better": True, "icon": "footprints",
            "color": "#4ade80",
        },
        {
            "key": "crosshair", "label": "Crosshair Placement",
            "desc": "Grad-Abweichung zum Gegnerkopf — niedriger = besser",
            "unit": "°", "higher_better": False, "icon": "crosshair",
            "color": "#f87171",
        },
        {
            "key": "recoil_index", "label": "Spray Control",
            "desc": "Recoil-Index — niedriger = praeziserer Spray",
            "unit": "", "higher_better": False, "icon": "target",
            "color": "#fbbf24",
        },
        {
            "key": "hs_pct", "label": "Headshot-Rate",
            "desc": "Anteil Kopfschuesse an allen Kills",
            "unit": "%", "higher_better": True, "icon": "zap",
            "color": "#9184d9",
        },
    ]

    # Compute per-skill stats
    RECENT = 10
    n = len(entries)
    skill_data = []
    tips = []

    for sk in skills:
        key = sk["key"]
        values = [e[key] for e in entries if e[key] > 0]
        if len(values) < 3:
            continue

        current = values[-1]
        all_avg = round(sum(values) / len(values), 1)
        best = round(max(values), 1) if sk["higher_better"] else round(min(values), 1)
        worst = round(min(values), 1) if sk["higher_better"] else round(max(values), 1)

        # Trend: letzte 10 Matches gegen alle davor, ueber evidence.py.
        # Frueher galt jede Differenz Erste 5 -> Letzte 5 als "verbessert"
        # und ab 2-3 Einheiten als Tipp - ohne Blick auf die Streuung.
        recent, before = values[-RECENT:], values[:-RECENT]
        cmp = compare_groups(recent, before, higher_is_better=sk["higher_better"],
                             comparisons=len(skills))
        recent_avg = round(sum(recent) / len(recent), 1)
        before_avg = round(sum(before) / len(before), 1) if before else None
        improved = bool(cmp and cmp.a_better)
        if cmp is None:
            trend, trend_label = "open", f"zu wenige Matches (je {MIN_PER_GROUP} nötig)"
        elif cmp.a_better:
            trend, trend_label = "up", "belastbar verbessert"
        elif cmp.b_better:
            trend, trend_label = "down", "belastbar verschlechtert"
        elif cmp.no_difference:
            trend, trend_label = "flat", "belegt stabil"
        else:
            trend, trend_label = "open", "noch nicht entscheidbar"

        # Rolling 5-match averages for chart
        rolling = []
        for i in range(len(values)):
            window = values[max(0, i - 4):i + 1]
            rolling.append(round(sum(window) / len(window), 1))

        skill_data.append({
            **sk,
            "current": current,
            "all_avg": all_avg,
            "best": best,
            "worst": worst,
            "recent_avg": recent_avg,
            "before_avg": before_avg,
            "recent_n": len(recent),
            "improved": improved,
            "trend": trend,
            "trend_label": trend_label,
            "trend_note": cmp.note() if cmp else "",
            "values": values,
            "rolling": rolling,
            "count": len(values),
        })

        if trend in ("up", "down"):
            tips.append({
                "type": "success" if trend == "up" else "warning",
                "text": f"{sk['label']} {trend_label}: letzte {len(recent)} Matches {recent_avg}{sk['unit']} "
                        f"gegen {before_avg}{sk['unit']} davor ({cmp.note()}).",
            })

    if not skill_data:
        return {"has_data": False}

    # Chart labels (match dates)
    chart_labels = [e.get("date", "")[-5:] + " " + e.get("map", "")[:3] for e in entries]

    return {
        "has_data": True,
        "total_matches": n,
        "skills": skill_data,
        "tips": tips[:6],
        "chart_labels": chart_labels,
    }
