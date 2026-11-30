"""Daten fuer die Analyse-Seiten Duelle, CT/T, Pistol, Tilt, Rollen und Gegner-Prognose.

Aus web/app.py ausgelagert (reine Builder ohne Flask-Bezug; die Routen bleiben
in app.py). Jede Funktion liest die Exporte des eigenen Spielers aus dem Vault.
"""

from __future__ import annotations

import json
from pathlib import Path

from ..evidence import MIN_PER_GROUP, compare_groups, compare_rates
from ..obsidian import export_sort_key


# ── Duell-Analyse ───────────────────────────────────────────
def _build_duel_analysis(cfg: dict) -> dict:
    """Analyze 1v1 duel patterns: weapons, distances, opponents, and fight outcomes."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    import math

    # Aggregators
    total_kills = 0
    total_deaths = 0
    total_hs_kills = 0
    total_hs_deaths = 0
    weapon_kills: dict[str, int] = {}
    weapon_deaths: dict[str, int] = {}
    weapon_hs_kills: dict[str, int] = {}
    weapon_hs_deaths: dict[str, int] = {}
    opponent_duels: dict[str, dict] = {}  # name -> {kills, deaths, hs_k, hs_d, weapons_k, weapons_d}
    distances: list[float] = []
    dist_kills = {"close": 0, "mid": 0, "long": 0}
    opening_wins = 0
    opening_losses = 0
    # Fight timing: when in the round did kills/deaths happen (pct of round)
    kill_timings: list[float] = []
    death_timings: list[float] = []
    # Per-match trend
    match_duels: list[dict] = []
    match_count = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        mi = data.get("match", {})
        pl = data.get("player", {})
        timeline = data.get("round_timeline", [])
        positions = data.get("kill_positions", [])
        duel_matrix = data.get("duel_matrix", [])

        if not timeline and not duel_matrix:
            continue

        match_count += 1
        m_kills = 0
        m_deaths = 0
        m_hs_k = 0
        m_hs_d = 0

        # Engagement distances from player stats
        eng = pl.get("engagement_distance", {})
        dist_kills["close"] += eng.get("close", 0)
        dist_kills["mid"] += eng.get("mid", 0)
        dist_kills["long"] += eng.get("long", 0)
        if eng.get("avg"):
            distances.append(eng["avg"])

        # Opening duels
        opening_wins += pl.get("opening_kills", 0)
        opening_losses += pl.get("opening_deaths", 0)

        # Duel matrix opponents
        if isinstance(duel_matrix, list):
            for opp in duel_matrix:
                name = opp.get("name", "?")
                if name not in opponent_duels:
                    opponent_duels[name] = {"kills": 0, "deaths": 0, "hs_k": 0, "hs_d": 0,
                                            "weapons_k": {}, "weapons_d": {}, "matches": 0}
                opponent_duels[name]["kills"] += opp.get("kills", 0)
                opponent_duels[name]["deaths"] += opp.get("deaths", 0)
                opponent_duels[name]["hs_k"] += opp.get("hs_kills", 0)
                opponent_duels[name]["hs_d"] += opp.get("hs_deaths", 0)
                opponent_duels[name]["matches"] += 1
                for w in opp.get("top_weapons", []):
                    opponent_duels[name]["weapons_k"][w] = opponent_duels[name]["weapons_k"].get(w, 0) + 1

        # Kill/death events from timeline
        for rd in timeline:
            for e in rd.get("events", []):
                etype = e.get("type")
                if etype == "kill":
                    w = e.get("weapon", "unknown").replace("weapon_", "")
                    hs = e.get("headshot", False)
                    pct = e.get("pct", 50)
                    m_kills += 1
                    total_kills += 1
                    weapon_kills[w] = weapon_kills.get(w, 0) + 1
                    if hs:
                        m_hs_k += 1
                        total_hs_kills += 1
                        weapon_hs_kills[w] = weapon_hs_kills.get(w, 0) + 1
                    kill_timings.append(pct)
                elif etype == "death":
                    w = e.get("weapon", "unknown").replace("weapon_", "")
                    hs = e.get("headshot", False)
                    pct = e.get("pct", 50)
                    killer = e.get("killer", "?")
                    m_deaths += 1
                    total_deaths += 1
                    weapon_deaths[w] = weapon_deaths.get(w, 0) + 1
                    if hs:
                        m_hs_d += 1
                        total_hs_deaths += 1
                        weapon_hs_deaths[w] = weapon_hs_deaths.get(w, 0) + 1
                    death_timings.append(pct)
                    # Track death weapons by opponent
                    if killer and killer != "?" and killer in opponent_duels:
                        opponent_duels[killer]["weapons_d"][w] = opponent_duels[killer]["weapons_d"].get(w, 0) + 1

        # Kill positions for distance calculation
        for kp in positions:
            if kp.get("t") == "k":
                dx = kp.get("x", 0) - kp.get("ex", 0)
                dy = kp.get("y", 0) - kp.get("ey", 0)
                dist = math.sqrt(dx * dx + dy * dy)
                distances.append(dist)

        match_duels.append({
            "date": mi.get("date", "?"),
            "map": mi.get("map", "?"),
            "kills": m_kills,
            "deaths": m_deaths,
            "hs_kills": m_hs_k,
            "hs_deaths": m_hs_d,
            "hs_pct": round(m_hs_k / m_kills * 100, 1) if m_kills else 0,
            "kd": round(m_kills / max(m_deaths, 1), 2),
        })

    if not match_duels:
        return {"has_data": False}

    # ── Weapon Duel Stats ──
    all_weapons = set(weapon_kills.keys()) | set(weapon_deaths.keys())
    weapon_stats = []
    for w in all_weapons:
        k = weapon_kills.get(w, 0)
        d = weapon_deaths.get(w, 0)
        total = k + d
        if total < 2:
            continue
        weapon_stats.append({
            "weapon": w,
            "kills": k,
            "deaths": d,
            "total": total,
            "kd": round(k / max(d, 1), 2),
            "win_rate": round(k / total * 100, 1),
            "hs_kills": weapon_hs_kills.get(w, 0),
            "hs_deaths": weapon_hs_deaths.get(w, 0),
            "hs_pct": round(weapon_hs_kills.get(w, 0) / k * 100, 1) if k else 0,
        })
    weapon_stats.sort(key=lambda w: w["total"], reverse=True)

    # ── Opponent Rankings ──
    opponent_list = []
    for name, info in opponent_duels.items():
        total = info["kills"] + info["deaths"]
        if total < 2:
            continue
        fav_weapon = max(info["weapons_k"], key=info["weapons_k"].get) if info["weapons_k"] else "?"
        killed_by = max(info["weapons_d"], key=info["weapons_d"].get) if info["weapons_d"] else "?"
        opponent_list.append({
            "name": name,
            "kills": info["kills"],
            "deaths": info["deaths"],
            "total": total,
            "kd": round(info["kills"] / max(info["deaths"], 1), 2),
            "win_rate": round(info["kills"] / total * 100, 1),
            "hs_pct": round(info["hs_k"] / info["kills"] * 100, 1) if info["kills"] else 0,
            "matches": info["matches"],
            "fav_weapon": fav_weapon,
            "killed_by": killed_by,
        })
    opponent_list.sort(key=lambda o: o["total"], reverse=True)

    # Nemeses (worst KD, min 3 duels)
    nemeses = sorted([o for o in opponent_list if o["total"] >= 3 and o["kd"] < 1.0],
                     key=lambda o: o["kd"])[:5]
    # Victims (best KD, min 3 duels)
    victims = sorted([o for o in opponent_list if o["total"] >= 3 and o["kd"] > 1.0],
                     key=lambda o: -o["kd"])[:5]

    # ── Distance breakdown ──
    avg_dist = round(sum(distances) / len(distances), 1) if distances else 0
    dist_total_k = dist_kills["close"] + dist_kills["mid"] + dist_kills["long"]
    dist_pcts = {k: round(v / dist_total_k * 100, 1) if dist_total_k else 0 for k, v in dist_kills.items()}

    # ── Opening duels ──
    opening_total = opening_wins + opening_losses
    opening_wr = round(opening_wins / opening_total * 100, 1) if opening_total else 0

    # ── Headshot analysis ──
    hs_kill_pct = round(total_hs_kills / total_kills * 100, 1) if total_kills else 0
    hs_death_pct = round(total_hs_deaths / total_deaths * 100, 1) if total_deaths else 0

    # ── Kill/Death timing distribution ──
    def _timing_buckets(timings: list[float]) -> dict:
        buckets = {"early": 0, "mid": 0, "late": 0}
        for t in timings:
            if t <= 33:
                buckets["early"] += 1
            elif t <= 66:
                buckets["mid"] += 1
            else:
                buckets["late"] += 1
        total = len(timings) or 1
        return {k: {"count": v, "pct": round(v / total * 100, 1)} for k, v in buckets.items()}

    kill_timing_dist = _timing_buckets(kill_timings)
    death_timing_dist = _timing_buckets(death_timings)

    # ── Trend (last 20 matches) ──
    trend = match_duels[-20:] if match_duels else []

    # ── Insights ──
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    insights = []

    return {
        "has_data": True,
        "match_count": match_count,
        "total_kills": total_kills,
        "total_deaths": total_deaths,
        "overall_kd": round(total_kills / max(total_deaths, 1), 2),
        "hs_kill_pct": hs_kill_pct,
        "hs_death_pct": hs_death_pct,
        "opening": {"wins": opening_wins, "losses": opening_losses, "total": opening_total, "wr": opening_wr},
        "distance": {"avg": avg_dist, "close": dist_kills["close"], "mid": dist_kills["mid"], "long": dist_kills["long"],
                     "pcts": dist_pcts},
        "weapon_stats": weapon_stats[:15],
        "opponent_list": opponent_list[:20],
        "nemeses": nemeses,
        "victims": victims,
        "kill_timing": kill_timing_dist,
        "death_timing": death_timing_dist,
        "trend": trend,
        "insights": insights,
    }


# ── Side Split Analysis ──────────────────────────────────────
def _build_side_analysis(cfg: dict) -> dict:
    """Deep CT vs T side performance comparison with per-map breakdown."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    # Aggregators
    ct = {"kills": 0, "deaths": 0, "rounds": 0, "rounds_won": 0, "plants_stopped": 0, "defuses": 0,
          "opening_kills": 0, "opening_deaths": 0, "hs_kills": 0}
    t = {"kills": 0, "deaths": 0, "rounds": 0, "rounds_won": 0, "plants": 0, "self_plants": 0,
         "opening_kills": 0, "opening_deaths": 0, "hs_kills": 0}
    ct_weapons: dict[str, int] = {}
    t_weapons: dict[str, int] = {}
    map_sides: dict[str, dict] = {}  # map -> {ct_rounds, ct_won, t_rounds, t_won, ct_kills, ...}
    match_trend: list[dict] = []
    match_count = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        mi = data.get("match", {})
        pl = data.get("player", {})
        timeline = data.get("round_timeline", [])
        side_split = pl.get("side_split", {})

        if not timeline:
            continue

        match_count += 1
        map_name = mi.get("map", "?")

        if map_name not in map_sides:
            map_sides[map_name] = {"ct_rounds": 0, "ct_won": 0, "t_rounds": 0, "t_won": 0,
                                   "ct_kills": 0, "ct_deaths": 0, "t_kills": 0, "t_deaths": 0, "matches": 0}
        map_sides[map_name]["matches"] += 1

        m_ct_k = side_split.get("ct_kills", 0)
        m_ct_d = side_split.get("ct_deaths", 0)
        m_t_k = side_split.get("t_kills", 0)
        m_t_d = side_split.get("t_deaths", 0)

        ct["kills"] += m_ct_k
        ct["deaths"] += m_ct_d
        t["kills"] += m_t_k
        t["deaths"] += m_t_d

        map_sides[map_name]["ct_kills"] += m_ct_k
        map_sides[map_name]["ct_deaths"] += m_ct_d
        map_sides[map_name]["t_kills"] += m_t_k
        map_sides[map_name]["t_deaths"] += m_t_d

        m_ct_rounds = 0
        m_ct_won = 0
        m_t_rounds = 0
        m_t_won = 0

        for rd in timeline:
            side = rd.get("side", "?")
            won = rd.get("won", False)
            events = rd.get("events", [])
            kills_in_round = rd.get("player_kills", 0)
            died_early = rd.get("died_early", False)

            if side == "CT":
                ct["rounds"] += 1
                m_ct_rounds += 1
                map_sides[map_name]["ct_rounds"] += 1
                if won:
                    ct["rounds_won"] += 1
                    m_ct_won += 1
                    map_sides[map_name]["ct_won"] += 1

                # Track CT-specific events
                for e in events:
                    if e.get("type") == "bomb_defuse" and e.get("is_self"):
                        ct["defuses"] += 1
                    if e.get("type") == "kill":
                        w = e.get("weapon", "").replace("weapon_", "")
                        ct_weapons[w] = ct_weapons.get(w, 0) + 1
                        if e.get("headshot"):
                            ct["hs_kills"] += 1
                    if e.get("type") == "death" and died_early:
                        ct["opening_deaths"] += 1

                if kills_in_round > 0 and not any(
                    e.get("type") == "kill" for e2 in events
                    for e in [e2]
                    if events.index(e2) > 0
                ):
                    pass  # first kill tracking handled below

            elif side == "T":
                t["rounds"] += 1
                m_t_rounds += 1
                map_sides[map_name]["t_rounds"] += 1
                if won:
                    t["rounds_won"] += 1
                    m_t_won += 1
                    map_sides[map_name]["t_won"] += 1

                for e in events:
                    if e.get("type") == "bomb_plant":
                        t["plants"] += 1
                        if e.get("is_self"):
                            t["self_plants"] += 1
                    if e.get("type") == "kill":
                        w = e.get("weapon", "").replace("weapon_", "")
                        t_weapons[w] = t_weapons.get(w, 0) + 1
                        if e.get("headshot"):
                            t["hs_kills"] += 1
                    if e.get("type") == "death" and died_early:
                        t["opening_deaths"] += 1

        match_trend.append({
            "date": mi.get("date", "?"),
            "map": map_name,
            "ct_kd": round(m_ct_k / max(m_ct_d, 1), 2),
            "t_kd": round(m_t_k / max(m_t_d, 1), 2),
            "ct_wr": round(m_ct_won / max(m_ct_rounds, 1) * 100, 1),
            "t_wr": round(m_t_won / max(m_t_rounds, 1) * 100, 1),
            "ct_rounds": m_ct_rounds,
            "t_rounds": m_t_rounds,
        })

    if not match_trend:
        return {"has_data": False}

    # ── Computed stats ──
    ct_kd = round(ct["kills"] / max(ct["deaths"], 1), 2)
    t_kd = round(t["kills"] / max(t["deaths"], 1), 2)
    ct_wr = round(ct["rounds_won"] / max(ct["rounds"], 1) * 100, 1)
    t_wr = round(t["rounds_won"] / max(t["rounds"], 1) * 100, 1)
    ct_hs = round(ct["hs_kills"] / max(ct["kills"], 1) * 100, 1) if ct["kills"] else 0
    t_hs = round(t["hs_kills"] / max(t["kills"], 1) * 100, 1) if t["kills"] else 0
    ct_kpr = round(ct["kills"] / max(ct["rounds"], 1), 2)
    t_kpr = round(t["kills"] / max(t["rounds"], 1), 2)
    ct_dpr = round(ct["deaths"] / max(ct["rounds"], 1), 2)
    t_dpr = round(t["deaths"] / max(t["rounds"], 1), 2)

    # ── Dominant side ──
    dominant = "CT" if ct_wr > t_wr + 3 else ("T" if t_wr > ct_wr + 3 else "Balanced")

    # ── Top weapons per side ──
    ct_top_weapons = sorted(ct_weapons.items(), key=lambda x: x[1], reverse=True)[:5]
    t_top_weapons = sorted(t_weapons.items(), key=lambda x: x[1], reverse=True)[:5]

    # ── Map-specific side performance ──
    map_stats = []
    for m, s in sorted(map_sides.items(), key=lambda x: x[1]["matches"], reverse=True):
        if s["matches"] < 1:
            continue
        m_ct_wr = round(s["ct_won"] / max(s["ct_rounds"], 1) * 100, 1)
        m_t_wr = round(s["t_won"] / max(s["t_rounds"], 1) * 100, 1)
        m_ct_kd = round(s["ct_kills"] / max(s["ct_deaths"], 1), 2)
        m_t_kd = round(s["t_kills"] / max(s["t_deaths"], 1), 2)
        map_stats.append({
            "map": m,
            "matches": s["matches"],
            "ct_rounds": s["ct_rounds"], "ct_won": s["ct_won"], "ct_wr": m_ct_wr,
            "t_rounds": s["t_rounds"], "t_won": s["t_won"], "t_wr": m_t_wr,
            "ct_kd": m_ct_kd, "t_kd": m_t_kd,
            "dominant": "CT" if m_ct_wr > m_t_wr + 5 else ("T" if m_t_wr > m_ct_wr + 5 else "="),
        })

    # ── Insights ──
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    insights = []

    return {
        "has_data": True,
        "match_count": match_count,
        "ct": {"kills": ct["kills"], "deaths": ct["deaths"], "kd": ct_kd, "rounds": ct["rounds"],
               "rounds_won": ct["rounds_won"], "wr": ct_wr, "hs_pct": ct_hs,
               "kpr": ct_kpr, "dpr": ct_dpr, "defuses": ct["defuses"]},
        "t": {"kills": t["kills"], "deaths": t["deaths"], "kd": t_kd, "rounds": t["rounds"],
              "rounds_won": t["rounds_won"], "wr": t_wr, "hs_pct": t_hs,
              "kpr": t_kpr, "dpr": t_dpr, "plants": t["plants"], "self_plants": t["self_plants"]},
        "dominant": dominant,
        "ct_top_weapons": [{"weapon": w, "kills": c} for w, c in ct_top_weapons],
        "t_top_weapons": [{"weapon": w, "kills": c} for w, c in t_top_weapons],
        "map_stats": map_stats,
        "trend": match_trend[-20:],
        "insights": insights,
    }


# ── Pistol-Runden-Labor ─────────────────────────────────────
def _build_pistol_analysis(cfg: dict) -> dict:
    """Analyze pistol round performance across all matches."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    # Aggregate accumulators
    totals = {
        "rounds": 0, "won": 0,
        "ct_rounds": 0, "ct_won": 0,
        "t_rounds": 0, "t_won": 0,
        "kills": 0, "deaths": 0, "headshots": 0,
        "opening_attempts": 0, "opening_wins": 0,
        "ct_kills": 0, "ct_deaths": 0,
        "t_kills": 0, "t_deaths": 0,
    }
    weapon_kills: dict[str, int] = {}
    per_map: dict[str, dict] = {}
    match_trend: list[dict] = []
    conversion_data: list[dict] = []  # pistol win → half win tracking

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        match = data.get("match", {})
        timeline = data.get("round_timeline", [])
        if not timeline:
            continue

        map_name = match.get("map", "?")
        total_rounds = match.get("total_rounds", 24)
        second_half_start = total_rounds // 2 + 1 if total_rounds else 13
        pistol_nums = {1, second_half_start}

        match_pistol_kills = 0
        match_pistol_deaths = 0
        match_pistol_won = 0
        match_pistol_total = 0

        # Track half performance for conversion
        first_half_won = 0
        first_half_total = 0
        second_half_won = 0
        second_half_total = 0
        first_pistol_won = None
        second_pistol_won = None

        for rd in timeline:
            rnum = rd.get("round", 0)
            won = rd.get("won", False)
            side = rd.get("side", "?")

            # Track half stats for conversion
            if rnum < second_half_start:
                first_half_total += 1
                if won:
                    first_half_won += 1
            else:
                second_half_total += 1
                if won:
                    second_half_won += 1

            if rnum not in pistol_nums:
                continue

            # This is a pistol round
            events = rd.get("events", [])
            kill_events = [e for e in events if e.get("type") == "kill"]
            death_events = [e for e in events if e.get("type") == "death"]
            kills = len(kill_events)
            deaths = len(death_events)
            hs = sum(1 for k in kill_events if k.get("headshot", False))

            totals["rounds"] += 1
            totals["kills"] += kills
            totals["deaths"] += deaths
            totals["headshots"] += hs
            match_pistol_kills += kills
            match_pistol_deaths += deaths
            match_pistol_total += 1

            if won:
                totals["won"] += 1
                match_pistol_won += 1

            # Side split
            if side == "CT":
                totals["ct_rounds"] += 1
                totals["ct_kills"] += kills
                totals["ct_deaths"] += deaths
                if won:
                    totals["ct_won"] += 1
            elif side == "T":
                totals["t_rounds"] += 1
                totals["t_kills"] += kills
                totals["t_deaths"] += deaths
                if won:
                    totals["t_won"] += 1

            # Opening duel (first event in round)
            if events:
                first_evt = events[0]
                if first_evt.get("type") in ("kill", "death"):
                    totals["opening_attempts"] += 1
                    if first_evt["type"] == "kill":
                        totals["opening_wins"] += 1

            # Weapon tracking
            for k in kill_events:
                w = k.get("weapon", "unknown")
                weapon_kills[w] = weapon_kills.get(w, 0) + 1

            # Per-map
            if map_name not in per_map:
                per_map[map_name] = {"rounds": 0, "won": 0, "kills": 0, "deaths": 0,
                                     "ct_rounds": 0, "ct_won": 0, "t_rounds": 0, "t_won": 0}
            pm = per_map[map_name]
            pm["rounds"] += 1
            pm["kills"] += kills
            pm["deaths"] += deaths
            if won:
                pm["won"] += 1
            if side == "CT":
                pm["ct_rounds"] += 1
                if won:
                    pm["ct_won"] += 1
            elif side == "T":
                pm["t_rounds"] += 1
                if won:
                    pm["t_won"] += 1

            # Track which pistol this is for conversion
            if rnum == 1:
                first_pistol_won = won
            elif rnum == second_half_start:
                second_pistol_won = won

        # Conversion data (pistol win → half win rate)
        if first_pistol_won is not None and first_half_total > 0:
            conversion_data.append({
                "pistol_won": first_pistol_won,
                "half": "first",
                "half_wr": round(first_half_won / first_half_total * 100, 1),
            })
        if second_pistol_won is not None and second_half_total > 0:
            conversion_data.append({
                "pistol_won": second_pistol_won,
                "half": "second",
                "half_wr": round(second_half_won / second_half_total * 100, 1),
            })

        # Match trend entry
        if match_pistol_total > 0:
            match_trend.append({
                "date": match.get("date", "?"),
                "map": map_name,
                "pistol_rounds": match_pistol_total,
                "pistol_won": match_pistol_won,
                "kills": match_pistol_kills,
                "deaths": match_pistol_deaths,
            })

    if totals["rounds"] == 0:
        return {"has_data": False}

    # Compute aggregates
    wr = round(totals["won"] / totals["rounds"] * 100, 1)
    kd = round(totals["kills"] / max(totals["deaths"], 1), 2)
    kpr = round(totals["kills"] / totals["rounds"], 2)
    hs_pct = round(totals["headshots"] / max(totals["kills"], 1) * 100, 1)

    ct_wr = round(totals["ct_won"] / max(totals["ct_rounds"], 1) * 100, 1)
    t_wr = round(totals["t_won"] / max(totals["t_rounds"], 1) * 100, 1)
    ct_kd = round(totals["ct_kills"] / max(totals["ct_deaths"], 1), 2)
    t_kd = round(totals["t_kills"] / max(totals["t_deaths"], 1), 2)

    opening_wr = round(totals["opening_wins"] / max(totals["opening_attempts"], 1) * 100, 1)

    # Conversion rates
    pw_halves = [c for c in conversion_data if c["pistol_won"]]
    pl_halves = [c for c in conversion_data if not c["pistol_won"]]
    conv_win = round(sum(c["half_wr"] for c in pw_halves) / len(pw_halves), 1) if pw_halves else 0
    conv_loss = round(sum(c["half_wr"] for c in pl_halves) / len(pl_halves), 1) if pl_halves else 0

    # Top weapons
    top_weapons = sorted(weapon_kills.items(), key=lambda x: -x[1])[:8]

    # Per-map summaries
    map_list = []
    for mname, pm in sorted(per_map.items(), key=lambda x: -x[1]["rounds"]):
        m_wr = round(pm["won"] / max(pm["rounds"], 1) * 100, 1)
        m_kd = round(pm["kills"] / max(pm["deaths"], 1), 2)
        m_ct_wr = round(pm["ct_won"] / max(pm["ct_rounds"], 1) * 100, 1) if pm["ct_rounds"] else 0
        m_t_wr = round(pm["t_won"] / max(pm["t_rounds"], 1) * 100, 1) if pm["t_rounds"] else 0
        map_list.append({
            "map": mname, "rounds": pm["rounds"], "won": pm["won"],
            "wr": m_wr, "kd": m_kd,
            "ct_rounds": pm["ct_rounds"], "ct_wr": m_ct_wr,
            "t_rounds": pm["t_rounds"], "t_wr": m_t_wr,
        })

    # Trend: rolling 5 match average
    trend_chart = []
    for i, mt in enumerate(match_trend):
        window = match_trend[max(0, i - 4):i + 1]
        avg_wr = round(sum(m["pistol_won"] for m in window) / max(sum(m["pistol_rounds"] for m in window), 1) * 100, 1)
        trend_chart.append({
            "date": mt["date"], "map": mt["map"],
            "wr": avg_wr,
            "kills": mt["kills"], "deaths": mt["deaths"],
        })

    # Coaching tips
    tips = []

    # CT gegen T als Vergleich zweier Quoten. Frueher genuegten 15
    # Prozentpunkte Abstand fuer "deutlich staerker" - bei rund 30
    # Pistolrunden je Seite liegt das noch im Rauschen.
    side_cmp = compare_rates(totals["ct_won"], totals["ct_rounds"],
                             totals["t_won"], totals["t_rounds"])
    if side_cmp and side_cmp.a_better:
        tips.append({"type": "info", "text": f"CT-Pistol belastbar staerker ({ct_wr}%) als T ({t_wr}%) — T-Execs und Glock-Rushes ueberarbeiten. ({side_cmp.note('Runden')})"})
    elif side_cmp and side_cmp.b_better:
        tips.append({"type": "info", "text": f"T-Pistol belastbar staerker ({t_wr}%) als CT ({ct_wr}%) — CT-Setup und USP-Aim ueberarbeiten. ({side_cmp.note('Runden')})"})
    elif side_cmp and abs(ct_wr - t_wr) > 15:
        tips.append({"type": "info", "text": f"CT {ct_wr}% gegen T {t_wr}% in Pistolrunden — {side_cmp.note('Runden')}. Ob eine Seite wirklich schwaecher ist, laesst sich daraus noch nicht sagen."})

    if opening_wr >= 60:
        tips.append({"type": "positive", "text": f"Opening-Duell-WR {opening_wr}% in Pistolrunden — aggressive Picks zahlen sich aus."})
    elif opening_wr < 35 and totals["opening_attempts"] >= 6:
        tips.append({"type": "warning", "text": f"Opening-WR nur {opening_wr}% in Pistolrunden — weniger Peeks, mehr Utility nutzen."})

    if hs_pct >= 55:
        tips.append({"type": "positive", "text": f"Headshot-Rate {hs_pct}% — praezises Aim mit Pistolen."})
    elif hs_pct < 30:
        tips.append({"type": "warning", "text": f"Headshot-Rate nur {hs_pct}% — langsamer zielen, Kopfhoehe halten."})

    if conv_win > 0 and conv_loss > 0:
        diff = round(conv_win - conv_loss, 1)
        tips.append({"type": "info", "text": f"Halftime-WR nach Pistol-Sieg: {conv_win}% vs. nach Pistol-Niederlage: {conv_loss}% (Δ {diff}pp)."})

    return {
        "has_data": True,
        "total_rounds": totals["rounds"],
        "total_won": totals["won"],
        "wr": wr, "kd": kd, "kpr": kpr, "hs_pct": hs_pct,
        "ct": {"rounds": totals["ct_rounds"], "won": totals["ct_won"], "wr": ct_wr, "kd": ct_kd},
        "t": {"rounds": totals["t_rounds"], "won": totals["t_won"], "wr": t_wr, "kd": t_kd},
        "opening_wr": opening_wr,
        "opening_attempts": totals["opening_attempts"],
        "opening_wins": totals["opening_wins"],
        "conv_win": conv_win, "conv_loss": conv_loss,
        "pistol_wins_count": len(pw_halves), "pistol_losses_count": len(pl_halves),
        "top_weapons": [{"weapon": w, "kills": c} for w, c in top_weapons],
        "maps": map_list,
        "trend": trend_chart[-20:],
        "tips": tips,
        "match_count": len(match_trend),
    }


# ── Tilt-Detektor & Mental-Coach ────────────────────────────
def _build_tilt_analysis(cfg: dict) -> dict:
    """Detect tilt patterns, streaks, and post-loss performance degradation."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    matches: list[dict] = []
    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        mi = data.get("match", {})
        pl = data.get("player", {})
        if not mi:
            continue
        matches.append({
            "date": mi.get("date", "?"),
            "datetime": mi.get("datetime", mi.get("date", "?")),
            "map": mi.get("map", "?"),
            "result": mi.get("result", "?"),
            "won": mi.get("result") == "Sieg",
            "score_own": mi.get("score_own", 0),
            "score_enemy": mi.get("score_enemy", 0),
            "rating": pl.get("rating", 0),
            "kd": pl.get("kd", 0),
            "adr": pl.get("adr", 0),
            "hs_pct": pl.get("hs_pct", 0),
            "utility_per_round": pl.get("utility_per_round", 0),
            "opening_kills": pl.get("opening_kills", 0),
            "opening_deaths": pl.get("opening_deaths", 0),
            "survival_rate": pl.get("survival_rate", 0),
        })

    if len(matches) < 3:
        return {"has_data": False}

    # ── Streaks ──
    streaks: list[dict] = []
    current_streak = {"type": None, "length": 0, "start": 0}
    for i, m in enumerate(matches):
        stype = "win" if m["won"] else "loss"
        if stype == current_streak["type"]:
            current_streak["length"] += 1
        else:
            if current_streak["length"] >= 2:
                streaks.append({**current_streak, "end": i - 1})
            current_streak = {"type": stype, "length": 1, "start": i}
    if current_streak["length"] >= 2:
        streaks.append({**current_streak, "end": len(matches) - 1})

    longest_win = max((s for s in streaks if s["type"] == "win"), key=lambda s: s["length"], default=None)
    longest_loss = max((s for s in streaks if s["type"] == "loss"), key=lambda s: s["length"], default=None)

    # ── Post-Win vs Post-Loss performance ──
    post_win_ratings = []
    post_loss_ratings = []
    post_win_adr = []
    post_loss_adr = []
    post_win_util = []
    post_loss_util = []
    for i in range(1, len(matches)):
        prev = matches[i - 1]
        curr = matches[i]
        # Tilt ist ein Effekt innerhalb einer Session. Das naechste Match
        # drei Tage spaeter sagt darueber nichts - es zaehlt nur, wenn es
        # am selben Tag gespielt wurde (Session-Grenze wie auf /sessions).
        # Unentschieden ist weder Sieg noch Niederlage und zaehlt nicht.
        if curr["date"] != prev["date"] or prev["result"] not in ("Sieg", "Niederlage"):
            continue
        if prev["won"]:
            post_win_ratings.append(curr["rating"])
            post_win_adr.append(curr["adr"])
            post_win_util.append(curr["utility_per_round"])
        else:
            post_loss_ratings.append(curr["rating"])
            post_loss_adr.append(curr["adr"])
            post_loss_util.append(curr["utility_per_round"])

    # Gruppe A = nach Niederlage, B = nach Sieg. "B belastbar besser"
    # heisst also: nach Niederlagen spielst du belastbar schlechter.
    rating_cmp = compare_groups(post_loss_ratings, post_win_ratings)
    adr_cmp = compare_groups(post_loss_adr, post_win_adr)
    util_cmp = compare_groups(post_loss_util, post_win_util)

    def _avg(lst):
        return round(sum(lst) / len(lst), 2) if lst else 0

    avg_rating_post_win = _avg(post_win_ratings)
    avg_rating_post_loss = _avg(post_loss_ratings)
    avg_adr_post_win = _avg(post_win_adr)
    avg_adr_post_loss = _avg(post_loss_adr)
    avg_util_post_win = _avg(post_win_util)
    avg_util_post_loss = _avg(post_loss_util)

    rating_tilt_delta = round(avg_rating_post_win - avg_rating_post_loss, 2)
    adr_tilt_delta = round(avg_adr_post_win - avg_adr_post_loss, 1)

    # ── Tilt score per match (rolling degradation) ──
    overall_rating = _avg([m["rating"] for m in matches])
    overall_adr = _avg([m["adr"] for m in matches])
    match_tilt: list[dict] = []
    consecutive_losses = 0
    for i, m in enumerate(matches):
        if m["won"]:
            consecutive_losses = 0
        else:
            consecutive_losses += 1

        # Rolling 3-match average
        window = matches[max(0, i - 2):i + 1]
        roll_rating = _avg([w["rating"] for w in window])

        # Tilt score: 0 = calm, 100 = full tilt
        rating_drop = max(0, overall_rating - roll_rating) / max(overall_rating, 0.01) * 100
        loss_pressure = min(consecutive_losses * 15, 45)
        tilt_score = min(round(rating_drop * 0.6 + loss_pressure * 0.4, 1), 100)

        match_tilt.append({
            "date": m["date"],
            "map": m["map"],
            "result": "W" if m["won"] else "L",
            "rating": m["rating"],
            "adr": m["adr"],
            "roll_rating": roll_rating,
            "tilt_score": tilt_score,
            "consecutive_losses": consecutive_losses,
        })

    # ── Tilt episodes: 3+ consecutive losses with declining rating ──
    tilt_episodes: list[dict] = []
    i = 0
    while i < len(matches):
        if not matches[i]["won"]:
            streak_start = i
            while i < len(matches) and not matches[i]["won"]:
                i += 1
            streak_len = i - streak_start
            if streak_len >= 3:
                ep_matches = matches[streak_start:i]
                ep_ratings = [m["rating"] for m in ep_matches]
                tilt_episodes.append({
                    "start_date": ep_matches[0]["date"],
                    "end_date": ep_matches[-1]["date"],
                    "length": streak_len,
                    "maps": [m["map"] for m in ep_matches],
                    "avg_rating": _avg(ep_ratings),
                    "rating_trend": round(ep_ratings[-1] - ep_ratings[0], 2),
                    "end_index": i - 1,
                })
        else:
            i += 1

    # ── Comeback: das Match direkt nach einer Episode ──
    # Frueher ueber m["date"] == end_date gesucht. Das vergleicht nur den
    # Tag und traf damit das erste Match des Tages, nicht das Ende der
    # Episode.
    comeback_idx = [ep["end_index"] + 1 for ep in tilt_episodes
                    if ep["end_index"] + 1 < len(matches)]
    comeback_ratings = [matches[j]["rating"] for j in comeback_idx]
    comeback_avg = _avg(comeback_ratings) if comeback_ratings else 0
    others = [m["rating"] for j, m in enumerate(matches) if j not in set(comeback_idx)]
    comeback_cmp = compare_groups(comeback_ratings, others)

    # ── Mentale Resilienz ──
    # Frueher eine Punktzahl 80 - |delta|*50 - 5 je Episode. Die Episoden-
    # zahl waechst mit der Zahl der gespielten Matches, die Punktzahl sank
    # also schon durch Spielen - und das Urteil darunter ("arbeite an
    # deiner mentalen Staerke") stand auf einer Differenz, die nicht von
    # Rauschen zu unterscheiden war. Jetzt entscheidet allein der Vergleich.
    if rating_cmp is None:
        resilience = {"state": "too_few", "text":
                      f"Zu wenige Paare fuer eine Aussage: {len(post_loss_ratings)} Matches nach "
                      f"Niederlagen, {len(post_win_ratings)} nach Siegen am selben Tag "
                      f"(mindestens {MIN_PER_GROUP} je Gruppe noetig)."}
    elif rating_cmp.b_better:
        resilience = {"state": "tilt", "text":
                      f"Nach Niederlagen spielst du belastbar schlechter: Rating "
                      f"{rating_cmp.mean_a} statt {rating_cmp.mean_b} ({rating_cmp.note()})."}
    elif rating_cmp.a_better:
        resilience = {"state": "strong", "text":
                      f"Nach Niederlagen spielst du belastbar besser: Rating "
                      f"{rating_cmp.mean_a} statt {rating_cmp.mean_b} ({rating_cmp.note()})."}
    elif rating_cmp.no_difference:
        resilience = {"state": "stable", "text":
                      f"Belegt stabil: Niederlagen veraendern dein naechstes Match nicht "
                      f"nennenswert ({rating_cmp.note()})."}
    else:
        resilience = {"state": "open", "text":
                      f"Noch offen. Nach Niederlagen Rating {rating_cmp.mean_a}, nach Siegen "
                      f"{rating_cmp.mean_b} - {rating_cmp.note()}. Weder Tilt noch Stabilitaet "
                      f"sind damit belegt."}

    # ── Current form: is the player currently tilted? ──
    last_5 = matches[-5:] if len(matches) >= 5 else matches
    recent_losses = sum(1 for m in last_5 if not m["won"])
    recent_rating = _avg([m["rating"] for m in last_5])
    currently_tilted = recent_losses >= 3 and recent_rating < overall_rating - 0.05

    # ── Coaching tips ──
    # Ein Ratschlag steht nur, wenn der Vergleich ihn traegt. Ist er
    # unentschieden, wird der Messwert genannt, aber nichts daraus
    # abgeleitet.
    tips = []
    tips.append({
        "type": {"tilt": "warning", "strong": "positive", "stable": "positive"}.get(
            resilience["state"], "info"),
        "icon": "brain",
        "text": resilience["text"] + (
            " Mach nach einer Niederlage eine kurze Pause." if resilience["state"] == "tilt" else ""),
    })

    if tilt_episodes:
        tips.append({"type": "info", "icon": "alert-triangle",
                     "text": f"{len(tilt_episodes)} Serie(n) mit 3+ Niederlagen in Folge, "
                             f"Rating darin im Schnitt {_avg([e['avg_rating'] for e in tilt_episodes])}. "
                             f"Wie oft solche Serien vorkommen, haengt vor allem an deiner Siegquote "
                             f"und der Zahl der Matches."})

    if adr_cmp and adr_cmp.b_better:
        tips.append({"type": "warning", "icon": "target",
                     "text": f"ADR nach Niederlagen belastbar niedriger: {adr_cmp.mean_a} statt "
                             f"{adr_cmp.mean_b} ({adr_cmp.note()}). Du wirst passiver, wenn es schlecht laeuft."})

    if util_cmp and util_cmp.b_better:
        tips.append({"type": "warning", "icon": "flame",
                     "text": f"Utility nach Niederlagen belastbar seltener: {util_cmp.mean_a}/R statt "
                             f"{util_cmp.mean_b}/R ({util_cmp.note()}). Utility auch dann werfen, "
                             f"wenn es schlecht laeuft."})

    if currently_tilted:
        tips.append({"type": "info", "icon": "pause-circle",
                     "text": f"Letzte {len(last_5)} Matches: {recent_losses} Niederlagen, Rating "
                             f"{recent_rating} gegen deinen Schnitt {overall_rating}. Aus {len(last_5)} "
                             f"Matches laesst sich nicht sagen, ob das Tilt oder normale Schwankung ist. "
                             f"Wenn du dich frustriert fuehlst, hilft eine Pause trotzdem."})

    if longest_win:
        tips.append({"type": "positive", "icon": "trending-up",
                     "text": f"Laengste Siegesserie: {longest_win['length']} Siege in Folge."})

    if comeback_ratings:
        if comeback_cmp is None:
            tips.append({"type": "info", "icon": "rotate-ccw",
                         "text": f"Nach Niederlagenserien: Rating {comeback_avg} (Schnitt {overall_rating}). "
                                 f"Bei {len(comeback_ratings)} Matches zu wenig fuer eine Aussage."})
        elif comeback_cmp.undecided:
            tips.append({"type": "info", "icon": "rotate-ccw",
                         "text": f"Nach Niederlagenserien: Rating {comeback_avg} (sonst "
                                 f"{comeback_cmp.mean_b}), {comeback_cmp.note()}."})
        elif comeback_cmp.a_better:
            tips.append({"type": "positive", "icon": "rotate-ccw",
                         "text": f"Nach Niederlagenserien spielst du belastbar besser: {comeback_avg} "
                                 f"statt {comeback_cmp.mean_b} ({comeback_cmp.note()})."})
        elif comeback_cmp.b_better:
            tips.append({"type": "warning", "icon": "rotate-ccw",
                         "text": f"Nach Niederlagenserien spielst du belastbar schlechter: {comeback_avg} "
                                 f"statt {comeback_cmp.mean_b} ({comeback_cmp.note()}). "
                                 f"Nach einer Serie laenger pausieren."})

    # Mental reset tips
    mental_tips = [
        "5 Minuten Pause zwischen Matches — aufstehen, Wasser trinken, durchatmen.",
        "Nach 2 Niederlagen in Folge: Wechsle zu Deathmatch oder Aim-Training.",
        "Fokus auf Prozess statt Ergebnis — kontrolliere was du kontrollieren kannst.",
        "Setze dir ein Match-Limit pro Session (z.B. max. 4 Matches).",
        "Wenn du merkst dass du frustriert bist: Session beenden. Morgen wieder.",
    ]

    return {
        "has_data": True,
        "match_count": len(matches),
        "overall_rating": overall_rating,
        "overall_adr": overall_adr,
        "resilience": resilience,
        "currently_tilted": currently_tilted,
        "post_win": {"rating": avg_rating_post_win, "adr": avg_adr_post_win, "utility": avg_util_post_win},
        "post_loss": {"rating": avg_rating_post_loss, "adr": avg_adr_post_loss, "utility": avg_util_post_loss},
        "rating_tilt_delta": rating_tilt_delta,
        "adr_tilt_delta": adr_tilt_delta,
        # Urteil des Vergleichs nach Niederlage gegen nach Sieg. Die Farben
        # im Template haengen daran, nicht an festen Schwellen auf dem Delta.
        "rating_verdict": rating_cmp.verdict if rating_cmp else None,
        "adr_verdict": adr_cmp.verdict if adr_cmp else None,
        "pairs": {"post_win": len(post_win_ratings), "post_loss": len(post_loss_ratings)},
        "longest_win": {"length": longest_win["length"],
                        "start": matches[longest_win["start"]]["date"],
                        "end": matches[longest_win["end"]]["date"]} if longest_win else None,
        "longest_loss": {"length": longest_loss["length"],
                         "start": matches[longest_loss["start"]]["date"],
                         "end": matches[longest_loss["end"]]["date"]} if longest_loss else None,
        "tilt_episodes": tilt_episodes,
        "comeback_avg": comeback_avg,
        "match_tilt": match_tilt[-30:],
        "tips": tips,
        "mental_tips": mental_tips,
    }


# ── Rollen-Erkennung ────────────────────────────────────────
def _build_role_detection(cfg: dict) -> dict:
    """Automatically detect the player's CS2 role from aggregated stats."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    # Accumulators across all matches
    totals = {
        "matches": 0, "kills": 0, "deaths": 0, "assists": 0,
        "opening_kills": 0, "opening_deaths": 0, "trade_kills": 0,
        "awp_kills": 0, "rifle_kills": 0, "total_kills_weapon": 0,
        "utility_total": 0, "flashes": 0, "smokes": 0, "he": 0, "molotovs": 0,
        "util_per_round_sum": 0,
        "flash_enemies_blinded": 0,
        "survival_rate_sum": 0, "adr_sum": 0,
        "hs_pct_sum": 0, "kast_sum": 0,
        "dist_close": 0, "dist_mid": 0, "dist_long": 0,
        "death_early": 0, "death_mid": 0, "death_late": 0,
        "ct_kills": 0, "ct_deaths": 0, "t_kills": 0, "t_deaths": 0,
        "multikill_3k": 0, "multikill_4k": 0, "multikill_5k": 0,
        "clutch_wins": 0, "clutch_attempts": 0,
    }

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        pl = data.get("player", {})
        mi = data.get("match", {})
        if not pl or not mi:
            continue

        totals["matches"] += 1
        totals["kills"] += pl.get("kills", 0)
        totals["deaths"] += pl.get("deaths", 0)
        totals["assists"] += pl.get("assists", 0)
        totals["opening_kills"] += pl.get("opening_kills", 0)
        totals["opening_deaths"] += pl.get("opening_deaths", 0)
        totals["trade_kills"] += pl.get("trade_kills", 0)
        totals["survival_rate_sum"] += pl.get("survival_rate", 0)
        totals["adr_sum"] += pl.get("adr", 0)
        totals["hs_pct_sum"] += pl.get("hs_pct", 0)
        totals["kast_sum"] += pl.get("kast_pct", 0)
        totals["util_per_round_sum"] += pl.get("utility_per_round", 0)

        # Weapons
        wpn = pl.get("weapons", {})
        totals["awp_kills"] += wpn.get("awp_kills", 0)
        totals["rifle_kills"] += wpn.get("rifle_kills", 0)
        totals["total_kills_weapon"] += wpn.get("awp_kills", 0) + wpn.get("rifle_kills", 0) + wpn.get("pistol_kills", 0)

        # Utility detail
        util = pl.get("utility", {})
        totals["utility_total"] += util.get("total", 0)
        totals["flashes"] += util.get("flashes", 0)
        totals["smokes"] += util.get("smokes", 0)
        totals["he"] += util.get("he", 0)
        totals["molotovs"] += util.get("molotovs", 0)

        # Flash effectiveness
        fe = pl.get("flash_effectiveness", {})
        totals["flash_enemies_blinded"] += fe.get("enemies_blinded", 0)

        # Engagement distance
        eng = pl.get("engagement_distance", {})
        totals["dist_close"] += eng.get("close", 0)
        totals["dist_mid"] += eng.get("mid", 0)
        totals["dist_long"] += eng.get("long", 0)

        # Death timing
        dt = pl.get("death_timing", {})
        totals["death_early"] += dt.get("early", 0)
        totals["death_mid"] += dt.get("mid", 0)
        totals["death_late"] += dt.get("late", 0)

        # Side split
        ss = pl.get("side_split", {})
        totals["ct_kills"] += ss.get("ct_kills", 0)
        totals["ct_deaths"] += ss.get("ct_deaths", 0)
        totals["t_kills"] += ss.get("t_kills", 0)
        totals["t_deaths"] += ss.get("t_deaths", 0)

        # Multikills
        mk = pl.get("multikills", {})
        totals["multikill_3k"] += mk.get("3k", 0)
        totals["multikill_4k"] += mk.get("4k", 0)
        totals["multikill_5k"] += mk.get("5k", 0)

        # Clutches
        cl = pl.get("clutches", {})
        totals["clutch_wins"] += cl.get("wins", 0)
        totals["clutch_attempts"] += cl.get("attempts", 0)

    n = totals["matches"]
    if n < 3:
        return {"has_data": False}

    # ── Compute normalized role indicators (0-100 each) ──
    avg_opening_kills = totals["opening_kills"] / n
    opening_rate = (totals["opening_kills"] + totals["opening_deaths"]) / max(totals["kills"] + totals["deaths"], 1)
    opening_wr = totals["opening_kills"] / max(totals["opening_kills"] + totals["opening_deaths"], 1)
    avg_survival = totals["survival_rate_sum"] / n
    avg_util = totals["util_per_round_sum"] / n
    avg_adr = totals["adr_sum"] / n
    avg_hs = totals["hs_pct_sum"] / n
    avg_kast = totals["kast_sum"] / n
    trade_rate = totals["trade_kills"] / max(totals["kills"], 1)
    awp_ratio = totals["awp_kills"] / max(totals["total_kills_weapon"], 1)
    total_deaths_timed = totals["death_early"] + totals["death_mid"] + totals["death_late"]
    early_death_pct = totals["death_early"] / max(total_deaths_timed, 1)
    late_death_pct = totals["death_late"] / max(total_deaths_timed, 1)
    dist_total = totals["dist_close"] + totals["dist_mid"] + totals["dist_long"]
    long_pct = totals["dist_long"] / max(dist_total, 1)
    close_pct = totals["dist_close"] / max(dist_total, 1)
    clutch_rate = totals["clutch_wins"] / max(totals["clutch_attempts"], 1)
    ct_kd = totals["ct_kills"] / max(totals["ct_deaths"], 1)
    assist_rate = totals["assists"] / max(totals["kills"], 1)

    # ── Role scoring (each 0-100) ──
    def _clamp(v, lo=0, hi=100):
        return max(lo, min(hi, round(v)))

    # Entry Fragger: high opening kills, early deaths, aggressive, close distance, low survival
    entry_score = _clamp(
        avg_opening_kills * 25 +          # ~0.8-1.5 OK kills → 20-37
        opening_rate * 80 +                # high duel involvement
        (1 - avg_survival / 100) * 30 +    # low survival = aggressive
        close_pct * 25 +                   # close engagements
        early_death_pct * 20 -             # dies early (aggressive)
        avg_util * 5                       # less utility usage
    )

    # Support: high utility, flashes, trades, assists, late deaths
    support_score = _clamp(
        avg_util * 18 +                    # ~1.5-2.5 util/r → 27-45
        trade_rate * 60 +                  # trade kills
        assist_rate * 40 +                 # assists relative to kills
        totals["flash_enemies_blinded"] / max(n, 1) * 8 +  # flash impact
        late_death_pct * 20 -              # dies late = support role
        avg_opening_kills * 10             # fewer opening kills
    )

    # AWPer: high AWP ratio, long distance, high impact per kill
    awper_score = _clamp(
        awp_ratio * 120 +                  # AWP kill share (>40% = strong signal)
        long_pct * 40 +                    # long distance engagements
        avg_adr / 100 * 15 -              # good damage output
        close_pct * 20 -                   # NOT close range
        avg_util * 5                       # less utility typically
    )

    # Lurker: late kills, high survival, low opening involvement, solo plays
    lurker_score = _clamp(
        late_death_pct * 35 +              # dies late
        avg_survival / 100 * 30 +          # survives often
        clutch_rate * 30 +                 # clutch situations
        (1 - opening_rate) * 25 -          # avoids opening duels
        avg_util * 5 -                     # less utility
        trade_rate * 30                    # not trading (solo player)
    )

    # Anchor: CT-focused, high survival, holds site, trades, mid-late deaths
    anchor_score = _clamp(
        ct_kd * 15 +                       # strong CT performance
        avg_survival / 100 * 25 +          # holds position, survives
        (1 - early_death_pct) * 25 +       # doesn't die early
        avg_kast / 100 * 20 +              # consistent contribution
        avg_util * 8 -                     # uses utility to hold
        avg_opening_kills * 15             # not aggressive opener
    )

    roles = {
        "Entry Fragger": entry_score,
        "Support": support_score,
        "AWPer": awper_score,
        "Lurker": lurker_score,
        "Anchor": anchor_score,
    }

    # Primary + secondary role
    sorted_roles = sorted(roles.items(), key=lambda x: -x[1])
    primary_role = sorted_roles[0][0]
    primary_score = sorted_roles[0][1]
    secondary_role = sorted_roles[1][0]
    secondary_score = sorted_roles[1][1]

    # Role descriptions & icons
    role_meta = {
        "Entry Fragger": {
            "icon": "swords", "color": "#f87171",
            "desc": "Du gehst als Erster rein und suchst den Erstkontakt. Aggressiv, risikoreich, matchentscheidend.",
            "strengths": "Opening Duels, Aggression, Space Creation",
            "train": "Crosshair Placement, Prefire-Angles, Counter-Strafe",
        },
        "Support": {
            "icon": "shield", "color": "#60a5fa",
            "desc": "Du unterstuetzt dein Team mit Utility, Trades und guter Positionierung. Das Rueckgrat des Teams.",
            "strengths": "Utility-Einsatz, Trade Kills, Team-Support",
            "train": "Smoke/Flash Lineups, Flash Timing, Positioning",
        },
        "AWPer": {
            "icon": "crosshair", "color": "#a78bfa",
            "desc": "Du kontrollierst lange Sightlines mit der AWP. Hoher Impact pro Kill, teuer aber effektiv.",
            "strengths": "AWP-Aim, Angle Holding, Map Control",
            "train": "Flick-Aim, Quick-Scope, Repositioning nach Schuss",
        },
        "Lurker": {
            "icon": "eye", "color": "#fbbf24",
            "desc": "Du spielst abseits des Teams, sammelst Info und schlaegst spaet zu. Der stille Killer.",
            "strengths": "Game Sense, Timing, Clutch-Faehigkeit",
            "train": "Rotation Timing, Sound Cues, 1vX Situationen",
        },
        "Anchor": {
            "icon": "home", "color": "#4ade80",
            "desc": "Du haeltst die Site auf CT-Seite. Solide, zuverlaessig, der letzte Mann der faellt.",
            "strengths": "Site Holding, Utility-Defense, Konsistenz",
            "train": "Retake Setups, Molotov/HE Lineups, Off-Angles",
        },
    }

    # ── Radar chart data: 6 dimensions ──
    radar_labels = ["Aggression", "Utility", "Survival", "Aim", "Impact", "Clutch"]
    aggression = _clamp(opening_rate * 120 + close_pct * 40 + early_death_pct * 40)
    utility_dim = _clamp(avg_util * 25 + totals["flash_enemies_blinded"] / max(n, 1) * 10)
    survival_dim = _clamp(avg_survival)
    aim_dim = _clamp(avg_hs * 1.2 + (avg_adr - 50) * 0.6)
    impact_dim = _clamp(avg_adr / 100 * 40 + (totals["multikill_3k"] + totals["multikill_4k"] * 2 + totals["multikill_5k"] * 3) / n * 15 + avg_opening_kills * 20)
    clutch_dim = _clamp(clutch_rate * 80 + totals["clutch_wins"] / max(n, 1) * 20)

    radar_scores = [aggression, utility_dim, survival_dim, aim_dim, impact_dim, clutch_dim]

    # ── Role fit ──
    # Tipps mit festen Schwellen entfernt (2026-11-21): Rat nur mit evidence.py
    fit_issues = []

    # General fit insight
    if abs(primary_score - secondary_score) < 8:
        fit_issues.append({"type": "info", "text": f"Dein Profil liegt zwischen {primary_role} und {secondary_role} — du bist ein vielseitiger Spieler (Hybrid)."})

    # ── Key stats summary ──
    key_stats = {
        "kd": round(totals["kills"] / max(totals["deaths"], 1), 2),
        "adr": round(avg_adr, 1),
        "hs_pct": round(avg_hs, 1),
        "opening_kills_per_match": round(avg_opening_kills, 1),
        "opening_wr": round(opening_wr * 100, 1),
        "utility_per_round": round(avg_util, 2),
        "survival_rate": round(avg_survival, 1),
        "awp_ratio": round(awp_ratio * 100, 1),
        "trade_rate": round(trade_rate * 100, 1),
        "clutch_rate": round(clutch_rate * 100, 1),
        "kast": round(avg_kast, 1),
    }

    return {
        "has_data": True,
        "match_count": n,
        "primary_role": primary_role,
        "primary_score": primary_score,
        "secondary_role": secondary_role,
        "secondary_score": secondary_score,
        "roles": {name: {"score": score, **role_meta.get(name, {})} for name, score in sorted_roles},
        "radar_labels": radar_labels,
        "radar_scores": radar_scores,
        "fit_issues": fit_issues,
        "key_stats": key_stats,
    }


# ── Gegner-Vorhersage (Opponent Prediction) ─────────────────
def _build_opponent_prediction(cfg: dict) -> dict:
    """Build behavioral predictions for recurring opponents."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    opp_agg: dict[str, dict] = {}
    my_match_count = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        mi = data.get("match", {})
        pl = data.get("player", {})
        duels = data.get("duel_matrix", [])
        kp = data.get("kill_positions", [])
        timeline = data.get("round_timeline", [])
        sb = data.get("scoreboard", [])
        if not duels:
            continue
        my_match_count += 1

        map_name = mi.get("map", "?")
        result = mi.get("result", "?")
        match_date = mi.get("date", "?")

        # Build teammate set
        target_sid = pl.get("steam_id", "")
        teammate_sids = {target_sid} if target_sid else set()
        target_idx = next((i for i, s in enumerate(sb) if s.get("is_target")), None)
        if target_idx is not None:
            team_start = 0 if target_idx < 5 else 5
            for i in range(team_start, team_start + 5):
                if i < len(sb):
                    sid = sb[i].get("steam_id", "")
                    if sid:
                        teammate_sids.add(sid)

        # Opponent scoreboard stats (from enemy half)
        enemy_start = 5 if (target_idx is not None and target_idx < 5) else 0
        enemy_sb = {}
        for i in range(enemy_start, enemy_start + 5):
            if i < len(sb):
                s = sb[i]
                sid = s.get("steam_id", "")
                if sid and sid not in teammate_sids:
                    enemy_sb[s.get("name", "")] = {
                        "kills": s.get("kills", 0), "deaths": s.get("deaths", 0),
                        "adr": s.get("adr", 0), "rating": s.get("rating", 0),
                    }

        # Round timeline: detect early kills/deaths per opponent for aggression
        round_first_events: dict[str, dict] = {}  # opp_name -> {first_kills, first_deaths}
        for rd in timeline:
            events = rd.get("events", [])
            if events:
                first = events[0]
                name = first.get("target", first.get("killer", ""))
                if name and name not in teammate_sids:
                    if name not in round_first_events:
                        round_first_events[name] = {"first_kills": 0, "first_deaths": 0, "rounds": 0}
                    round_first_events[name]["rounds"] += 1
                    if first.get("type") == "kill":
                        round_first_events[name]["first_deaths"] += 1  # they died first to you
                    elif first.get("type") == "death":
                        round_first_events[name]["first_kills"] += 1  # they got opening on you

        for d in duels:
            sid = d.get("steam_id", d.get("name", ""))
            name = d.get("name", "?")
            if not sid or sid in teammate_sids:
                continue

            if sid not in opp_agg:
                opp_agg[sid] = {
                    "name": name, "steam_id": sid,
                    "kills_on_you": 0, "deaths_to_you": 0,
                    "hs_on_you": 0, "hs_by_you": 0,
                    "matches": 0, "weapons": {},
                    "maps": {}, "results": [],
                    "dates": [], "ratings": [], "adrs": [],
                    "opening_kills_on_you": 0, "opening_deaths_to_you": 0,
                    "positions_kill": [], "positions_death": [],
                }
            e = opp_agg[sid]
            e["name"] = name
            e["matches"] += 1
            e["kills_on_you"] += d.get("kills", 0)
            e["deaths_to_you"] += d.get("deaths", 0)
            e["hs_on_you"] += d.get("hs_kills", 0)
            e["hs_by_you"] += d.get("hs_deaths", 0)
            e["dates"].append(match_date)
            e["results"].append(result)

            # Weapons they use
            for w in d.get("top_weapons", []):
                e["weapons"][w] = e["weapons"].get(w, 0) + 1

            # Map tracking
            if map_name not in e["maps"]:
                e["maps"][map_name] = {"played": 0, "wins": 0, "losses": 0}
            e["maps"][map_name]["played"] += 1
            if result == "Sieg":
                e["maps"][map_name]["wins"] += 1
            elif result == "Niederlage":
                e["maps"][map_name]["losses"] += 1

            # Scoreboard stats for this opponent
            opp_sb = enemy_sb.get(name, {})
            if opp_sb.get("rating"):
                e["ratings"].append(opp_sb["rating"])
            if opp_sb.get("adr"):
                e["adrs"].append(opp_sb["adr"])

            # Opening events
            rfe = round_first_events.get(name, {})
            e["opening_kills_on_you"] += rfe.get("first_kills", 0)
            e["opening_deaths_to_you"] += rfe.get("first_deaths", 0)

        # Kill positions per opponent
        for pos in kp:
            enemy_name = pos.get("e", "")
            for sid, e in opp_agg.items():
                if e["name"] == enemy_name:
                    entry = {"x": pos.get("x", 0), "y": pos.get("y", 0),
                             "ex": pos.get("ex", 0), "ey": pos.get("ey", 0),
                             "map": map_name, "w": pos.get("w", ""), "hs": pos.get("hs", False)}
                    if pos.get("t") == "k":
                        e["positions_kill"].append(entry)
                    elif pos.get("t") == "d":
                        e["positions_death"].append(entry)
                    break

    if not opp_agg:
        return {"has_data": False}

    # ── Build prediction cards for recurring opponents (2+ matches) ──
    predictions = []
    for sid, e in opp_agg.items():
        if e["matches"] < 2:
            continue

        total_duels = e["kills_on_you"] + e["deaths_to_you"]
        if total_duels < 3:
            continue

        kd_vs = round(e["deaths_to_you"] / max(e["kills_on_you"], 1), 2)
        their_hs_pct = round(e["hs_on_you"] / max(e["kills_on_you"], 1) * 100, 1)
        wr = round(sum(1 for r in e["results"] if r == "Sieg") / len(e["results"]) * 100, 1)
        avg_rating = round(sum(e["ratings"]) / len(e["ratings"]), 2) if e["ratings"] else 0
        avg_adr = round(sum(e["adrs"]) / len(e["adrs"]), 1) if e["adrs"] else 0

        # Weapon prediction: most likely weapon
        total_weapon = sum(e["weapons"].values()) if e["weapons"] else 0
        weapon_probs = []
        for w, c in sorted(e["weapons"].items(), key=lambda x: -x[1])[:4]:
            weapon_probs.append({"weapon": w, "count": c,
                                 "pct": round(c / max(total_weapon, 1) * 100, 1)})
        primary_weapon = weapon_probs[0]["weapon"] if weapon_probs else "?"

        # Playstyle classification
        opening_total = e["opening_kills_on_you"] + e["opening_deaths_to_you"]
        aggression = e["opening_kills_on_you"] / max(opening_total, 1) if opening_total >= 2 else 0.5
        if aggression > 0.6:
            playstyle = "Aggressiv"
            playstyle_color = "#f87171"
            playstyle_icon = "swords"
        elif aggression < 0.35:
            playstyle = "Passiv"
            playstyle_color = "#60a5fa"
            playstyle_icon = "shield"
        else:
            playstyle = "Ausgewogen"
            playstyle_color = "#fbbf24"
            playstyle_icon = "scale"

        # AWP detection
        awp_pct = e["weapons"].get("awp", 0) / max(total_weapon, 1)
        if awp_pct > 0.35:
            playstyle = "AWPer"
            playstyle_color = "#a78bfa"
            playstyle_icon = "crosshair"

        # Map preference
        map_stats = []
        for m, ms in sorted(e["maps"].items(), key=lambda x: -x[1]["played"]):
            m_wr = round(ms["wins"] / max(ms["played"], 1) * 100, 1)
            map_stats.append({"map": m, "played": ms["played"],
                              "wins": ms["wins"], "losses": ms["losses"], "wr": m_wr})

        # Threat level
        if kd_vs >= 1.5 and total_duels >= 8:
            threat = "low"
            threat_label = "Leichte Beute"
        elif kd_vs <= 0.7 and total_duels >= 8:
            threat = "high"
            threat_label = "Gefaehrlich"
        elif kd_vs <= 0.9:
            threat = "medium"
            threat_label = "Herausforderung"
        else:
            threat = "low"
            threat_label = "Kontrollierbar"

        # Confidence: more data = more confident
        confidence = min(100, e["matches"] * 15 + total_duels * 3)

        # Tactical predictions
        tactics = []
        if awp_pct > 0.3:
            tactics.append(f"Spielt {round(awp_pct*100)}% AWP — Smokes werfen, nicht wide peeken.")
        if their_hs_pct >= 50:
            tactics.append(f"Hohe HS-Rate ({their_hs_pct}%) — Jiggle-Peeks und Off-Angles nutzen.")
        elif their_hs_pct < 25 and e["kills_on_you"] >= 5:
            tactics.append(f"Spray-Spieler ({their_hs_pct}% HS) — Aim-Duelle suchen.")
        if aggression > 0.6 and opening_total >= 4:
            tactics.append("Aggressiver Spieler — Angles vorhalten, nicht reinrennen.")
        elif aggression < 0.35 and opening_total >= 4:
            tactics.append("Passiver Spieler — Push-Setups mit Utility vorbereiten.")
        if wr < 40 and len(e["results"]) >= 3:
            tactics.append(f"Du verlierst oft gegen ihn ({wr}% WR) — anders spielen als bisher.")
        elif wr > 65 and len(e["results"]) >= 3:
            tactics.append(f"Gute Bilanz ({wr}% WR) — weiter so spielen.")

        # Best/worst map vs this opponent
        if len(map_stats) >= 2:
            best_map = max(map_stats, key=lambda m: m["wr"])
            worst_map = min(map_stats, key=lambda m: m["wr"])
            if best_map["wr"] != worst_map["wr"]:
                tactics.append(f"Beste Map: {best_map['map']} ({best_map['wr']}%) — Schlechteste: {worst_map['map']} ({worst_map['wr']}%)")

        last_seen = sorted([d for d in e["dates"] if d != "?"], reverse=True)
        predictions.append({
            "name": e["name"],
            "matches": e["matches"],
            "kills_on_you": e["kills_on_you"],
            "deaths_to_you": e["deaths_to_you"],
            "kd_vs": kd_vs,
            "wr": wr,
            "their_hs_pct": their_hs_pct,
            "avg_rating": avg_rating,
            "avg_adr": avg_adr,
            "primary_weapon": primary_weapon,
            "weapon_probs": weapon_probs,
            "playstyle": playstyle,
            "playstyle_color": playstyle_color,
            "playstyle_icon": playstyle_icon,
            "threat": threat,
            "threat_label": threat_label,
            "confidence": confidence,
            "map_stats": map_stats,
            "tactics": tactics,
            "last_seen": last_seen[0] if last_seen else "?",
        })

    # Sort by most encountered
    predictions.sort(key=lambda x: -x["matches"])

    # Stats summary
    nemeses = [p for p in predictions if p["threat"] == "high"]
    victims = [p for p in predictions if p["kd_vs"] >= 1.5 and p["matches"] >= 2]

    return {
        "has_data": bool(predictions),
        "predictions": predictions[:20],
        "total_recurring": len(predictions),
        "match_count": my_match_count,
        "nemesis_count": len(nemeses),
        "victim_count": len(victims),
    }
