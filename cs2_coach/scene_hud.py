"""Einblendungen einer 3D-Szene aus den Demo-Events: Bombe, Entschaerfen, Blendung, Killfeed-Symbole.

Geteilt von den Schluesselmomenten (web/moments_page.build_clip) und dem Runden-Replay
(round3d.build_round_scene) - beide zeigen denselben Player, nur ueber verschieden lange Zeitraeume.
Jede Funktion fuellt nur, was die Demo hergibt; fehlende Events lassen das Feld leer statt zu raten.
"""

from __future__ import annotations

TICKRATE = 64


def fill(p, players: list[dict], round_start: int, t0: int, t1: int, hud: dict) -> None:
    """Bombe (Legung, Ort, Ende), Entschaerf-Versuche und Blendungen im Fenster t0..t1 in ``hud``."""
    # Bombe dieser Runde: Zeitpunkt der Legung (Bombentimer 40 s) aus den Events
    try:
        bp = p.parse_event("bomb_planted")
        hud["bomb_tick"] = next((int(x) for x in sorted(bp["tick"]) if round_start <= int(x) <= t1), None) if len(bp) else None
        if hud["bomb_tick"] is not None:
            # Wo liegt sie? Position des Legers im Legetick; Ende bei Entschaerfen/Explosion
            row = bp[bp["tick"] == hud["bomb_tick"]].iloc[0]
            pos = p.parse_ticks(["X", "Y", "Z"], ticks=[hud["bomb_tick"]])
            pos = pos[pos["steamid"].astype(str) == str(row["user_steamid"])]
            if len(pos):
                hud["bomb_pos"] = [round(float(pos.iloc[0][k]), 1) for k in ("X", "Y", "Z")]
            ends = []
            for ev in ("bomb_defused", "bomb_exploded"):
                e = p.parse_event(ev)
                ends += [int(x) for x in e["tick"] if int(x) > hud["bomb_tick"]] if len(e) else []
            hud["bomb_end"] = min(ends) if ends else None
        # Entschaerfen: [Spieler-Index, Start, Ende] - ohne Clip dafuer zeigt der Player sonst die Schusshaltung
        hud["defuses"] = defuses(p, players, hud["bomb_tick"], t1)
    except Exception:  # noqa: BLE001 - ohne Bombentimer
        hud["bomb_tick"] = None
    # Geblendet: aus player_blind (Dauer je Spieler). Das Tick-Feld flash_duration bleibt nach
    # dem Abklingen stehen - das Bild war damit noch Sekunden spaeter weiss.
    try:
        bl = p.parse_event("player_blind")
        idx = {pl["steamid"]: i for i, pl in enumerate(players)}
        hud["blinds"] = [[idx[str(r["user_steamid"])], int(r["tick"]),
                          int(r["tick"]) + int(float(r["blind_duration"] or 0) * TICKRATE)]
                         for r in bl.to_dict("records")
                         if str(r["user_steamid"]) in idx and int(r["tick"]) <= t1
                         and int(r["tick"]) + float(r["blind_duration"] or 0) * TICKRATE >= t0] \
            if len(bl) else []
    except Exception:  # noqa: BLE001 - ohne Blendung
        hud["blinds"] = []


def flag_kills(p, kills: list[dict]) -> None:
    """Kopfschuss/Durchschuss/geblendet/Rauch/Noscope je Kill (das Replay kennt nur Taeter, Opfer, Waffe)."""
    try:
        pdf = p.parse_event("player_death")
        flags = {(int(r["tick"]), str(r["user_steamid"])): r for r in pdf.to_dict("records")}
        for k in kills or []:
            r = flags.get((int(k["tick"]), str(k["victim"])))
            if r:
                k["headshot"] = bool(r.get("headshot"))
                k["penetrated"] = bool(r.get("penetrated"))
                k["blind"] = bool(r.get("attackerblind"))
                k["smoke"] = bool(r.get("thrusmoke"))
                k["noscope"] = bool(r.get("noscope"))
                a = r.get("assister_steamid")
                # ohne Assist liefert demoparser NaN - nie als SteamID "nan" weitergeben
                k["assister"] = str(a) if isinstance(a, str) and a not in ("", "0", "nan") else ""
    except Exception:  # noqa: BLE001 - Killfeed ohne Zusatzsymbole
        pass


def defuses(p, players: list[dict], start: int, end: int) -> list[list[int]]:
    """Entschaerf-Versuche [Spieler, Start, Ende, Kit] aus bomb_begindefuse bis abort/defused (fehlende Events: leer)."""
    idx = {pl["steamid"]: i for i, pl in enumerate(players)}
    try:
        begin = p.parse_event("bomb_begindefuse").to_dict("records")
        stops = []
        # weapon_fire too: a shot always cancels the defuse, and abortdefuse is not always in the demo
        for ev in ("bomb_abortdefuse", "bomb_defused", "weapon_fire"):
            e = p.parse_event(ev)
            # a shot means the weapon came up ~0.4 s earlier - end the defuse there, not at the shot
            back = 24 if ev == "weapon_fire" else 0
            stops += [(int(r["tick"]), str(r.get("user_steamid")), back) for r in e.to_dict("records")] if len(e) else []
    except Exception:  # noqa: BLE001
        return []
    out = []
    for r in begin:
        t0, sid = int(r["tick"]), str(r.get("user_steamid"))
        if sid not in idx or t0 < start or t0 > end:
            continue
        t1 = min((max(t0 + 1, t - b) for t, s, b in stops if s == sid and t > t0),
                 default=t0 + (5 if r.get("haskit") else 10) * TICKRATE)
        out.append([idx[sid], t0, t1, int(bool(r.get("haskit")))])      # 4. Feld: mit Defuse-Kit
    return out
