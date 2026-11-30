"""2D-Runden-Replay: Spielerpositionen, Utility und Zeitachse je Runde.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations

from ..maps import MAP_RADAR_DATA, game_to_radar


# Bilder je Sekunde im Replay. 8 ist fluessig genug fuer taktisches
# Nachvollziehen und haelt die Datenmenge klein.
REPLAY_FPS = 8
_CS2_TICKRATE = 64


# In-Game team_num aus den Tickdaten (wie in parser.py)
_INGAME_T = 2
_INGAME_CT = 3


# Detonations-Events je Granatentyp, mit dem passenden Ende-Event.
# Flash und HE wirken schlagartig und haben keines - dort wird eine kurze
# Anzeigedauer gesetzt, damit sie im Replay ueberhaupt sichtbar sind.
_UTIL_EVENTS = {
    "smoke":   ("smokegrenade_detonate", "smokegrenade_expired", 18.0, 144.0),
    "molotov": ("inferno_startburn", "inferno_expire", 7.0, 150.0),
    # Flash und HE wirken schlagartig. Bei 8 Bildern pro Sekunde waeren
    # 0.4s nur drei Frames und damit leicht zu uebersehen - sie bleiben
    # daher etwas laenger als Markierung stehen.
    "flash":   ("flashbang_detonate", None, 1.2, 60.0),
    "he":      ("hegrenade_detonate", None, 1.2, 80.0),
}


def _round_utility(parser, start: int, end: int, map_key: str,
                   sides: dict, target_id: str) -> list[dict]:
    """Granaten einer Runde mit Wirkzeitraum und Radius.

    Die Ende-Events tragen dieselbe entityid wie die Zuendung, aber Steam
    verwendet die Kennungen im Match wieder. Zugeordnet wird deshalb das
    naechste Ende NACH der Zuendung, und zusaetzlich am Rundenende
    abgeschnitten - sonst entstehen Wirkzeiten von vielen Minuten.

    Die Radien sind Naeherungen: der tatsaechliche Wirkbereich haengt an
    der Geometrie und laesst sich aus den Events nicht ablesen.
    """
    from collections import defaultdict

    scale = MAP_RADAR_DATA.get(map_key, {}).get("scale", 5.0)
    out = []

    for util_type, (start_ev, end_ev, default_s, radius_u) in _UTIL_EVENTS.items():
        try:
            starts = parser.parse_event(start_ev)
        except Exception:
            continue
        if starts is None or len(starts) == 0:
            continue

        ends = defaultdict(list)
        if end_ev:
            try:
                edf = parser.parse_event(end_ev)
                for _, r in edf.iterrows():
                    ends[int(r.get("entityid", -1))].append(int(r.get("tick", 0)))
                for k in ends:
                    ends[k].sort()
            except Exception:
                pass

        for _, r in starts.iterrows():
            tick = int(r.get("tick", 0))
            if not (start <= tick <= end):
                continue
            pos = game_to_radar(float(r.get("x", 0)), float(r.get("y", 0)), map_key)
            if not pos:
                continue

            later = [e for e in ends.get(int(r.get("entityid", -1)), []) if e > tick]
            end_tick = later[0] if later else tick + int(default_s * _CS2_TICKRATE)
            end_tick = min(end_tick, end)

            sid = str(r.get("user_steamid", ""))
            own = sides.get(target_id)
            side = sides.get(sid)
            if side is None or own is None:
                team = "unknown"
            elif sid == target_id:
                team = "self"
            else:
                team = "mate" if side == own else "enemy"

            out.append({
                "type": util_type,
                "t": tick,
                "end": end_tick,
                "x": round(pos[0], 1),
                "y": round(pos[1], 1),
                "r": round(radius_u / scale, 1),
                "team": team,
            })

    out.sort(key=lambda u: u["t"])
    return out


def _replay_player(sid: str, names: dict, sides: dict, target_id: str) -> dict:
    """Ein Spieler fuer das Replay, inklusive Team-Zuordnung.

    Mitspieler und Gegner werden ueber team_num zum Rundenzeitpunkt
    unterschieden. Ohne das waren im Replay beide Teams gleich eingefaerbt
    und die Darstellung damit nutzlos.
    """
    own_side = sides.get(target_id)
    side = sides.get(sid)
    is_target = sid == target_id
    if side is None or own_side is None:
        team = "unknown"
    elif is_target:
        team = "self"
    else:
        team = "mate" if side == own_side else "enemy"
    return {
        "steamid": sid,
        "name": names.get(sid, "?"),
        "is_target": is_target,
        "side": {_INGAME_T: "T", _INGAME_CT: "CT"}.get(side, ""),
        "team": team,
    }


def build_round_replay(demo_path: str, round_num: int, target_id: str = "",
                       map_key: str = "") -> dict:
    """Positionen aller Spieler fuer eine einzelne Runde.

    Wird bei Bedarf aus der Demo gelesen statt im Export gespeichert: eine
    Runde kostet rund 0.3 Sekunden, waehrend alle Runden aller Matches den
    Export um ein Vielfaches aufblaehen wuerden.

    Kein Video - eine Rekonstruktion auf der Radar-Karte. Fuer das
    Nachvollziehen einer Situation ist das oft brauchbarer, weil sich alle
    zehn Spieler gleichzeitig verfolgen lassen.
    """
    from ..demo_cache import cached_parser as DemoParser   # Events je Demo nur einmal lesen
    from ..key_moments import safe_angle as _km_angle

    parser = DemoParser(demo_path)
    ends = sorted(parser.parse_event("round_end")["tick"].tolist())
    try:
        freezes = sorted(parser.parse_event("round_freeze_end")["tick"].tolist())
    except Exception:
        freezes = []

    idx = round_num - 1
    if idx < 0 or idx >= len(ends):
        return {"error": "Runde nicht gefunden"}

    end = int(ends[idx])
    start = int(freezes[idx]) if idx < len(freezes) else (
        int(ends[idx - 1]) if idx > 0 else max(end - 120 * _CS2_TICKRATE, 0))
    if start >= end:
        return {"error": "Ungueltiger Rundenbereich"}

    step = max(_CS2_TICKRATE // REPLAY_FPS, 1)
    ticks = list(range(start, end, step))
    try:
        # team_num kommt aus denselben Ticks und kostet daher nichts extra.
        # 2 = T, 3 = CT zum jeweiligen Zeitpunkt - damit ist der
        # Seitenwechsel zur Halbzeit automatisch beruecksichtigt und es
        # braucht keine eigene Seitenzuordnung.
        df = parser.parse_ticks(["X", "Y", "health", "team_num", "yaw"], ticks=ticks)
    except Exception as e:
        return {"error": f"Tickdaten nicht lesbar: {e}"}

    names = {}
    try:
        info = parser.parse_player_info()
        names = {str(r["steamid"]): str(r["name"]) for _, r in info.iterrows()}
    except Exception:
        pass

    # Frames als Liste je Zeitpunkt, Spieler ueber einen Index referenziert -
    # das haelt die Antwort deutlich kleiner als wiederholte SteamIDs.
    players: list[str] = []
    pidx: dict[str, int] = {}
    frames: dict[int, list] = {}
    sides: dict[str, int] = {}   # steamid -> team_num innerhalb der Runde
    for _, row in df.iterrows():
        sid = str(row.get("steamid", ""))
        if sid not in pidx:
            pidx[sid] = len(players)
            players.append(sid)
        tn = row.get("team_num")
        if sid not in sides and tn is not None:
            try:
                tn = int(tn)
            except (TypeError, ValueError):
                tn = 0
            if tn in (_INGAME_T, _INGAME_CT):
                sides[sid] = tn
        x, y = row.get("X"), row.get("Y")
        if x is None or y is None:
            continue
        # Umrechnung auf Radarkoordinaten hier statt im Browser - so gibt
        # es die Transformation nur an einer Stelle.
        pos = game_to_radar(float(x), float(y), map_key) if map_key else None
        if pos is None:
            continue
        frames.setdefault(int(row["tick"]), []).append([
            pidx[sid], round(pos[0], 1), round(pos[1], 1),
            int(row.get("health") or 0), _km_angle(row.get("yaw")),  # Sichtkegel
        ])

    kills = []
    try:
        kdf = parser.parse_event("player_death")
        for _, r in kdf.iterrows():
            t = int(r.get("tick", 0))
            if start <= t <= end:
                kills.append({
                    "tick": t,
                    "attacker": str(r.get("attacker_steamid", "")),
                    "victim": str(r.get("user_steamid", "")),
                    "weapon": str(r.get("weapon", "")),
                })
    except Exception:
        pass

    utility = _round_utility(parser, start, end, map_key, sides, str(target_id))         if map_key else []

    return {
        "round": round_num,
        "utility": utility,
        "start_tick": start,
        "end_tick": end,
        "fps": REPLAY_FPS,
        "duration_s": round((end - start) / _CS2_TICKRATE, 1),
        "players": [_replay_player(sid, names, sides, str(target_id))
                    for sid in players],
        "frames": [{"t": t, "p": frames[t]} for t in sorted(frames)],
        "kills": kills,
    }
