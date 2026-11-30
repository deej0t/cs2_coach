"""Daten fuer Nemesis, Scout, Tode, Teammates, Team, Bestenliste, H2H und Clutches.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from pathlib import Path
from ..obsidian import export_sort_key


# ── Nemesis ────────────────────────────────────────────────
def _build_nemesis(cfg: dict) -> dict:
    """Aggregate duel data across all matches for cross-match enemy analysis."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    # Aggregate by steam_id
    agg: dict[str, dict] = {}
    match_count = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        duels = data.get("duel_matrix", [])
        match_info = data.get("match", {})
        if not duels:
            continue
        match_count += 1

        # Build teammate set to filter them out
        player = data.get("player", {})
        target_sid = player.get("steam_id", "")
        scoreboard = data.get("scoreboard", [])
        teammate_sids = {target_sid} if target_sid else set()
        target_idx = next((i for i, s in enumerate(scoreboard) if s.get("is_target")), None)
        if target_idx is not None:
            team_start = 0 if target_idx < 5 else 5
            for i in range(team_start, team_start + 5):
                if i < len(scoreboard):
                    sid_sb = scoreboard[i].get("steam_id", "")
                    if sid_sb:
                        teammate_sids.add(sid_sb)

        for d in duels:
            sid = d.get("steam_id", d.get("name", ""))
            if not sid or sid in teammate_sids:
                continue
            if sid not in agg:
                agg[sid] = {
                    "name": d["name"], "steam_id": sid,
                    "kills": 0, "deaths": 0, "hs_kills": 0, "hs_deaths": 0,
                    "matches": 0, "weapons": {}, "maps": {},
                    "results": [],  # track win/loss when facing this enemy
                }
            entry = agg[sid]
            entry["name"] = d["name"]  # update to latest name
            entry["kills"] += d.get("kills", 0)
            entry["deaths"] += d.get("deaths", 0)
            entry["hs_kills"] += d.get("hs_kills", 0)
            entry["hs_deaths"] += d.get("hs_deaths", 0)
            entry["matches"] += 1
            for w in d.get("top_weapons", []):
                entry["weapons"][w] = entry["weapons"].get(w, 0) + 1
            map_name = match_info.get("map", "?")
            entry["maps"][map_name] = entry["maps"].get(map_name, 0) + 1
            entry["results"].append(match_info.get("result", "?"))

    if not agg:
        return {"has_data": False}

    # Build ranked lists
    enemies = []
    for sid, e in agg.items():
        total = e["kills"] + e["deaths"]
        kd = round(e["kills"] / e["deaths"], 2) if e["deaths"] > 0 else float(e["kills"])
        # Threat score: weighted by encounters and how badly they beat you
        reverse_kd = e["deaths"] / max(e["kills"], 1)
        threat = round(reverse_kd * min(e["matches"], 5) * (e["deaths"] / max(total, 1)), 2)
        dominance = round((e["kills"] / max(total, 1)) * 100, 1)
        top_weapons = sorted(e["weapons"].items(), key=lambda x: -x[1])[:3]
        top_maps = sorted(e["maps"].items(), key=lambda x: -x[1])[:3]
        wins = sum(1 for r in e["results"] if r == "Sieg")
        losses = sum(1 for r in e["results"] if r == "Niederlage")

        enemies.append({
            "name": e["name"], "steam_id": sid,
            "kills": e["kills"], "deaths": e["deaths"],
            "kd": kd, "total_duels": total,
            "hs_kills": e["hs_kills"], "hs_deaths": e["hs_deaths"],
            "matches": e["matches"], "threat": threat, "dominance": dominance,
            "top_weapons": [w[0] for w in top_weapons],
            "top_maps": [m[0] for m in top_maps],
            "wins": wins, "losses": losses,
        })

    # Sort categories — use total_duels >= 4 to filter out trivial encounters
    min_duels = 4
    nemeses = sorted([e for e in enemies if e["kd"] < 1.0 and e["total_duels"] >= min_duels],
                     key=lambda x: x["threat"], reverse=True)[:10]
    victims = sorted([e for e in enemies if e["kd"] > 1.0 and e["total_duels"] >= min_duels],
                     key=lambda x: (x["kd"] * x["total_duels"]), reverse=True)[:10]
    frequent = sorted(enemies, key=lambda x: x["total_duels"], reverse=True)[:10]
    all_sorted = sorted(enemies, key=lambda x: x["total_duels"], reverse=True)

    # Stats summary
    total_kills = sum(e["kills"] for e in enemies)
    total_deaths = sum(e["deaths"] for e in enemies)
    avg_kd = round(total_kills / max(total_deaths, 1), 2)

    return {
        "has_data": True,
        "match_count": match_count,
        "total_enemies": len(enemies),
        "total_kills": total_kills,
        "total_deaths": total_deaths,
        "avg_kd": avg_kd,
        "nemeses": nemeses,
        "victims": victims,
        "frequent": frequent,
        "all": all_sorted,
    }


# ── Opponent Scouting (Gegner-Vorhersage) ─────────────────
def _build_scout_data(cfg: dict) -> dict:
    """Build deep per-opponent scouting intel for pre-match preparation."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    agg: dict[str, dict] = {}
    match_count = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        duels = data.get("duel_matrix", [])
        match_info = data.get("match", {})
        kill_positions = data.get("kill_positions", [])
        if not duels:
            continue
        match_count += 1

        # Build teammate set to filter them out
        player = data.get("player", {})
        target_sid = player.get("steam_id", "")
        scoreboard = data.get("scoreboard", [])
        teammate_sids = {target_sid} if target_sid else set()
        target_idx = next((i for i, s in enumerate(scoreboard) if s.get("is_target")), None)
        if target_idx is not None:
            team_start = 0 if target_idx < 5 else 5
            for i in range(team_start, team_start + 5):
                if i < len(scoreboard):
                    sid_sb = scoreboard[i].get("steam_id", "")
                    if sid_sb:
                        teammate_sids.add(sid_sb)

        map_name = match_info.get("map", "?")
        match_result = match_info.get("result", "?")
        match_date = match_info.get("date", "?")

        for d in duels:
            sid = d.get("steam_id", d.get("name", ""))
            if not sid or sid in teammate_sids:
                continue
            if sid not in agg:
                agg[sid] = {
                    "name": d["name"], "steam_id": sid,
                    "kills": 0, "deaths": 0, "hs_kills": 0, "hs_deaths": 0,
                    "matches": 0, "weapons_them": {}, "weapons_you": {},
                    "maps": {}, "results": [], "dates": [],
                    "positions": {},  # map_name -> {kills: [], deaths: []}
                }
            entry = agg[sid]
            entry["name"] = d["name"]
            entry["kills"] += d.get("kills", 0)
            entry["deaths"] += d.get("deaths", 0)
            entry["hs_kills"] += d.get("hs_kills", 0)
            entry["hs_deaths"] += d.get("hs_deaths", 0)
            entry["matches"] += 1
            entry["dates"].append(match_date)

            # Weapons they used to kill you (from top_weapons in duel_matrix)
            for w in d.get("top_weapons", []):
                entry["weapons_them"][w] = entry["weapons_them"].get(w, 0) + 1

            # Map tracking with win/loss
            if map_name not in entry["maps"]:
                entry["maps"][map_name] = {"played": 0, "wins": 0, "losses": 0}
            entry["maps"][map_name]["played"] += 1
            if match_result == "Sieg":
                entry["maps"][map_name]["wins"] += 1
            elif match_result == "Niederlage":
                entry["maps"][map_name]["losses"] += 1
            entry["results"].append(match_result)

        # Collect per-opponent kill positions
        for kp in kill_positions:
            enemy_name = kp.get("e", "")
            kp_type = kp.get("t", "")
            if not enemy_name:
                continue
            # Find matching opponent by name
            for sid, entry in agg.items():
                if entry["name"] == enemy_name:
                    if map_name not in entry["positions"]:
                        entry["positions"][map_name] = {"kills": [], "deaths": []}
                    pos = {
                        "x": kp.get("x", 0), "y": kp.get("y", 0),
                        "ex": kp.get("ex", 0), "ey": kp.get("ey", 0),
                        "w": kp.get("w", ""), "hs": kp.get("hs", False),
                    }
                    if kp_type == "k":
                        entry["positions"][map_name]["kills"].append(pos)
                    elif kp_type == "d":
                        entry["positions"][map_name]["deaths"].append(pos)
                    break

    if not agg:
        return {"has_data": False}

    # Build opponent profiles with tactical tips
    opponents = []
    for sid, e in agg.items():
        total = e["kills"] + e["deaths"]
        if total < 2:
            continue
        kd = round(e["kills"] / max(e["deaths"], 1), 2)
        hs_pct_you = round(e["hs_kills"] / max(e["kills"], 1) * 100, 1)
        hs_pct_them = round(e["hs_deaths"] / max(e["deaths"], 1) * 100, 1)
        win_rate = round(sum(1 for r in e["results"] if r == "Sieg") / max(len(e["results"]), 1) * 100, 1)

        # Threat classification
        if e["deaths"] > e["kills"] + 2 and total >= 6:
            threat = "nemesis"
        elif e["kills"] > e["deaths"] + 2 and total >= 6:
            threat = "victim"
        else:
            threat = "even"

        # Top weapons they use against you
        top_weapons_them = sorted(e["weapons_them"].items(), key=lambda x: -x[1])[:5]

        # Map stats
        map_stats = []
        for m, ms in sorted(e["maps"].items(), key=lambda x: -x[1]["played"]):
            map_stats.append({"name": m, "played": ms["played"], "wins": ms["wins"], "losses": ms["losses"]})

        # Last seen
        valid_dates = [d for d in e["dates"] if d != "?"]
        last_seen = sorted(valid_dates, reverse=True)[0] if valid_dates else "?"

        # Position counts per map (for visualization)
        pos_summary = {}
        for m, p in e["positions"].items():
            pos_summary[m] = {"kills": len(p["kills"]), "deaths": len(p["deaths"])}

        # Tipps mit festen Schwellen entfernt (2026-11-21): Rat nur mit evidence.py
        tips = []

        opponents.append({
            "name": e["name"], "steam_id": sid,
            "kills": e["kills"], "deaths": e["deaths"],
            "kd": kd, "total_duels": total,
            "hs_pct_you": hs_pct_you, "hs_pct_them": hs_pct_them,
            "matches": e["matches"], "threat": threat,
            "top_weapons_them": [{"name": w[0], "count": w[1]} for w in top_weapons_them],
            "maps": map_stats, "win_rate": win_rate,
            "last_seen": last_seen, "tips": tips,
            "positions": pos_summary,
        })

    opponents.sort(key=lambda x: x["total_duels"], reverse=True)

    return {
        "has_data": True,
        "opponents": opponents,
        "match_count": match_count,
        "total_opponents": len(opponents),
    }


# ── Death Analysis ────────────────────────────────────────
def _build_death_analysis(cfg: dict) -> dict:
    """Analyze death patterns across all matches — why and when do you die?"""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    matches = []
    # Aggregates
    total_deaths = 0
    total_kills = 0
    total_rounds = 0
    total_opening_deaths = 0
    total_opening_kills = 0
    total_trade_kills = 0
    agg_timing = {"early": 0, "mid": 0, "late": 0}
    agg_side = {"ct_deaths": 0, "t_deaths": 0, "ct_rounds": 0, "t_rounds": 0}
    agg_weapons: dict[str, int] = {}  # weapon -> times killed by
    agg_killers: dict[str, dict] = {}  # killer name -> {kills, hs, weapons}
    # Per-round death context from timeline
    deaths_with_kill = 0  # got a kill before dying
    deaths_no_impact = 0  # died without any kill/assist
    hs_deaths = 0
    total_death_events = 0
    # ── Death Categories ──
    cat_counts = {
        "timing": 0,      # died very early (<25% round), bad peek timing
        "aim": 0,          # lost a headshot duel (enemy HS, player didn't get a kill)
        "positioning": 0,  # died without impact, mid-round (bad angle/exposure)
        "utility": 0,      # died without any utility usage that round
        "eco": 0,          # died in eco/force round (acceptable death)
        "impact": 0,       # died but got kill(s) first (productive death)
        "traded": 0,       # died but was in trade position (won round despite death)
    }
    cat_examples: dict[str, list] = {k: [] for k in cat_counts}

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        match_info = data.get("match", {})
        player = data.get("player", {})
        timeline = data.get("round_timeline", [])

        if not player.get("deaths") and not timeline:
            continue

        m_deaths = player.get("deaths", 0)
        m_kills = player.get("kills", 0)
        m_rounds = match_info.get("total_rounds", 0)
        m_opening_d = player.get("opening_deaths", 0)
        m_opening_k = player.get("opening_kills", 0)
        m_trade_k = player.get("trade_kills", 0)

        total_deaths += m_deaths
        total_kills += m_kills
        total_rounds += m_rounds
        total_opening_deaths += m_opening_d
        total_opening_kills += m_opening_k
        total_trade_kills += m_trade_k


        # Death timing
        dt = player.get("death_timing", {})
        agg_timing["early"] += dt.get("early", 0)
        agg_timing["mid"] += dt.get("mid", 0)
        agg_timing["late"] += dt.get("late", 0)

        # Side split
        side = player.get("side_split", {})
        agg_side["ct_deaths"] += side.get("ct_deaths", player.get("ct_deaths", 0))
        agg_side["t_deaths"] += side.get("t_deaths", player.get("t_deaths", 0))

        # Per-round timeline analysis
        match_death_weapons: dict[str, int] = {}
        round_details = []
        for rd in timeline:
            rnum = rd.get("round", 0)
            rd_side = rd.get("side", "?")
            events = rd.get("events", [])
            died = rd.get("player_died", False)
            kills_in_round = rd.get("player_kills", 0)

            if rd_side == "CT":
                agg_side["ct_rounds"] += 1
            elif rd_side == "T":
                agg_side["t_rounds"] += 1

            death_events = [e for e in events if e.get("type") == "death"]

            if died and death_events:
                de = death_events[0]
                total_death_events += 1
                weapon = de.get("weapon", "unknown")
                killer = de.get("killer", "?")
                is_hs = de.get("headshot", False)
                death_pct = de.get("pct", 50)

                # Weapon that killed us
                w_clean = weapon.replace("weapon_", "")
                agg_weapons[w_clean] = agg_weapons.get(w_clean, 0) + 1
                match_death_weapons[w_clean] = match_death_weapons.get(w_clean, 0) + 1

                # Killer tracking
                if killer != "?" and killer:
                    if killer not in agg_killers:
                        agg_killers[killer] = {"kills": 0, "hs": 0, "weapons": {}}
                    agg_killers[killer]["kills"] += 1
                    if is_hs:
                        agg_killers[killer]["hs"] += 1
                    agg_killers[killer]["weapons"][w_clean] = agg_killers[killer]["weapons"].get(w_clean, 0) + 1

                if is_hs:
                    hs_deaths += 1

                # Did we get a kill before dying?
                if kills_in_round > 0:
                    deaths_with_kill += 1
                else:
                    deaths_no_impact += 1

                # ── Categorize this death ──
                has_utility = any(e.get("type") in ("flash", "smoke", "grenade", "molotov")
                                 for e in events)
                died_early = rd.get("died_early", False) or death_pct < 25
                won_round = rd.get("won", False)
                eco_weapons = {"glock", "usp_silencer", "hkp2000", "p250", "tec9",
                               "fiveseven", "cz75_auto", "deagle", "revolver",
                               "mac10", "mp9", "mp7", "mp5sd", "ump45", "p90",
                               "bizon", "nova", "sawedoff", "mag7"}
                # Determine economy from weapon used by player (if they had kills)
                player_weapons = [e.get("weapon", "").replace("weapon_", "")
                                  for e in events if e.get("type") == "kill"]
                is_eco_round = (not player_weapons or
                                all(pw in eco_weapons for pw in player_weapons))

                death_cat = "positioning"  # default
                example = {"round": rnum, "map": match_info.get("map", "?"),
                           "date": match_info.get("date", "?"), "side": rd_side,
                           "weapon": w_clean, "killer": killer}

                if kills_in_round > 0 and won_round:
                    death_cat = "traded"
                elif kills_in_round > 0:
                    death_cat = "impact"
                elif died_early and is_hs:
                    death_cat = "timing"
                elif died_early:
                    death_cat = "timing"
                elif is_eco_round and w_clean not in eco_weapons:
                    # Killed by rifle/awp while on eco — acceptable
                    death_cat = "eco"
                elif is_hs and kills_in_round == 0:
                    death_cat = "aim"
                elif not has_utility and kills_in_round == 0 and death_pct < 60:
                    death_cat = "utility"
                else:
                    death_cat = "positioning"

                cat_counts[death_cat] += 1
                if len(cat_examples[death_cat]) < 3:
                    example["cat"] = death_cat
                    cat_examples[death_cat].append(example)

                round_details.append({
                    "round": rnum,
                    "side": rd_side,
                    "weapon": w_clean,
                    "killer": killer,
                    "headshot": is_hs,
                    "pct": death_pct,
                    "had_kill": kills_in_round > 0,
                    "won": rd.get("won", False),
                    "category": death_cat,
                })

        # Top death weapons this match
        top_wpn = sorted(match_death_weapons.items(), key=lambda x: x[1], reverse=True)
        top_wpn_str = ", ".join(f"{w}" for w, _ in top_wpn[:3]) if top_wpn else "-"

        matches.append({
            "date": match_info.get("date", "?"),
            "map": match_info.get("map", "?"),
            "score": f"{match_info.get('score_own', '?')}:{match_info.get('score_enemy', '?')}",
            "result": match_info.get("result", "?"),
            "rating": player.get("rating", 0),
            "kills": m_kills,
            "deaths": m_deaths,
            "rounds": m_rounds,
            "opening_deaths": m_opening_d,
            "death_rate": round(m_deaths / m_rounds * 100, 1) if m_rounds else 0,
            "top_weapons": top_wpn_str,
            "round_deaths": round_details,
        })

    if not matches:
        return {"has_data": False}

    match_count = len(matches)
    avg_deaths = round(total_deaths / match_count, 1) if match_count else 0
    death_rate = round(total_deaths / total_rounds * 100, 1) if total_rounds else 0
    survival_rate = round((1 - total_deaths / total_rounds) * 100, 1) if total_rounds else 0
    opening_death_rate = round(total_opening_deaths / total_rounds * 100, 1) if total_rounds else 0
    opening_duel_wr = round(total_opening_kills / (total_opening_kills + total_opening_deaths) * 100, 1) if (total_opening_kills + total_opening_deaths) else 0

    # Top weapons that kill us
    top_weapons = sorted(agg_weapons.items(), key=lambda x: x[1], reverse=True)[:10]
    top_weapons_total = sum(v for _, v in top_weapons)

    # Top killers (nemeses by death count)
    top_killers = sorted(agg_killers.items(), key=lambda x: x[1]["kills"], reverse=True)[:8]
    top_killers_list = []
    for name, info in top_killers:
        top_wpn = max(info["weapons"], key=info["weapons"].get) if info["weapons"] else "?"
        top_killers_list.append({
            "name": name,
            "deaths": info["kills"],
            "hs": info["hs"],
            "hs_pct": round(info["hs"] / info["kills"] * 100) if info["kills"] else 0,
            "weapon": top_wpn,
        })

    # Timing percentages
    timing_total = agg_timing["early"] + agg_timing["mid"] + agg_timing["late"]
    timing_pcts = {
        k: round(v / timing_total * 100, 1) if timing_total else 0
        for k, v in agg_timing.items()
    }

    # Side percentages
    side_total = agg_side["ct_deaths"] + agg_side["t_deaths"]
    ct_death_pct = round(agg_side["ct_deaths"] / side_total * 100, 1) if side_total else 0
    t_death_pct = round(agg_side["t_deaths"] / side_total * 100, 1) if side_total else 0
    ct_death_rate = round(agg_side["ct_deaths"] / agg_side["ct_rounds"] * 100, 1) if agg_side["ct_rounds"] else 0
    t_death_rate = round(agg_side["t_deaths"] / agg_side["t_rounds"] * 100, 1) if agg_side["t_rounds"] else 0

    # Trade and impact stats
    trade_rate = round(total_trade_kills / total_rounds * 100, 1) if total_rounds else 0
    impact_pct = round(deaths_with_kill / total_death_events * 100, 1) if total_death_events else 0

    # Trend data (deaths per match, chronological)
    trend = [{"date": m["date"], "deaths": m["deaths"], "death_rate": m["death_rate"],
              "map": m["map"], "result": m["result"]} for m in reversed(matches)]

    # Actionable tips
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    tips = []

    return {
        "has_data": True,
        "match_count": match_count,
        "total_deaths": total_deaths,
        "total_rounds": total_rounds,
        "avg_deaths": avg_deaths,
        "death_rate": death_rate,
        "survival_rate": survival_rate,
        "opening_deaths": total_opening_deaths,
        "opening_death_rate": opening_death_rate,
        "opening_duel_wr": opening_duel_wr,
        "timing": agg_timing,
        "timing_pcts": timing_pcts,
        "side": {
            "ct_deaths": agg_side["ct_deaths"],
            "t_deaths": agg_side["t_deaths"],
            "ct_pct": ct_death_pct,
            "t_pct": t_death_pct,
            "ct_death_rate": ct_death_rate,
            "t_death_rate": t_death_rate,
        },
        "trade": {
            "trade_kills": total_trade_kills,
            "trade_rate": trade_rate,
        },
        "impact": {
            "with_kill": deaths_with_kill,
            "no_impact": deaths_no_impact,
            "impact_pct": impact_pct,
        },
        "hs_deaths": hs_deaths,
        "hs_death_pct": round(hs_deaths / total_death_events * 100, 1) if total_death_events else 0,
        "top_weapons": [{"weapon": w, "count": c, "pct": round(c / top_weapons_total * 100, 1) if top_weapons_total else 0} for w, c in top_weapons],
        "top_killers": top_killers_list,
        "trend": trend,
        "matches": matches[:20],
        "tips": tips,
        "categories": {
            k: {"count": v, "pct": round(v / total_death_events * 100, 1) if total_death_events else 0}
            for k, v in cat_counts.items()
        },
        "cat_examples": cat_examples,
        "cat_total": total_death_events,
    }


# ── Momentum ──────────────────────────────────────────────
def _build_teammates(cfg: dict) -> dict:
    """Analyze teammate performance and chemistry across all matches."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    agg: dict[str, dict] = {}
    my_stats: dict[str, list] = {}  # my rating when playing with this teammate
    match_count = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        sb = data.get("scoreboard", [])
        match = data.get("match", {})
        player = data.get("player", {})
        if not sb or not match:
            continue
        match_count += 1

        target_idx = next((i for i, s in enumerate(sb) if s.get("is_target")), None)
        if target_idx is None:
            continue

        target_sid = player.get("steam_id", "") or sb[target_idx].get("steam_id", "")
        my_rating = player.get("rating", 0)
        my_kd = player.get("kd", 0)
        result = match.get("result", "?")
        map_name = match.get("map", "?")
        team_start = 0 if target_idx < 5 else 5

        # Collect teammates from same team half
        match_teammates = []
        for i in range(team_start, team_start + 5):
            if i >= len(sb):
                continue
            s = sb[i]
            if s.get("is_target"):
                continue
            sid = s.get("steam_id", "")
            if not sid or sid == target_sid:
                continue
            match_teammates.append(sid)

            if sid not in agg:
                agg[sid] = {
                    "name": s["name"], "steam_id": sid,
                    "matches": 0, "wins": 0, "losses": 0,
                    "kills": 0, "deaths": 0, "assists": 0,
                    "adr_sum": 0, "rating_sum": 0,
                    "maps": {}, "dates": [],
                }
            t = agg[sid]
            t["name"] = s["name"]
            t["matches"] += 1
            t["kills"] += s.get("kills", 0)
            t["deaths"] += s.get("deaths", 0)
            t["assists"] += s.get("assists", 0)
            t["adr_sum"] += s.get("adr", 0)
            t["maps"][map_name] = t["maps"].get(map_name, 0) + 1
            t["dates"].append(match.get("date", ""))
            if result == "Sieg":
                t["wins"] += 1
            elif result == "Niederlage":
                t["losses"] += 1

            # Track my performance when playing with this teammate
            if sid not in my_stats:
                my_stats[sid] = []
            my_stats[sid].append({"rating": my_rating, "kd": my_kd, "won": result == "Sieg"})

    if not agg:
        return {"has_data": False}

    # Rebuild from first pass — need per-match unique data
    all_match_data: list[dict] = []  # one entry per match
    match_teammate_map: dict[int, set[str]] = {}  # match_idx -> set of teammate sids
    _seen_files: set[str] = set()
    _midx = 0
    for f in sorted((Path(vault_path) / sub / "exports").glob("*_coach.json"), key=export_sort_key):
        if f.name in _seen_files:
            continue
        _seen_files.add(f.name)
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        pl = data.get("player", {})
        mi = data.get("match", {})
        sb = data.get("scoreboard", [])
        if not sb or not mi:
            continue
        r = pl.get("rating", 0)
        k = pl.get("kd", 0)
        w = mi.get("result", "") == "Sieg"
        all_match_data.append({"rating": r, "kd": k, "won": w})
        target_idx = next((i for i, s in enumerate(sb) if s.get("is_target")), None)
        if target_idx is not None:
            team_start = 0 if target_idx < 5 else 5
            tmates = set()
            for i in range(team_start, team_start + 5):
                if i < len(sb) and not sb[i].get("is_target"):
                    sid = sb[i].get("steam_id", "")
                    if sid:
                        tmates.add(sid)
            match_teammate_map[_midx] = tmates
        _midx += 1

    total_matches = len(all_match_data)
    overall_rating = round(sum(m["rating"] for m in all_match_data) / total_matches, 2) if total_matches else 0
    overall_wr = round(sum(1 for m in all_match_data if m["won"]) / total_matches * 100, 1) if total_matches else 0

    # Build teammate list
    teammates = []
    for sid, t in agg.items():
        kd = round(t["kills"] / max(t["deaths"], 1), 2)
        avg_adr = round(t["adr_sum"] / t["matches"], 1)
        win_rate = round(t["wins"] / t["matches"] * 100, 1)
        top_maps = sorted(t["maps"].items(), key=lambda x: -x[1])[:3]

        # My stats when playing WITH this teammate
        ms = my_stats.get(sid, [])
        my_avg_rating = round(sum(m["rating"] for m in ms) / len(ms), 2) if ms else 0
        my_avg_kd = round(sum(m["kd"] for m in ms) / len(ms), 2) if ms else 0
        my_wr = round(sum(1 for m in ms if m["won"]) / len(ms) * 100, 1) if ms else 0

        # My stats WITHOUT this teammate
        without_ratings = [all_match_data[i]["rating"]
                          for i in range(total_matches)
                          if sid not in match_teammate_map.get(i, set())]
        without_wins = [all_match_data[i]["won"]
                       for i in range(total_matches)
                       if sid not in match_teammate_map.get(i, set())]
        my_rating_without = round(sum(without_ratings) / len(without_ratings), 2) if without_ratings else 0
        my_wr_without = round(sum(without_wins) / len(without_wins) * 100, 1) if without_wins else 0

        # Delta: with minus without
        rating_delta = round(my_avg_rating - my_rating_without, 2) if without_ratings else 0
        wr_delta = round(my_wr - my_wr_without, 1) if without_wins else 0

        # Chemistry score: combination of win rate and my performance with them
        chemistry = round((win_rate * 0.4 + my_avg_rating * 30 + min(kd, 2.0) * 15) / 1, 1)

        teammates.append({
            "name": t["name"], "steam_id": sid,
            "matches": t["matches"], "wins": t["wins"], "losses": t["losses"],
            "kills": t["kills"], "deaths": t["deaths"],
            "kd": kd, "avg_adr": avg_adr, "win_rate": win_rate,
            "top_maps": [m[0] for m in top_maps],
            "last_played": t["dates"][-1] if t["dates"] else "",
            "my_rating_with": my_avg_rating, "my_kd_with": my_avg_kd,
            "my_wr_with": my_wr, "chemistry": chemistry,
            "my_rating_without": my_rating_without,
            "my_wr_without": my_wr_without,
            "rating_delta": rating_delta,
            "wr_delta": wr_delta,
        })

    # Sort by matches played
    by_matches = sorted(teammates, key=lambda x: -x["matches"])
    by_chemistry = sorted([t for t in teammates if t["matches"] >= 2],
                          key=lambda x: -x["chemistry"])
    by_winrate = sorted([t for t in teammates if t["matches"] >= 2],
                        key=lambda x: -x["win_rate"])

    # Overall stats
    total_unique = len(teammates)
    regulars = [t for t in teammates if t["matches"] >= 3]

    # Premade impact ranking: sort regulars by rating delta
    by_impact = sorted(regulars, key=lambda x: -x["rating_delta"])

    return {
        "has_data": True,
        "match_count": match_count,
        "total_unique": total_unique,
        "regulars_count": len(regulars),
        "overall_rating": overall_rating,
        "overall_wr": overall_wr,
        "by_matches": by_matches[:20],
        "by_chemistry": by_chemistry[:10],
        "by_winrate": by_winrate[:10],
        "by_impact": by_impact[:10],
        "all": by_matches,
    }


# ── Team / Squad Analysis ─────────────────────────────────
def _build_team_analysis(cfg: dict) -> dict:
    """Analyze squad compositions — duos, trios, 5-stacks and their synergies."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    from itertools import combinations

    # Per-match: collect teammates + result
    match_squads: list[dict] = []  # {teammates: set, result, map, date, my_rating, team_rating}

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        sb = data.get("scoreboard", [])
        match = data.get("match", {})
        player = data.get("player", {})
        if not sb or not match:
            continue

        target_idx = next((i for i, s in enumerate(sb) if s.get("is_target")), None)
        if target_idx is None:
            continue

        target_sid = player.get("steam_id", "") or sb[target_idx].get("steam_id", "")
        team_start = 0 if target_idx < 5 else 5

        teammates = {}
        team_kills = 0
        team_deaths = 0
        team_adr_sum = 0
        team_count = 0
        for i in range(team_start, team_start + 5):
            if i >= len(sb):
                continue
            s = sb[i]
            sid = s.get("steam_id", "")
            if s.get("is_target") or sid == target_sid or not sid:
                continue
            teammates[sid] = s.get("name", "?")
            team_kills += s.get("kills", 0)
            team_deaths += s.get("deaths", 0)
            team_adr_sum += s.get("adr", 0)
            team_count += 1

        if not teammates:
            continue

        team_kd = round(team_kills / max(team_deaths, 1), 2)
        team_avg_adr = round(team_adr_sum / max(team_count, 1), 1)

        match_squads.append({
            "teammates": teammates,
            "result": match.get("result", "?"),
            "map": match.get("map", "?"),
            "date": match.get("date", ""),
            "my_rating": player.get("rating", 0),
            "my_kd": player.get("kd", 0),
            "team_kd": team_kd,
            "team_adr": team_avg_adr,
        })

    if len(match_squads) < 3:
        return {"has_data": False}

    # Build duo stats: for every pair of teammates, track win/loss and my performance
    duo_stats: dict[tuple, dict] = {}
    # Also track solo vs group performance
    solo_matches = []  # matches with mostly randoms (<=1 repeat teammate)
    group_matches = []  # matches with 2+ repeat teammates

    # First pass: count how often each teammate appears (to detect regulars)
    tm_freq: dict[str, int] = {}
    tm_names: dict[str, str] = {}
    for ms in match_squads:
        for sid, name in ms["teammates"].items():
            tm_freq[sid] = tm_freq.get(sid, 0) + 1
            tm_names[sid] = name

    regulars = {sid for sid, cnt in tm_freq.items() if cnt >= 2}

    for ms in match_squads:
        tm_sids = set(ms["teammates"].keys())
        regular_in_match = tm_sids & regulars
        won = ms["result"] == "Sieg"

        if len(regular_in_match) >= 2:
            group_matches.append(ms)
        else:
            solo_matches.append(ms)

        # Duo combinations
        for a, b in combinations(sorted(tm_sids), 2):
            key = (a, b)
            if key not in duo_stats:
                duo_stats[key] = {"wins": 0, "losses": 0, "matches": 0,
                                  "my_rating_sum": 0, "maps": {}}
            duo_stats[key]["matches"] += 1
            duo_stats[key]["my_rating_sum"] += ms["my_rating"]
            duo_stats[key]["maps"][ms["map"]] = duo_stats[key]["maps"].get(ms["map"], 0) + 1
            if won:
                duo_stats[key]["wins"] += 1
            elif ms["result"] == "Niederlage":
                duo_stats[key]["losses"] += 1

    # Build duo list (min 2 matches together)
    duos = []
    for (a, b), ds in duo_stats.items():
        if ds["matches"] < 2:
            continue
        wr = round(ds["wins"] / ds["matches"] * 100, 1)
        avg_rating = round(ds["my_rating_sum"] / ds["matches"], 2)
        top_map = max(ds["maps"], key=ds["maps"].get) if ds["maps"] else "?"
        duos.append({
            "player_a": tm_names.get(a, "?"),
            "player_b": tm_names.get(b, "?"),
            "matches": ds["matches"],
            "wins": ds["wins"],
            "losses": ds["losses"],
            "win_rate": wr,
            "my_avg_rating": avg_rating,
            "top_map": top_map,
        })

    duos.sort(key=lambda x: (-x["matches"], -x["win_rate"]))
    best_duos = sorted([d for d in duos if d["matches"] >= 3], key=lambda x: -x["win_rate"])[:5]
    worst_duos = sorted([d for d in duos if d["matches"] >= 3], key=lambda x: x["win_rate"])[:5]

    # Detect full stacks (same 4 teammates)
    stack_tracker: dict[tuple, dict] = {}
    for ms in match_squads:
        sids = tuple(sorted(ms["teammates"].keys()))
        if len(sids) != 4:
            continue
        if sids not in stack_tracker:
            stack_tracker[sids] = {"wins": 0, "losses": 0, "matches": 0,
                                   "names": [ms["teammates"][s] for s in sids],
                                   "my_rating_sum": 0, "maps": {}}
        stack_tracker[sids]["matches"] += 1
        stack_tracker[sids]["my_rating_sum"] += ms["my_rating"]
        stack_tracker[sids]["maps"][ms["map"]] = stack_tracker[sids]["maps"].get(ms["map"], 0) + 1
        if ms["result"] == "Sieg":
            stack_tracker[sids]["wins"] += 1
        elif ms["result"] == "Niederlage":
            stack_tracker[sids]["losses"] += 1

    stacks = []
    for sids, st in stack_tracker.items():
        if st["matches"] < 2:
            continue
        wr = round(st["wins"] / st["matches"] * 100, 1)
        stacks.append({
            "names": st["names"],
            "matches": st["matches"],
            "wins": st["wins"],
            "losses": st["losses"],
            "win_rate": wr,
            "my_avg_rating": round(st["my_rating_sum"] / st["matches"], 2),
            "top_map": max(st["maps"], key=st["maps"].get) if st["maps"] else "?",
        })
    stacks.sort(key=lambda x: -x["matches"])

    # Solo vs group performance
    solo_wr = round(sum(1 for m in solo_matches if m["result"] == "Sieg") / len(solo_matches) * 100, 1) if solo_matches else 0
    solo_rating = round(sum(m["my_rating"] for m in solo_matches) / len(solo_matches), 2) if solo_matches else 0
    group_wr = round(sum(1 for m in group_matches if m["result"] == "Sieg") / len(group_matches) * 100, 1) if group_matches else 0
    group_rating = round(sum(m["my_rating"] for m in group_matches) / len(group_matches), 2) if group_matches else 0

    # Tips
    # Tipps mit festen Schwellen entfernt (2026-11-16): Rat nur mit evidence.py
    tips = []

    return {
        "has_data": True,
        "total_matches": len(match_squads),
        "total_teammates": len(tm_freq),
        "regulars_count": len(regulars),
        "solo": {"matches": len(solo_matches), "win_rate": solo_wr, "avg_rating": solo_rating},
        "group": {"matches": len(group_matches), "win_rate": group_wr, "avg_rating": group_rating},
        "duos": duos[:20],
        "best_duos": best_duos,
        "worst_duos": worst_duos,
        "stacks": stacks[:10],
        "tips": tips[:6],
    }


# ── Leaderboard ───────────────────────────────────────────
def _build_leaderboard(cfg: dict) -> dict:
    """Rank all players encountered across all matches by various metrics."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    agg: dict[str, dict] = {}
    self_sids: set[str] = set()

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        sb = data.get("scoreboard", [])
        match = data.get("match", {})
        if not sb or not match:
            continue

        # Detect self steam_id from is_target flag
        for s in sb:
            if s.get("is_target"):
                sid = s.get("steam_id", "")
                if sid:
                    self_sids.add(sid)

        for s in sb:
            sid = s.get("steam_id", "")
            if not sid:
                continue
            if sid not in agg:
                agg[sid] = {
                    "name": s["name"], "steam_id": sid, "is_self": s.get("is_target", False),
                    "matches": 0, "kills": 0, "deaths": 0, "assists": 0,
                    "adr_sum": 0, "hs_pct_sum": 0,
                    "wins": 0, "losses": 0,
                }
            p = agg[sid]
            p["name"] = s["name"]
            p["matches"] += 1
            p["kills"] += s.get("kills", 0)
            p["deaths"] += s.get("deaths", 0)
            p["assists"] += s.get("assists", 0)
            p["adr_sum"] += s.get("adr", 0)
            p["hs_pct_sum"] += s.get("hs_pct", 0)

            # Determine if this player's team won
            target_idx = next((i for i, x in enumerate(sb) if x.get("is_target")), None)
            if target_idx is not None:
                target_team = 0 if target_idx < 5 else 5
                player_team = 0 if sb.index(s) < 5 else 5
                same_team = target_team == player_team
                result = match.get("result", "?")
                if same_team:
                    won = result == "Sieg"
                else:
                    won = result == "Niederlage"
                if won:
                    p["wins"] += 1
                elif (same_team and result == "Niederlage") or (not same_team and result == "Sieg"):
                    p["losses"] += 1

    if not agg:
        return {"has_data": False}

    players = []
    for sid, p in agg.items():
        kd = round(p["kills"] / max(p["deaths"], 1), 2)
        avg_adr = round(p["adr_sum"] / max(p["matches"], 1), 1)
        avg_hs = round(p["hs_pct_sum"] / max(p["matches"], 1), 1)
        kpr = round(p["kills"] / max(p["matches"], 1), 1)
        win_rate = round(p["wins"] / max(p["matches"], 1) * 100, 1)

        players.append({
            "name": p["name"], "steam_id": sid, "is_self": p["is_self"],
            "matches": p["matches"], "kills": p["kills"], "deaths": p["deaths"],
            "assists": p["assists"], "kd": kd, "avg_adr": avg_adr,
            "avg_hs": avg_hs, "kpr": kpr, "win_rate": win_rate,
        })

    by_kd = sorted(players, key=lambda x: (-x["kd"], -x["kills"]))
    by_kills = sorted(players, key=lambda x: -x["kills"])
    by_adr = sorted(players, key=lambda x: -x["avg_adr"])

    # Find self rank
    self_rank_kd = next((i + 1 for i, p in enumerate(by_kd) if p["is_self"]), 0)
    self_rank_kills = next((i + 1 for i, p in enumerate(by_kills) if p["is_self"]), 0)

    return {
        "has_data": True,
        "total_players": len(players),
        "by_kd": by_kd,
        "by_kills": by_kills,
        "by_adr": by_adr,
        "self_rank_kd": self_rank_kd,
        "self_rank_kills": self_rank_kills,
    }


# ── Head-to-Head ──────────────────────────────────────────
def _build_h2h(cfg: dict, vs_sid: str) -> dict:
    """Compare yourself against another player across shared matches."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False, "players": []}

    # First pass: collect all players for the dropdown
    all_players: dict[str, dict] = {}
    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        for s in data.get("scoreboard", []):
            sid = s.get("steam_id", "")
            if sid and not s.get("is_target"):
                if sid not in all_players:
                    all_players[sid] = {"name": s["name"], "steam_id": sid, "matches": 0}
                all_players[sid]["name"] = s["name"]
                all_players[sid]["matches"] += 1

    players_list = sorted(all_players.values(), key=lambda x: -x["matches"])

    if not vs_sid or vs_sid not in all_players:
        return {"has_data": False, "players": players_list, "selected": None}

    # Second pass: build comparison for shared matches
    me = {"kills": 0, "deaths": 0, "assists": 0, "adr_sum": 0, "hs_sum": 0,
          "kast_sum": 0, "ok": 0, "od": 0, "trades": 0, "utility_sum": 0,
          "matches": 0, "wins": 0, "multikills": {"2k": 0, "3k": 0, "4k": 0, "5k": 0},
          "clutch_wins": 0, "clutch_attempts": 0, "ratings": []}
    them = {k: (v.copy() if isinstance(v, dict) else v) for k, v in me.items()}
    them["ratings"] = []
    them["multikills"] = {"2k": 0, "3k": 0, "4k": 0, "5k": 0}
    shared_matches = []

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        sb = data.get("scoreboard", [])
        match = data.get("match", {})
        player = data.get("player", {})

        # Check if vs_sid is in this match
        vs_entry = None
        me_entry = None
        for s in sb:
            if s.get("steam_id") == vs_sid:
                vs_entry = s
            if s.get("is_target"):
                me_entry = s

        if not vs_entry or not me_entry:
            continue

        result = match.get("result", "?")

        for stats, entry, pdata in [(me, me_entry, player), (them, vs_entry, None)]:
            stats["kills"] += entry.get("kills", 0)
            stats["deaths"] += entry.get("deaths", 0)
            stats["assists"] += entry.get("assists", 0)
            stats["adr_sum"] += entry.get("adr", 0)
            stats["hs_sum"] += entry.get("hs_pct", 0)
            stats["kast_sum"] += entry.get("kast_pct", 0)
            stats["ok"] += entry.get("opening_kills", 0)
            stats["od"] += entry.get("opening_deaths", 0)
            stats["trades"] += entry.get("trade_kills", 0)
            stats["utility_sum"] += entry.get("utility_per_round", 0)
            stats["matches"] += 1
            mk = entry.get("multikills", {})
            if mk:
                for k in ["2k", "3k", "4k", "5k"]:
                    stats["multikills"][k] += mk.get(k, 0)
            cl = entry.get("clutches", {})
            if cl:
                stats["clutch_wins"] += cl.get("wins", 0)
                stats["clutch_attempts"] += cl.get("attempts", 0)

        # Rating only available for self
        me["ratings"].append(player.get("rating", 0))
        # Determine if they were on the same team
        me_idx = next((i for i, s in enumerate(sb) if s.get("is_target")), 0)
        vs_idx = next((i for i, s in enumerate(sb) if s.get("steam_id") == vs_sid), 0)
        same_team = (me_idx < 5) == (vs_idx < 5)

        if result == "Sieg":
            me["wins"] += 1
            if same_team:
                them["wins"] += 1
        elif result == "Niederlage" and not same_team:
            them["wins"] += 1

        shared_matches.append({
            "date": match.get("date", ""), "map": match.get("map", "?"),
            "score": f"{match.get('score_own', '?')}:{match.get('score_enemy', '?')}",
            "result": result, "same_team": same_team,
            "me_kills": me_entry.get("kills", 0), "me_deaths": me_entry.get("deaths", 0),
            "me_adr": me_entry.get("adr", 0),
            "them_kills": vs_entry.get("kills", 0), "them_deaths": vs_entry.get("deaths", 0),
            "them_adr": vs_entry.get("adr", 0),
        })

    n = me["matches"]
    if n == 0:
        return {"has_data": False, "players": players_list, "selected": None}

    def finalize(s):
        n = max(s["matches"], 1)
        return {
            "kills": s["kills"], "deaths": s["deaths"], "assists": s["assists"],
            "kd": round(s["kills"] / max(s["deaths"], 1), 2),
            "avg_adr": round(s["adr_sum"] / n, 1),
            "avg_hs": round(s["hs_sum"] / n, 1),
            "avg_kast": round(s["kast_sum"] / n, 1),
            "ok": s["ok"], "od": s["od"], "trades": s["trades"],
            "avg_utility": round(s["utility_sum"] / n, 2),
            "wins": s["wins"], "win_rate": round(s["wins"] / n * 100, 1),
            "multikills": s["multikills"],
            "clutch_wins": s["clutch_wins"], "clutch_attempts": s["clutch_attempts"],
        }

    me_final = finalize(me)
    me_final["avg_rating"] = round(sum(me["ratings"]) / len(me["ratings"]), 2) if me["ratings"] else 0
    them_final = finalize(them)

    return {
        "has_data": True,
        "players": players_list,
        "selected": all_players[vs_sid],
        "shared_matches": len(shared_matches),
        "matches": shared_matches,
        "me": me_final,
        "them": them_final,
    }


# ── Clutch Analysis ───────────────────────────────────────
def _build_clutch_analysis(cfg: dict) -> dict:
    """Deep analysis of clutch situations across all matches."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    if not export_dir or not export_dir.exists():
        return {"has_data": False}

    total_attempts = 0
    total_wins = 0
    matches_with_clutches = []
    by_map: dict[str, dict] = {}
    by_side = {"CT": {"attempts": 0, "wins": 0}, "T": {"attempts": 0, "wins": 0}}
    clutch_rounds = []

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue

        m = data.get("match", {})
        p = data.get("player", {})
        cl = p.get("clutches", {})
        timeline = data.get("round_timeline", [])
        attempts = cl.get("attempts", 0)
        wins = cl.get("wins", 0)

        if attempts == 0:
            continue

        total_attempts += attempts
        total_wins += wins
        map_name = m.get("map", "?")

        if map_name not in by_map:
            by_map[map_name] = {"attempts": 0, "wins": 0}
        by_map[map_name]["attempts"] += attempts
        by_map[map_name]["wins"] += wins

        matches_with_clutches.append({
            "date": m.get("date", ""), "map": map_name,
            "score": f"{m.get('score_own', '?')}:{m.get('score_enemy', '?')}",
            "result": m.get("result", "?"),
            "attempts": attempts, "wins": wins,
            "rating": p.get("rating", 0),
        })

        # Find clutch rounds from timeline (rounds where player got 1+ kills
        # and was last alive — approximate by: survived + won + kills >= 1)
        for r in timeline:
            won = r.get("won", False)
            side = r.get("side", "?")

            # Detect potential clutch rounds: player got kills and the round
            # was close (we use a heuristic — died_early=False, kills >= 1)
            events = r.get("events", [])
            kill_count = sum(1 for e in events if e.get("type") == "kill")

            # A clutch-like round: player killed 1+ enemies after teammates
            # died (approximate: player has kills, didn't die early, won)
            if kill_count >= 2 and won and not r.get("died_early", False):
                weapons_used = [e.get("weapon", "?") for e in events if e.get("type") == "kill"]
                clutch_rounds.append({
                    "round": r.get("round", 0), "side": side,
                    "kills": kill_count, "won": won,
                    "weapons": weapons_used,
                    "date": m.get("date", ""), "map": map_name,
                })
                if side in by_side:
                    by_side[side]["attempts"] += 1
                    if won:
                        by_side[side]["wins"] += 1

    if total_attempts == 0:
        return {"has_data": False}

    # Map stats
    map_stats = []
    for map_name, ms in sorted(by_map.items(), key=lambda x: -x[1]["attempts"]):
        wr = round(ms["wins"] / max(ms["attempts"], 1) * 100, 1)
        map_stats.append({
            "map": map_name, "attempts": ms["attempts"],
            "wins": ms["wins"], "win_rate": wr,
        })

    # Overall
    overall_wr = round(total_wins / max(total_attempts, 1) * 100, 1)

    # Best/worst clutch matches
    best = sorted([m for m in matches_with_clutches if m["wins"] > 0],
                  key=lambda x: -x["wins"])[:5]
    worst = sorted([m for m in matches_with_clutches if m["wins"] == 0 and m["attempts"] >= 2],
                   key=lambda x: -x["attempts"])[:5]

    return {
        "has_data": True,
        "total_attempts": total_attempts,
        "total_wins": total_wins,
        "win_rate": overall_wr,
        "matches_count": len(matches_with_clutches),
        "map_stats": map_stats,
        "by_side": by_side,
        "matches": sorted(matches_with_clutches, key=lambda x: x["date"], reverse=True),
        "highlight_rounds": sorted(clutch_rounds, key=lambda x: -x["kills"])[:15],
        "best_matches": best,
        "worst_matches": worst,
    }
