"""Sprachanteil je Spieler aus der Demo.

Valve-Matchmaking-Demos enthalten keine Voice (docs/claude/metrics.md), FACEIT-Demos
schon: 2026-12-20 in 6 von 6 Demos, alle 10 Spieler. Gezaehlt werden Voice-Pakete
und Sekunden (ein Paket = 10 ms Opus, gemessen in voice_audio.py): eigener Anteil
am Team, Rang im Team, Pakete je Runde.

Clutch-Disziplin: steht einer allein gegen mindestens einen Gegner, sollen die Toten
seines Teams still sein (hoechstens kurze Info). Gemessen wird, wie lange sie ab dem
Moment, in dem er allein ist, bis Rundenende reden. Teams nach Roster (team_number),
nicht nach Seite - die Zugehoerigkeit bleibt ueber den Seitenwechsel gleich.
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter

PACKET_SECONDS = 0.01        # Opus, 10 ms je Paket (voice_audio.py)
CLUTCH_TALK_SECONDS = 1.0    # mehr als 1 s Rede in den Clutch eines Mates = reingeredet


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
        "own_seconds": round(own * PACKET_SECONDS, 1),
        "team_total": team_total,
        "own_share": round(own / team_total, 3) if team_total else None,
        "team_rank": 1 + sum(n > own for n in mates.values()),
        "own_by_round": by_round,
    }


def clutch_windows(deaths, team_by_player: dict[str, str], freeze_ticks: list[int],
                   round_ticks: list[int]) -> list[tuple[str, str, int, int]]:
    """[(team, clutcher, ab_tick, rundenende)] - erster Moment je Runde und Team, in dem
    genau einer lebt und der Gegner noch jemanden hat. ``deaths``: [(tick, opfer)] sortiert."""
    teams = {t for t in team_by_player.values() if t in ("2", "3", "T", "CT")}   # Roster oder Startseite
    out = []
    for i, end in enumerate(round_ticks):
        prev = round_ticks[i - 1] if i else -1
        j = bisect_left(freeze_ticks, prev + 1)
        start = freeze_ticks[j] if j < len(freeze_ticks) and freeze_ticks[j] <= end else prev + 1
        alive = {t: {s for s, tt in team_by_player.items() if tt == t} for t in teams}
        done: set[str] = set()
        for tick, sid in deaths:
            if tick < start or tick > end or team_by_player.get(sid) not in alive:
                continue
            alive[team_by_player[sid]].discard(sid)
            for team, members in alive.items():
                others = sum(len(m) for t, m in alive.items() if t != team)
                if team not in done and len(members) == 1 and others:
                    done.add(team)
                    out.append((team, next(iter(members)), tick, end))
    return out


def clutch_talk(packets, team_by_player, target_sid, windows) -> dict:
    """Wie lange du in Clutches deiner Mates redest - und sie in deine."""
    own_team = team_by_player.get(target_sid)
    mates_n = talked = own_n = 0
    own_talk = mates_talk = 0.0
    for team, clutcher, t0, t1 in windows:
        if team != own_team:
            continue
        secs: Counter = Counter()
        for p in packets:
            if t0 <= int(p["tick"]) <= t1:
                secs[str(p["steamid"])] += PACKET_SECONDS
        if clutcher == target_sid:
            own_n += 1
            mates_talk += sum(v for s, v in secs.items() if s != target_sid and team_by_player.get(s) == own_team)
        else:
            mates_n += 1
            own_talk += secs.get(target_sid, 0.0)
            talked += secs.get(target_sid, 0.0) > CLUTCH_TALK_SECONDS
    return {"mates_clutches": mates_n, "own_talked_in": talked, "own_talk_seconds": round(own_talk, 1),
            "own_clutches": own_n, "mates_talk_seconds": round(mates_talk, 1)}


def from_parser(parser, team_by_player, target_sid, round_ticks, freeze_ticks=(), kills_df=None) -> dict:
    try:
        packets = parser.parse_voice()
    except Exception:  # noqa: BLE001 - Voice ist Zusatz, nie Grund fuer einen Abbruch
        return {}
    # parse_voice liefert eine Liste, kein DataFrame: match_window schneidet sie nicht
    start = getattr(parser, "match_start_tick", 0)
    packets = [p for p in packets or [] if int(p["tick"]) >= start]
    out = summarize(packets, team_by_player, target_sid, round_ticks, start)
    if out and kills_df is not None and len(kills_df):
        deaths = sorted((int(t), str(s)) for t, s in zip(kills_df["tick"], kills_df["user_steamid"]))
        windows = clutch_windows(deaths, team_by_player, sorted(freeze_ticks), round_ticks)
        out["clutch"] = clutch_talk(packets, team_by_player, target_sid, windows)
    return out
