"""Sprachanteil je Spieler aus der Demo.

Valve-Matchmaking-Demos enthalten keine Voice (docs/claude/metrics.md), FACEIT-Demos
schon: 2026-12-20 in 6 von 6 Demos, alle 10 Spieler. Gezaehlt werden Voice-Pakete
(keine Sekunden - die Paketdauer ist nicht gemessen), also nur relativ vergleichen:
eigener Anteil am Team, Rang im Team, Pakete je Runde.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter


def summarize(packets, team_by_player: dict[str, str], target_sid: str,
              round_ticks: list[int], start_tick: int = 0) -> dict:
    counts = Counter(str(p["steamid"]) for p in packets if int(p["tick"]) >= start_tick)
    if not counts:
        return {}
    own_team = team_by_player.get(target_sid)
    mates = {sid: counts.get(sid, 0) for sid, t in team_by_player.items() if t == own_team}
    team_total = sum(mates.values())
    own = counts.get(target_sid, 0)
    by_round = [0] * len(round_ticks)
    for p in packets:
        t = int(p["tick"])
        if t >= start_tick and str(p["steamid"]) == target_sid and round_ticks:
            by_round[min(bisect_left(round_ticks, t), len(round_ticks) - 1)] += 1
    return {
        "packets": dict(counts.most_common()),
        "speakers": len(counts),
        "own": own,
        "team_total": team_total,
        "own_share": round(own / team_total, 3) if team_total else None,
        "team_rank": 1 + sum(n > own for n in mates.values()),
        "own_by_round": by_round,
    }


def from_parser(parser, team_by_player, target_sid, round_ticks) -> dict:
    try:
        packets = parser.parse_voice()
    except Exception:  # noqa: BLE001 - Voice ist Zusatz, nie Grund fuer einen Abbruch
        return {}
    # parse_voice liefert eine Liste, kein DataFrame: match_window schneidet sie nicht
    start = getattr(parser, "match_start_tick", 0)
    return summarize(packets or [], team_by_player, target_sid, round_ticks, start)
