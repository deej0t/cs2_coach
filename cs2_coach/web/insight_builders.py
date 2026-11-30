"""Daten fuer Session-Insights, Rundenanalyse, KI-Erzaehlkontext, Watch-Status und Digest.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from ..evidence import MIN_PER_GROUP, compare_groups


def _build_session_insights(exports: list[dict]) -> dict:
    """Analyze optimal play time and fatigue patterns across all sessions."""
    if len(exports) < 5:
        return {"has_data": False}

    # ── Optimal Play Time ──
    # Group by time bracket: 6-12=Morgens, 12-17=Nachmittags, 17-21=Abends, 21-6=Nachts
    brackets = {
        "Morgens (6–12h)": (6, 12),
        "Nachmittags (12–17h)": (12, 17),
        "Abends (17–21h)": (17, 21),
        "Nachts (21–6h)": (21, 6),
    }

    bracket_data: dict[str, list[dict]] = {b: [] for b in brackets}
    hourly_data: dict[int, list[dict]] = {h: [] for h in range(24)}

    for e in exports:
        h = e.get("time_hour", -1)
        if h < 0:
            continue
        hourly_data[h].append(e)
        for bname, (start, end) in brackets.items():
            if start < end:
                if start <= h < end:
                    bracket_data[bname].append(e)
            else:  # wraps around midnight (21-6)
                if h >= start or h < end:
                    bracket_data[bname].append(e)

    playtime = []
    for bname in brackets:
        matches = bracket_data[bname]
        if not matches:
            continue
        n = len(matches)
        avg_rating = round(sum(m.get("rating", 0) for m in matches) / n, 2)
        avg_kd = round(sum(m.get("kd", 0) for m in matches) / n, 2)
        wins = sum(1 for m in matches if m.get("result") == "Sieg")
        wr = round(wins / n * 100, 1)
        playtime.append({
            "bracket": bname,
            "matches": n,
            "avg_rating": avg_rating,
            "avg_kd": avg_kd,
            "win_rate": wr,
        })

    # Find best/worst bracket
    best_time = max(playtime, key=lambda b: b["avg_rating"]) if playtime else None
    worst_time = min(playtime, key=lambda b: b["avg_rating"]) if playtime else None

    # Hourly breakdown for chart
    hourly = []
    for h in range(24):
        matches = hourly_data[h]
        if matches:
            hourly.append({
                "hour": h,
                "matches": len(matches),
                "avg_rating": round(sum(m.get("rating", 0) for m in matches) / len(matches), 2),
                "win_rate": round(sum(1 for m in matches if m.get("result") == "Sieg") / len(matches) * 100, 1),
            })
        else:
            hourly.append({"hour": h, "matches": 0, "avg_rating": 0, "win_rate": 0})

    # ── Fatigue Detection ──
    # Group by date, then analyze performance by game number within session
    by_date: dict[str, list[dict]] = {}
    for e in exports:
        date = e.get("date", "?")[:10]
        by_date.setdefault(date, []).append(e)

    # Collect ratings by game position (game 1, 2, 3, 4, 5+)
    pos_ratings: dict[int, list[float]] = {}
    for date, matches in by_date.items():
        if len(matches) < 2:
            continue
        # Sort by datetime within a day
        day_sorted = sorted(matches, key=lambda m: m.get("datetime", m.get("date", "")))
        for i, m in enumerate(day_sorted):
            pos = min(i + 1, 6)  # cap at position 6 ("6+")
            pos_ratings.setdefault(pos, []).append(m.get("rating", 0))

    fatigue_curve = []
    for pos in sorted(pos_ratings.keys()):
        ratings = pos_ratings[pos]
        if ratings:
            label = f"Spiel {pos}" if pos < 6 else "Spiel 6+"
            fatigue_curve.append({
                "position": pos,
                "label": label,
                "avg_rating": round(sum(ratings) / len(ratings), 2),
                "matches": len(ratings),
            })

    # Detect fatigue: compare game 1-2 avg with game 4+ avg
    early_games = [r for p, rs in pos_ratings.items() if p <= 2 for r in rs]
    late_games = [r for p, rs in pos_ratings.items() if p >= 4 for r in rs]
    # Frueher reichte eine Differenz ueber 0.05, um "Ermuedung erkannt -
    # Pause nach dem 3. Match" zu empfehlen, und alles darunter hiess
    # "Keine Ermuedung, dein Rating bleibt stabil". Beides ohne Blick
    # darauf, ob die Differenz von Rauschen zu unterscheiden ist.
    # A = Spiel 1-2, B = Spiel 4+; "A belastbar besser" heisst Ermuedung.
    fc = compare_groups(early_games, late_games)
    if fc is None:
        fatigue = {"state": "too_few", "text":
                   f"Zu wenige Matches fuer eine Aussage: {len(early_games)} als Spiel 1-2, "
                   f"{len(late_games)} als Spiel 4+ einer Session (mindestens {MIN_PER_GROUP} je Gruppe)."}
    elif fc.a_better:
        fatigue = {"state": "fatigue", "text":
                   f"Ab dem 4. Spiel einer Session spielst du belastbar schlechter: Rating "
                   f"{fc.mean_b} statt {fc.mean_a} ({fc.note()}). Nach dem 3. Match eine Pause einlegen."}
    elif fc.b_better:
        fatigue = {"state": "warmup", "text":
                   f"Ab dem 4. Spiel spielst du belastbar besser: Rating {fc.mean_b} statt "
                   f"{fc.mean_a} ({fc.note()}). Du brauchst offenbar Anlaufzeit."}
    elif fc.no_difference:
        fatigue = {"state": "stable", "text":
                   f"Belegt stabil: kein nennenswerter Unterschied zwischen Spiel 1-2 und "
                   f"Spiel 4+ ({fc.note()})."}
    else:
        fatigue = {"state": "open", "text":
                   f"Noch offen. Spiel 1-2: Rating {fc.mean_a}, Spiel 4+: {fc.mean_b} - "
                   f"{fc.note()}. Weder Ermuedung noch Stabilitaet sind damit belegt."}

    # Optimal session length
    session_lengths: dict[int, list[float]] = {}
    for date, matches in by_date.items():
        n = len(matches)
        if n >= 1:
            avg_r = sum(m.get("rating", 0) for m in matches) / n
            wr = sum(1 for m in matches if m.get("result") == "Sieg") / n * 100
            session_lengths.setdefault(n, []).append(avg_r)

    length_stats = []
    for length in sorted(session_lengths.keys()):
        ratings = session_lengths[length]
        label = f"{length} Match{'es' if length != 1 else ''}"
        length_stats.append({
            "length": length,
            "label": label,
            "sessions": len(ratings),
            "avg_rating": round(sum(ratings) / len(ratings), 2),
        })

    optimal_length = max(length_stats, key=lambda l: l["avg_rating"]) if length_stats else None

    return {
        "has_data": True,
        "playtime": playtime,
        "best_time": best_time,
        "worst_time": worst_time,
        "hourly": hourly,
        "fatigue_curve": fatigue_curve,
        "fatigue": fatigue,
        "length_stats": length_stats,
        "optimal_length": optimal_length,
    }


def _analyze_rounds(data: dict) -> dict:
    """Analyze round_timeline for death categories and round highlights."""
    timeline = data.get("round_timeline", [])
    if not timeline:
        return {"deaths": [], "death_summary": {}, "highlights": [], "highlight_summary": {}}

    total_rounds = len(timeline)

    # ── Death Categorization ──
    # Categories: Positioning (died without kills, early), Timing (died early with bad pct),
    # Aim (died in duel — had a kill event close to death), Utility (died to nade/molotov),
    # Numbers (died when outnumbered — 0 kills, late in round)
    death_categories = []
    util_weapons = {"hegrenade", "molotov", "incgrenade", "inferno", "flashbang"}

    for r in timeline:
        if not r.get("player_died"):
            continue

        death_event = None
        kill_events = []
        for e in r["events"]:
            if e["type"] == "death":
                death_event = e
            elif e["type"] == "kill":
                kill_events.append(e)

        if not death_event:
            continue

        death_pct = death_event.get("pct", 50)
        weapon = death_event.get("weapon", "")
        kills_in_round = r.get("player_kills", 0)

        # Determine category
        if weapon in util_weapons:
            category = "Utility"
            reason = f"Gestorben durch {weapon}"
        elif r.get("died_early") or death_pct <= 25:
            if kills_in_round == 0:
                category = "Positioning"
                reason = "Frueh gestorben ohne Impact — schlechte Position"
            else:
                category = "Timing"
                reason = "Frueh gestorben trotz Kill — Overpeek"
        elif kills_in_round == 0 and death_pct >= 60:
            category = "Numbers"
            reason = "Spaet gestorben ohne Kill — Ueberzahl-Situation verloren"
        elif kills_in_round > 0 and any(abs(k["pct"] - death_pct) < 10 for k in kill_events):
            category = "Aim"
            reason = f"Duell verloren ({kills_in_round}K)"
        elif kills_in_round == 0:
            category = "Positioning"
            reason = "Gestorben ohne Trade-Moeglichkeit"
        else:
            category = "Aim"
            reason = f"Gestorben nach {kills_in_round} Kill(s)"

        death_categories.append({
            "round": r["round"],
            "side": r["side"],
            "won": r["won"],
            "category": category,
            "reason": reason,
            "weapon": weapon,
            "killer": death_event.get("killer", "?"),
            "death_pct": death_pct,
            "kills": kills_in_round,
        })

    # Summary counts
    cat_counts = {}
    for d in death_categories:
        cat_counts[d["category"]] = cat_counts.get(d["category"], 0) + 1

    death_summary = {
        "total": len(death_categories),
        "categories": cat_counts,
        "worst": max(cat_counts, key=cat_counts.get) if cat_counts else None,
    }

    # ── Round Highlights ──
    highlights = []
    for r in timeline:
        kills = r.get("player_kills", 0)
        died = r.get("player_died", False)
        won = r.get("won", False)
        events = r.get("events", [])

        # Check for opening kill (first kill event with low pct)
        has_opening = False
        kill_events = [e for e in events if e["type"] == "kill"]
        if kill_events and kill_events[0].get("pct", 100) <= 35:
            has_opening = True

        # Check for clutch (last alive, multiple enemies)
        has_bomb = any(e["type"] in ("bomb_plant", "bomb_defuse") and e.get("is_self") for e in events)

        # Classify round
        if kills >= 3:
            tag = "hero"
            label = f"{kills}K Highlight"
        elif has_opening and won and kills >= 1:
            tag = "impact"
            label = "Opening-Kill + Win"
        elif has_bomb and won:
            tag = "clutch"
            label = "Bombe + Sieg"
        elif kills >= 2 and won:
            tag = "impact"
            label = f"{kills}K Impact"
        elif not died and won and kills == 0:
            tag = "silent"
            label = "Survived (kein Kill)"
        elif kills == 0 and died and r.get("died_early"):
            tag = "throw"
            label = "Frueh gestorben, 0 Impact"
        elif kills == 0 and died and not won:
            tag = "invisible"
            label = "0K Death, Runde verloren"
        else:
            tag = "normal"
            label = None

        if tag != "normal":
            highlights.append({
                "round": r["round"],
                "side": r["side"],
                "won": won,
                "tag": tag,
                "label": label,
                "kills": kills,
                "died": died,
            })

    # Highlight summary
    tag_counts = {}
    for h in highlights:
        tag_counts[h["tag"]] = tag_counts.get(h["tag"], 0) + 1

    highlight_summary = {
        "total_rounds": total_rounds,
        "hero": tag_counts.get("hero", 0),
        "impact": tag_counts.get("impact", 0),
        "clutch": tag_counts.get("clutch", 0),
        "throw": tag_counts.get("throw", 0),
        "invisible": tag_counts.get("invisible", 0),
        "silent": tag_counts.get("silent", 0),
    }

    return {
        "deaths": death_categories,
        "death_summary": death_summary,
        "highlights": highlights,
        "highlight_summary": highlight_summary,
    }


def _build_round_narration_context(
    target_round: dict,
    round_num: int,
    timeline: list[dict],
    player: dict,
    match_info: dict,
) -> str:
    """Build a detailed text context for AI round narration."""
    player_name = player.get("name", "Spieler")
    map_name = match_info.get("map", "?")
    score_own = match_info.get("score_own", "?")
    score_enemy = match_info.get("score_enemy", "?")
    result = match_info.get("result", "?")

    # Current round score (rounds won before this round)
    rounds_won_before = sum(1 for r in timeline if r["round"] < round_num and r.get("won"))
    rounds_lost_before = round_num - 1 - rounds_won_before

    side = target_round.get("side", "?")
    won = target_round.get("won", False)
    kills = target_round.get("player_kills", 0)
    died = target_round.get("player_died", False)
    died_early = target_round.get("died_early", False)
    events = target_round.get("events", [])

    # Build event timeline
    event_lines = []
    for e in events:
        pct = e.get("pct", "?")
        if e["type"] == "kill":
            hs = " (Headshot)" if e.get("headshot") else ""
            event_lines.append(
                f"  [{pct}%] {player_name} toetet {e.get('target', '?')} "
                f"mit {e.get('weapon', '?')}{hs}"
            )
        elif e["type"] == "death":
            hs = " (Headshot)" if e.get("headshot") else ""
            event_lines.append(
                f"  [{pct}%] {player_name} stirbt durch {e.get('killer', '?')} "
                f"mit {e.get('weapon', '?')}{hs}"
            )
        elif e["type"] == "bomb_plant":
            who = player_name if e.get("is_self") else "Teammate"
            event_lines.append(f"  [{pct}%] {who} pflanzt die Bombe")
        elif e["type"] == "bomb_defuse":
            who = player_name if e.get("is_self") else "Teammate"
            event_lines.append(f"  [{pct}%] {who} entschaerft die Bombe")

    events_text = "\n".join(event_lines) if event_lines else "  Keine Events erfasst."

    # Previous round context
    prev_ctx = ""
    if round_num > 1:
        prev = next((r for r in timeline if r["round"] == round_num - 1), None)
        if prev:
            pw = "gewonnen" if prev.get("won") else "verloren"
            pk = prev.get("player_kills", 0)
            prev_ctx = f"Vorherige Runde (R{round_num - 1}): {pw}, {pk} Kills"

    # Next round context
    next_ctx = ""
    nxt = next((r for r in timeline if r["round"] == round_num + 1), None)
    if nxt:
        nw = "gewonnen" if nxt.get("won") else "verloren"
        next_ctx = f"Naechste Runde (R{round_num + 1}): {nw}"

    ctx = f"""=== RUNDEN-KONTEXT ===

Match: {map_name} — Endstand {score_own}:{score_enemy} ({result})
Spieler: {player_name}
Runde: {round_num} von {len(timeline)}
Spielstand vor dieser Runde: {rounds_won_before}:{rounds_lost_before}
Seite: {side}
{prev_ctx}

=== RUNDE {round_num} — EVENTS (chronologisch) ===
{events_text}

=== ERGEBNIS ===
Runde {"gewonnen" if won else "verloren"}
Kills: {kills}
Gestorben: {"Ja" + (" (frueh)" if died_early else "") if died else "Nein (ueberlebt)"}
{next_ctx}"""

    return ctx


def _build_match_narration_context(data: dict) -> str:
    """Build comprehensive match context for full-match AI narration."""
    player = data.get("player", {})
    match = data.get("match", {})
    timeline = data.get("round_timeline", [])
    economy = data.get("economy", {})
    duel_matrix = data.get("duel_matrix", [])

    player_name = player.get("name", "Spieler")
    map_name = match.get("map", "?")
    score_own = match.get("score_own", "?")
    score_enemy = match.get("score_enemy", "?")
    result = match.get("result", "?")
    total_rounds = match.get("total_rounds", len(timeline))

    # ── Player stats overview ──
    stats_block = f"""Spieler: {player_name}
Map: {map_name} — {score_own}:{score_enemy} ({result})
Rating: {player.get('rating', '?')} | K/D: {player.get('kd', '?')} ({player.get('kills', '?')}/{player.get('deaths', '?')}/{player.get('assists', '?')})
ADR: {player.get('adr', '?')} | HS%: {player.get('hs_pct', '?')}% | KAST: {player.get('kast_pct', '?')}%
Counter-Strafe: {player.get('counter_strafe_pct', '?')}% aller Schuesse (Gewehre auf sichtbare Gegner: {(player.get('counter_strafe_split') or {}).get('rifle_seen_pct', '?')}%, Pistolen: {(player.get('counter_strafe_split') or {}).get('pistol_pct', '?')}%) | Accuracy: {player.get('accuracy', '?')}%
Opening Duels: {player.get('opening_kills', 0)}W / {player.get('opening_deaths', 0)}L
Survival Rate: {player.get('survival_rate', '?')}%"""

    # Side split
    ss = player.get("side_split", {})
    if ss:
        stats_block += f"\nCT: {ss.get('ct_kills', 0)}K/{ss.get('ct_deaths', 0)}D | T: {ss.get('t_kills', 0)}K/{ss.get('t_deaths', 0)}D"

    # ── Round-by-round compact timeline ──
    round_lines = []
    for r in timeline:
        rn = r["round"]
        side = r.get("side", "?")
        won = "W" if r.get("won") else "L"
        kills = r.get("player_kills", 0)

        events_short = []
        for e in r.get("events", []):
            pct = e.get("pct", "?")
            if e["type"] == "kill":
                hs = "HS" if e.get("headshot") else ""
                events_short.append(f"Kill {e.get('target', '?')} ({e.get('weapon', '?')}{' '+hs if hs else ''}) @{pct}%")
            elif e["type"] == "death":
                hs = "HS" if e.get("headshot") else ""
                events_short.append(f"Tod durch {e.get('killer', '?')} ({e.get('weapon', '?')}{' '+hs if hs else ''}) @{pct}%")
            elif e["type"] == "bomb_plant" and e.get("is_self"):
                events_short.append(f"Bombe gelegt @{pct}%")
            elif e["type"] == "bomb_defuse" and e.get("is_self"):
                events_short.append(f"Bombe entschaerft @{pct}%")

        ev_str = " | ".join(events_short) if events_short else "keine Events"
        early = " [FRUEH]" if r.get("died_early") else ""
        round_lines.append(f"R{rn} {side} {won} {kills}K{early}: {ev_str}")

    # Split into halves
    half1 = [l for l in round_lines if int(l.split()[0][1:]) <= 12]
    half2 = [l for l in round_lines if int(l.split()[0][1:]) > 12]

    # ── Key rounds identification ──
    key_rounds = []
    for r in timeline:
        kills = r.get("player_kills", 0)
        died_early = r.get("died_early", False)
        won = r.get("won", False)
        has_bomb = any(e["type"] in ("bomb_plant", "bomb_defuse") and e.get("is_self") for e in r.get("events", []))

        if kills >= 3:
            key_rounds.append(f"R{r['round']}: {kills}K HIGHLIGHT")
        elif has_bomb and won:
            key_rounds.append(f"R{r['round']}: Bombe + Sieg")
        elif kills == 0 and died_early and not won:
            key_rounds.append(f"R{r['round']}: Frueh gestorben, 0 Impact — Runde verloren")

    # ── Economy summary ──
    econ_lines = []
    for buy_type in ["pistol", "eco", "force", "fullbuy"]:
        e = economy.get(buy_type, {})
        if e and e.get("rounds", 0) > 0:
            econ_lines.append(f"{buy_type.title()}: {e.get('rounds',0)} Runden, K/D {e.get('kd','?')}, WR {e.get('win_rate','?')}%, ADR {e.get('adr','?')}")

    # ── Top duels ──
    duel_lines = []
    if duel_matrix:
        sorted_duels = sorted(duel_matrix, key=lambda d: d.get("kills", 0) + d.get("deaths", 0), reverse=True)[:5]
        for d in sorted_duels:
            duel_lines.append(f"{d.get('name','?')}: {d.get('kills',0)}K/{d.get('deaths',0)}D (K/D {d.get('kd','?')})")

    # ── Momentum (streaks) ──
    streaks = []
    current_streak = 0
    streak_type = None
    for r in timeline:
        w = r.get("won", False)
        if streak_type is None:
            streak_type = w
            current_streak = 1
        elif w == streak_type:
            current_streak += 1
        else:
            if current_streak >= 3:
                label = "Siegesserie" if streak_type else "Niederlagenserie"
                start_r = r["round"] - current_streak
                streaks.append(f"{label}: R{start_r}-R{r['round']-1} ({current_streak} Runden)")
            streak_type = w
            current_streak = 1
    if current_streak >= 3:
        label = "Siegesserie" if streak_type else "Niederlagenserie"
        start_r = timeline[-1]["round"] - current_streak + 1
        streaks.append(f"{label}: R{start_r}-R{timeline[-1]['round']} ({current_streak} Runden)")

    ctx = f"""=== MATCH-KONTEXT ===

{stats_block}

=== ERSTE HAELFTE (R1-R12) ===
{chr(10).join(half1)}

=== ZWEITE HAELFTE (R13+) ===
{chr(10).join(half2)}

=== SCHLUESSELRUNDEN ===
{chr(10).join(key_rounds) if key_rounds else "Keine besonderen Highlight/Throw-Runden"}

=== MOMENTUM ===
{chr(10).join(streaks) if streaks else "Keine laengeren Serien"}

=== ECONOMY ===
{chr(10).join(econ_lines) if econ_lines else "Keine Economy-Daten"}

=== TOP-DUELLE ===
{chr(10).join(duel_lines) if duel_lines else "Keine Duel-Daten"}

=== GESAMT: {total_rounds} Runden ==="""

    return ctx


def _get_analyzed_filenames(cfg: dict) -> set[str]:
    """Get set of demo filenames that have already been analyzed."""
    vault_path = cfg.get("obsidian_vault_path", "")
    sub = cfg.get("coach_subfolder", "CS2-Coach")
    export_dir = Path(vault_path) / sub / "exports" if vault_path else None
    analyzed = set()
    if export_dir and export_dir.exists():
        for ef in export_dir.glob("*_coach.json"):
            try:
                data = json.loads(ef.read_text(encoding="utf-8"))
                demo_file = data.get("match", {}).get("demo_file", "")
                if demo_file:
                    analyzed.add(demo_file)
            except Exception:
                pass
    return analyzed


def _build_watch_status(cfg: dict) -> dict:
    """Build status info for the folder-watch page."""
    demo_folder = cfg.get("demo_folder", "")
    if not demo_folder:
        return {"has_folder": False}

    folder_path = Path(demo_folder)
    if not folder_path.is_dir():
        return {"has_folder": True, "folder_exists": False, "path": demo_folder}

    demos = sorted(folder_path.glob("*.dem"), key=lambda p: p.name, reverse=True)
    analyzed_files = _get_analyzed_filenames(cfg)
    new_demos = [d for d in demos if d.name not in analyzed_files]

    from cs2_coach.parser import _read_demo_timestamp
    recent = []
    for d in demos[:10]:
        recent.append({
            "name": d.name,
            "path": str(d),
            "size_mb": round(d.stat().st_size / (1024 * 1024), 1),
            "date": _read_demo_timestamp(d).strftime("%Y-%m-%d %H:%M"),
            "analyzed": d.name in analyzed_files,
        })

    return {
        "has_folder": True,
        "folder_exists": True,
        "path": demo_folder,
        "total": len(demos),
        "analyzed": len(demos) - len(new_demos),
        "new": len(new_demos),
        "recent": recent,
    }


def _build_digest(exports: list[dict]) -> dict:
    """Build weekly and monthly digest summaries from export data."""
    if not exports:
        return {"has_data": False, "periods": []}

    from collections import defaultdict

    # Parse dates and group by week and month
    weekly = defaultdict(list)
    monthly = defaultdict(list)
    for e in exports:
        date_str = e.get("date", "")
        if not date_str or date_str == "?":
            continue
        try:
            dt = datetime.strptime(date_str[:10], "%Y-%m-%d")
        except (ValueError, TypeError):
            continue
        # ISO week key
        iso = dt.isocalendar()
        wk = f"{iso[0]}-W{iso[1]:02d}"
        weekly[wk].append(e)
        # Month key
        mk = dt.strftime("%Y-%m")
        monthly[mk].append(e)

    def _summarize(matches: list[dict], label: str, key: str) -> dict:
        n = len(matches)
        wins = sum(1 for m in matches if m.get("result") == "Sieg")
        losses = sum(1 for m in matches if m.get("result") == "Niederlage")
        draws = n - wins - losses
        avg_rating = round(sum(m.get("rating", 0) for m in matches) / max(n, 1), 2)
        avg_kd = round(sum(m.get("kd", 0) for m in matches) / max(n, 1), 2)
        avg_adr = round(sum(m.get("adr", 0) for m in matches) / max(n, 1), 1)
        avg_hs = round(sum(m.get("hs_pct", 0) for m in matches) / max(n, 1), 1)
        avg_kast = round(sum(m.get("kast", 0) for m in matches) / max(n, 1), 1)
        total_kills = sum(m.get("kills", 0) for m in matches)
        total_deaths = sum(m.get("deaths", 0) for m in matches)
        win_rate = round(wins / max(n, 1) * 100, 1)

        # Maps played
        from collections import Counter
        map_counts = Counter(m.get("map", "?") for m in matches)
        maps = [{"name": mp, "count": c} for mp, c in map_counts.most_common()]

        # Best and worst match
        best = max(matches, key=lambda m: m.get("rating", 0))
        worst = min(matches, key=lambda m: m.get("rating", 0))

        # Trend: compare first half vs second half
        sorted_m = sorted(matches, key=lambda m: m.get("date", ""))
        half = max(len(sorted_m) // 2, 1)
        first_half = sorted_m[:half]
        second_half = sorted_m[half:]
        trend_rating = round(
            sum(m.get("rating", 0) for m in second_half) / max(len(second_half), 1)
            - sum(m.get("rating", 0) for m in first_half) / max(len(first_half), 1), 2
        )

        return {
            "label": label,
            "key": key,
            "matches": n,
            "wins": wins, "losses": losses, "draws": draws,
            "win_rate": win_rate,
            "avg_rating": avg_rating, "avg_kd": avg_kd, "avg_adr": avg_adr,
            "avg_hs": avg_hs, "avg_kast": avg_kast,
            "total_kills": total_kills, "total_deaths": total_deaths,
            "maps": maps,
            "best": {"map": best.get("map"), "rating": best.get("rating"), "score": best.get("score"), "date": best.get("date")},
            "worst": {"map": worst.get("map"), "rating": worst.get("rating"), "score": worst.get("score"), "date": worst.get("date")},
            "trend_rating": trend_rating,
            "match_list": sorted_m,
        }

    month_names = {
        "01": "Januar", "02": "Februar", "03": "Maerz", "04": "April",
        "05": "Mai", "06": "Juni", "07": "Juli", "08": "August",
        "09": "September", "10": "Oktober", "11": "November", "12": "Dezember",
    }

    periods = []
    # Monthly summaries (most recent first)
    sorted_months = sorted(monthly.keys(), reverse=True)
    for i, mk in enumerate(sorted_months):
        mm = mk[-2:]
        label = f"{month_names.get(mm, mm)} {mk[:4]}"
        summary = _summarize(monthly[mk], label, mk)
        # Delta to previous month
        if i + 1 < len(sorted_months):
            prev = _summarize(monthly[sorted_months[i + 1]], "", "")
            summary["delta"] = {
                "rating": round(summary["avg_rating"] - prev["avg_rating"], 2),
                "kd": round(summary["avg_kd"] - prev["avg_kd"], 2),
                "adr": round(summary["avg_adr"] - prev["avg_adr"], 1),
                "hs": round(summary["avg_hs"] - prev["avg_hs"], 1),
                "kast": round(summary["avg_kast"] - prev["avg_kast"], 1),
                "win_rate": round(summary["win_rate"] - prev["win_rate"], 1),
                "prev_label": prev["label"] if prev["label"] else sorted_months[i + 1],
            }
        periods.append(summary)

    # Weekly summaries (most recent first)
    sorted_weeks = sorted(weekly.keys(), reverse=True)[:8]
    weekly_periods = []
    for i, wk in enumerate(sorted_weeks):
        label = f"KW {wk.split('-W')[1]} / {wk.split('-W')[0]}"
        summary = _summarize(weekly[wk], label, wk)
        if i + 1 < len(sorted_weeks):
            prev_wk = sorted_weeks[i + 1]
            prev = _summarize(weekly[prev_wk], "", "")
            summary["delta"] = {
                "rating": round(summary["avg_rating"] - prev["avg_rating"], 2),
                "kd": round(summary["avg_kd"] - prev["avg_kd"], 2),
                "adr": round(summary["avg_adr"] - prev["avg_adr"], 1),
                "hs": round(summary["avg_hs"] - prev["avg_hs"], 1),
                "kast": round(summary["avg_kast"] - prev["avg_kast"], 1),
                "win_rate": round(summary["win_rate"] - prev["win_rate"], 1),
                "prev_label": prev["label"] if prev["label"] else prev_wk,
            }
        weekly_periods.append(summary)

    return {
        "has_data": True,
        "periods": periods,
        "weekly": weekly_periods,
    }


def _render_digest_markdown(period: dict) -> str:
    """Render a digest period as Obsidian Markdown."""
    p = period
    lines = [
        f"# Digest: {p['label']}",
        "",
        f"**Matches:** {p['matches']} ({p['wins']}W / {p['losses']}L / {p['draws']}D)",
        f"**Win-Rate:** {p['win_rate']}%",
        "",
        "## Durchschnittswerte",
        "",
        "| Metrik | Wert |",
        "|--------|------|",
        f"| Rating | {p['avg_rating']} |",
        f"| K/D | {p['avg_kd']} |",
        f"| ADR | {p['avg_adr']} |",
        f"| HS% | {p['avg_hs']}% |",
        f"| KAST% | {p['avg_kast']}% |",
        f"| Kills | {p['total_kills']} |",
        f"| Deaths | {p['total_deaths']} |",
        "",
        "## Maps",
        "",
    ]
    for m in p.get("maps", []):
        lines.append(f"- **{m['name']}**: {m['count']}x gespielt")
    lines += [
        "",
        "## Highlights",
        "",
        f"- **Bestes Match:** {p['best']['map']} ({p['best']['score']}) — Rating {p['best']['rating']}",
        f"- **Schlechtestes Match:** {p['worst']['map']} ({p['worst']['score']}) — Rating {p['worst']['rating']}",
        f"- **Trend:** Rating {'gestiegen' if p['trend_rating'] > 0 else 'gesunken'} ({'+' if p['trend_rating'] > 0 else ''}{p['trend_rating']})",
        "",
        "---",
        f"*Generiert am {datetime.now().strftime('%Y-%m-%d %H:%M')} von CS2 Coach*",
    ]
    return "\n".join(lines)
