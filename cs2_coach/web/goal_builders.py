"""Daten fuer Ziele (GOAL_METRICS), persoenliche Rekorde, Gewohnheiten und Sessions.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

import json
from pathlib import Path


GOALS_FILE = "cs2_coach_goals.json"


def _goals_path(cfg: dict) -> Path:
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if vault_path:
        return Path(vault_path) / subfolder / GOALS_FILE
    return Path(GOALS_FILE)


def _load_goals(cfg: dict) -> list[dict]:
    p = _goals_path(cfg)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return []


def _save_goals(cfg: dict, goals: list[dict]):
    p = _goals_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(goals, indent=2, ensure_ascii=False), encoding="utf-8")


GOAL_METRICS = {
    "adr": {"label": "ADR", "desc": "Average Damage per Round", "key": "adr", "fmt": ".1f", "higher_better": True},
    "hs_pct": {"label": "HS%", "desc": "Headshot-Prozent", "key": "hs_pct", "fmt": ".1f", "higher_better": True},
    "kast": {"label": "KAST%", "desc": "Kill/Assist/Survived/Traded", "key": "kast", "fmt": ".1f", "higher_better": True},
    "rating": {"label": "Rating", "desc": "Gesamtbewertung", "key": "rating", "fmt": ".2f", "higher_better": True},
    "kd": {"label": "K/D", "desc": "Kill/Death-Ratio", "key": "kd", "fmt": ".2f", "higher_better": True},
    "counter_strafe": {"label": "Counter-Strafe%", "desc": "Anteil stehender Schuesse", "key": "counter_strafe", "fmt": ".1f", "higher_better": True},
    "crosshair": {"label": "Crosshair Placement", "desc": "Grad-Abweichung (niedriger = besser)", "key": "crosshair_placement", "fmt": ".1f", "higher_better": False},
    "win_rate": {"label": "Win-Rate%", "desc": "Gewinnrate ueber letzte 10", "key": "_win_rate", "fmt": ".1f", "higher_better": True},
}


def _compute_goal_progress(goals: list[dict], exports: list[dict]) -> list[dict]:
    """Add current value and progress percentage to each goal."""
    if not exports:
        return [dict(g, current=0, pct=0, achieved=False, trend=[]) for g in goals]

    last10 = exports[:10]
    n = len(last10)

    result = []
    for g in goals:
        metric = g.get("metric", "")
        meta = GOAL_METRICS.get(metric, {})
        key = meta.get("key", metric)
        higher_better = meta.get("higher_better", True)
        target = g.get("target", 0)

        if key == "_win_rate":
            wins = sum(1 for e in last10 if e.get("result") == "Sieg")
            current = round(wins / n * 100, 1)
        else:
            current = round(sum(e.get(key, 0) for e in last10) / n, 2)

        # Progress
        if higher_better:
            pct = min(100, max(0, current / max(target, 0.01) * 100))
            achieved = current >= target
        else:
            pct = min(100, max(0, target / max(current, 0.01) * 100))
            achieved = current <= target

        # Trend (last 10 values)
        if key == "_win_rate":
            trend = []
            for i, e in enumerate(reversed(last10)):
                w = sum(1 for x in last10[max(0, len(last10)-i-5):len(last10)-i] if x.get("result") == "Sieg")
                trend.append(round(w / min(5, i + 1) * 100, 1))
        else:
            trend = [e.get(key, 0) for e in reversed(last10)]

        result.append(dict(g, current=current, pct=round(pct, 1), achieved=achieved,
                           trend=trend, meta=meta))

    return result


def _build_personal_records(exports: list[dict]) -> dict:
    """Find personal bests across all exports."""
    if not exports:
        return {}

    best_rating = max(exports, key=lambda e: e.get("rating", 0))
    best_adr = max(exports, key=lambda e: e.get("adr", 0))
    best_kills = max(exports, key=lambda e: e.get("kills", 0))
    best_kd = max(exports, key=lambda e: e.get("kd", 0))
    best_hs = max(exports, key=lambda e: e.get("hs_pct", 0))
    best_kast = max(exports, key=lambda e: e.get("kast", 0))

    # Longest win streak
    max_streak = 0
    cur = 0
    for e in reversed(exports):
        if e.get("result") == "Sieg":
            cur += 1
            max_streak = max(max_streak, cur)
        else:
            cur = 0

    return {
        "rating": {"value": best_rating.get("rating", 0), "map": best_rating.get("map", "?"), "date": best_rating.get("date", "?")},
        "adr": {"value": best_adr.get("adr", 0), "map": best_adr.get("map", "?"), "date": best_adr.get("date", "?")},
        "kills": {"value": best_kills.get("kills", 0), "map": best_kills.get("map", "?"), "date": best_kills.get("date", "?")},
        "kd": {"value": best_kd.get("kd", 0), "map": best_kd.get("map", "?"), "date": best_kd.get("date", "?")},
        "hs_pct": {"value": best_hs.get("hs_pct", 0), "map": best_hs.get("map", "?"), "date": best_hs.get("date", "?")},
        "kast": {"value": best_kast.get("kast", 0), "map": best_kast.get("map", "?"), "date": best_kast.get("date", "?")},
        "win_streak": max_streak,
        "total_kills": sum(e.get("kills", 0) for e in exports),
        "total_matches": len(exports),
    }


def _build_habits(exports: list[dict]) -> list[dict]:
    """Track key habits over the last 20 matches with trend lines."""
    if len(exports) < 3:
        return []

    last20 = list(reversed(exports[:20]))  # oldest first for chart
    n = len(last20)

    habits = []
    habit_defs = [
        ("hs_pct", "Headshot%", "Anteil der Kills durch Kopftreffer", "%", True),
        ("adr", "ADR", "Durchschnittlicher Schaden pro Runde", "", True),
        ("kast", "KAST%", "Runden mit positivem Beitrag", "%", True),
        ("counter_strafe", "Counter-Strafe", "Anteil stehender Schuesse", "%", True),
        ("crosshair_placement", "Crosshair Placement", "Grad-Abweichung zum Gegner", "°", False),
        ("utility_per_round", "Utility/Runde", "Granaten pro Runde", "", True),
    ]

    for key, label, desc, unit, higher_better in habit_defs:
        values = [e.get(key, 0) for e in last20]
        if not any(v > 0 for v in values):
            continue

        avg_all = round(sum(values) / n, 2)
        avg_first = round(sum(values[:n//2]) / max(n//2, 1), 2)
        avg_second = round(sum(values[n//2:]) / max(n - n//2, 1), 2)

        if higher_better:
            diff = avg_second - avg_first
            improving = diff > 0
        else:
            diff = avg_first - avg_second
            improving = diff > 0

        habits.append({
            "key": key, "label": label, "desc": desc, "unit": unit,
            "data_points": values, "avg": avg_all,
            "avg_first": avg_first, "avg_second": avg_second,
            "diff": round(diff, 2), "improving": improving,
            "higher_better": higher_better,
            "labels": [f"{e.get('map', '?')} {e.get('date', '')[-5:]}" for e in last20],
        })

    return habits


def _build_sessions(exports: list[dict]) -> list[dict]:
    """Group exports by date into sessions, detect tilt and performance trends."""
    if not exports:
        return []

    # Group by date
    by_date: dict[str, list[dict]] = {}
    for e in exports:
        date = e.get("date", "?")[:10]  # YYYY-MM-DD
        by_date.setdefault(date, []).append(e)

    sessions = []
    for date in sorted(by_date.keys(), reverse=True):
        # Innerhalb der Session in Spielreihenfolge. _get_exports() liefert
        # neueste zuerst; ohne Umsortieren war die "erste Haelfte" die
        # spaetere, und "Tilt erkannt" und "Warmup-Effekt" waren vertauscht.
        matches = sorted(by_date[date],
                         key=lambda m: m.get("datetime", m.get("date", "")))
        n = len(matches)

        wins = sum(1 for m in matches if m.get("result") == "Sieg")
        losses = sum(1 for m in matches if m.get("result") == "Niederlage")
        draws = n - wins - losses
        win_rate = round(wins / n * 100, 1)

        avg_rating = round(sum(m.get("rating", 0) for m in matches) / n, 2)
        avg_kd = round(sum(m.get("kd", 0) for m in matches) / n, 2)
        avg_adr = round(sum(m.get("adr", 0) for m in matches) / n, 1)

        # Performance degradation: compare first half vs second half of session
        tilt = None
        if n >= 3:
            mid = n // 2
            first_half = matches[:mid] if mid > 0 else matches[:1]
            second_half = matches[mid:]
            first_rating = sum(m.get("rating", 0) for m in first_half) / len(first_half)
            second_rating = sum(m.get("rating", 0) for m in second_half) / len(second_half)
            rating_drop = first_rating - second_rating

            if rating_drop > 0.15 and second_rating < 0.9:
                tilt = {
                    "type": "tilt",
                    "label": "Tilt erkannt",
                    "desc": f"Rating fiel von {first_rating:.2f} auf {second_rating:.2f} im Verlauf der Session",
                    "drop": round(rating_drop, 2),
                }
            elif rating_drop > 0.1:
                tilt = {
                    "type": "fatigue",
                    "label": "Ermuedung",
                    "desc": f"Leistung sank leicht: {first_rating:.2f} -> {second_rating:.2f}",
                    "drop": round(rating_drop, 2),
                }
            elif rating_drop < -0.1:
                tilt = {
                    "type": "warmup",
                    "label": "Warmup-Effekt",
                    "desc": f"Leistung stieg: {first_rating:.2f} -> {second_rating:.2f}",
                    "drop": round(rating_drop, 2),
                }

        # Loss streak within session
        max_loss_streak = 0
        current_streak = 0
        for m in matches:
            if m.get("result") == "Niederlage":
                current_streak += 1
                max_loss_streak = max(max_loss_streak, current_streak)
            else:
                current_streak = 0

        # Match-by-match rating trend for sparkline
        ratings = [m.get("rating", 0) for m in matches]

        sessions.append({
            "date": date,
            "matches": n,
            "wins": wins,
            "losses": losses,
            "draws": draws,
            "win_rate": win_rate,
            "avg_rating": avg_rating,
            "avg_kd": avg_kd,
            "avg_adr": avg_adr,
            "tilt": tilt,
            "max_loss_streak": max_loss_streak,
            "ratings": ratings,
            "match_details": [{
                "map": m.get("map", "?"),
                "result": m.get("result", "?"),
                "score": m.get("score", "?"),
                "rating": m.get("rating", 0),
                "kd": m.get("kd", 0),
                "adr": m.get("adr", 0),
                "filename": m.get("filename", ""),
            } for m in matches],
        })

    return sessions
