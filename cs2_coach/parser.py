"""Demo-Parsing mit demoparser2 – extrahiert alle relevanten CS2-Metriken."""

from __future__ import annotations

import math
import os
from statistics import median
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from demoparser2 import DemoParser
from .match_window import windowed
from .voice import from_parser as voice_from_parser


@dataclass
class PlayerStats:
    name: str
    steam_id: str
    team: str
    kills: int = 0
    deaths: int = 0
    assists: int = 0
    headshots: int = 0
    damage: int = 0
    rounds_played: int = 0
    # Opening Duels
    opening_kills: int = 0
    opening_deaths: int = 0
    # Trade Kills
    trade_kills: int = 0
    # Waffen
    awp_kills: int = 0
    rifle_kills: int = 0
    pistol_kills: int = 0
    # Counter-Strafing (bullet_damage-basiert)
    shots_standing: int = 0  # ueber ALLE Schuesse (weapon_fire + Geschwindigkeit)
    shots_running: int = 0
    # Aufgeteilt (Schema 7): Gewehre/SMGs auf sichtbare Gegner = Leetify-Definition
    # (Ancient 21.11.: 93,5 % hier vs. 93 % Leetify, alle Schuesse 81,6 %), Pistolen extra.
    cs_rifle_seen_standing: int = 0
    cs_rifle_seen_shots: int = 0
    cs_pistol_standing: int = 0
    cs_pistol_shots: int = 0
    total_shots_hit: int = 0
    avg_inaccuracy_move: float = 0.0
    # Spray Control
    burst_hits: int = 0      # Treffer mit recoil_index <= 3 (NICHT Kills)
    spray_hits: int = 0      # Treffer mit recoil_index > 6
    avg_recoil_index: float = 0.0
    # Engagement Distance
    avg_fight_distance: float = 0.0
    close_range_kills: int = 0   # < 400 units
    mid_range_kills: int = 0     # 400-900
    long_range_kills: int = 0    # > 900
    # Utility
    flashes_thrown: int = 0
    smokes_thrown: int = 0
    he_thrown: int = 0
    molotovs_thrown: int = 0
    # Schaden durch HE und Feuer, auf die Rest-HP gedeckelt wie der ADR.
    # Erst damit laesst sich sagen, ob Granaten treffen oder nur fliegen.
    he_damage: int = 0
    fire_damage: int = 0
    flash_enemies_blinded: int = 0
    flash_teammates_blinded: int = 0
    flash_avg_enemy_duration: float = 0.0
    # Clutches
    clutch_wins: int = 0
    clutch_attempts: int = 0
    clutch_kills: int = 0
    # Kill Context
    kills_thru_smoke: int = 0
    kills_while_blind: int = 0
    kills_noscope: int = 0
    kills_penetrated: int = 0
    kills_airborne: int = 0
    # Bomb
    bomb_plants: int = 0
    bomb_defuses: int = 0
    # Rank
    rank_old: int = 0
    rank_new: int = 0
    rank_change: float = 0.0
    rank_wins: int = 0
    # KAST & Survival
    kast_rounds: int = 0          # Rounds with Kill/Assist/Survived/Traded
    rounds_survived: int = 0
    # Multi-Kills
    rounds_2k: int = 0
    rounds_3k: int = 0
    rounds_4k: int = 0
    rounds_5k: int = 0
    # CT/T Side Split
    ct_kills: int = 0
    ct_deaths: int = 0
    t_kills: int = 0
    t_deaths: int = 0
    # Accuracy
    shots_fired: int = 0
    # Death Timing
    deaths_early: int = 0         # first third of round
    deaths_mid: int = 0           # middle third
    deaths_late: int = 0          # final third
    # Crosshair Placement
    crosshair_placement_sum: float = 0.0   # sum of angular errors in degrees
    crosshair_placement_errors: list[float] = field(default_factory=list)
    crosshair_placement_kills: int = 0     # number of kills analyzed
    crosshair_placement_excellent: int = 0 # < 5°
    crosshair_placement_good: int = 0      # 5-15°
    crosshair_placement_average: int = 0   # 15-30°
    crosshair_placement_poor: int = 0      # > 30°
    # Winkelfehler in dem Moment, in dem ein Gegner neu in Sicht kommt
    first_sight_errors: list[float] = field(default_factory=list)

    @property
    def kd_ratio(self) -> float:
        return self.kills / max(self.deaths, 1)

    @property
    def adr(self) -> float:
        return self.damage / max(self.rounds_played, 1)

    @property
    def headshot_pct(self) -> float:
        return (self.headshots / max(self.kills, 1)) * 100

    @property
    def opening_duel_rating(self) -> str:
        total = self.opening_kills + self.opening_deaths
        if total == 0:
            return "Keine Daten"
        ratio = self.opening_kills / total
        if ratio >= 0.6:
            return "Stark"
        if ratio >= 0.45:
            return "Solide"
        return "Schwach"

    @property
    def counter_strafe_score(self) -> float:
        total = self.shots_standing + self.shots_running
        if total == 0:
            return 100.0
        return (self.shots_standing / total) * 100

    @property
    def counter_strafe_rifle_seen(self) -> float | None:
        """Wie Leetify: ohne Pistolen, nur Schuesse, waehrend ein Gegner sichtbar ist."""
        if not self.cs_rifle_seen_shots:
            return None
        return self.cs_rifle_seen_standing / self.cs_rifle_seen_shots * 100

    @property
    def counter_strafe_pistol(self) -> float | None:
        if not self.cs_pistol_shots:
            return None
        return self.cs_pistol_standing / self.cs_pistol_shots * 100

    @property
    def awp_rifle_split(self) -> str:
        total = self.awp_kills + self.rifle_kills
        if total == 0:
            return "Keine Daten"
        awp_pct = (self.awp_kills / total) * 100
        return f"AWP {awp_pct:.0f}% / Rifle {100 - awp_pct:.0f}%"

    @property
    def utility_per_round(self) -> float:
        total = self.flashes_thrown + self.smokes_thrown + self.he_thrown + self.molotovs_thrown
        return total / max(self.rounds_played, 1)

    @property
    def flash_effectiveness(self) -> str:
        total = self.flash_enemies_blinded + self.flash_teammates_blinded
        if total == 0:
            return "Keine Daten"
        enemy_pct = (self.flash_enemies_blinded / total) * 100
        return f"{enemy_pct:.0f}% Gegner / {100 - enemy_pct:.0f}% Team"

    @property
    def burst_spray_ratio(self) -> str:
        total = self.burst_hits + self.spray_hits
        if total == 0:
            return "Keine Daten"
        burst_pct = (self.burst_hits / total) * 100
        return f"Burst {burst_pct:.0f}% / Spray {100 - burst_pct:.0f}%"

    @property
    def clutch_rate(self) -> str:
        if self.clutch_attempts == 0:
            return "Keine Daten"
        pct = (self.clutch_wins / self.clutch_attempts) * 100
        return f"{self.clutch_wins}/{self.clutch_attempts} ({pct:.0f}%)"

    @property
    def kast_pct(self) -> float:
        return (self.kast_rounds / max(self.rounds_played, 1)) * 100

    @property
    def survival_rate(self) -> float:
        return (self.rounds_survived / max(self.rounds_played, 1)) * 100

    @property
    def accuracy(self) -> float:
        if self.shots_fired == 0:
            return 0.0
        return (self.total_shots_hit / self.shots_fired) * 100

    @property
    def multikill_str(self) -> str:
        parts = []
        if self.rounds_2k:
            parts.append(f"2k:{self.rounds_2k}")
        if self.rounds_3k:
            parts.append(f"3k:{self.rounds_3k}")
        if self.rounds_4k:
            parts.append(f"4k:{self.rounds_4k}")
        if self.rounds_5k:
            parts.append(f"5k:{self.rounds_5k}")
        return " ".join(parts) if parts else "Keine"

    @property
    def ct_t_split(self) -> str:
        return (
            f"CT {self.ct_kills}K/{self.ct_deaths}D | "
            f"T {self.t_kills}K/{self.t_deaths}D"
        )

    @property
    def crosshair_placement_avg(self) -> float:
        """Arithmetisches Mittel des Winkelfehlers - nur zur Information.

        Fuer Bewertungen ist crosshair_placement_median massgeblich: die
        Verteilung ist stark rechtsschief, ein einzelner Kill mit 110 Grad
        Fehler zog das Mittel von 5.8 auf 13.3 Grad.
        """
        if self.crosshair_placement_kills == 0:
            return 0.0
        return self.crosshair_placement_sum / self.crosshair_placement_kills

    @property
    def crosshair_placement_median(self) -> float:
        """Typischer Winkelfehler (Median) - Grundlage aller Bewertungen.

        Ein Gegner, der aus einer voellig anderen Richtung auftaucht, erzeugt
        Fehler von ueber 100 Grad. Das ist keine schlechte Vorausrichtung,
        sondern eine Ueberraschung, und darf das Urteil nicht bestimmen.
        Ueber sechs Demos gemessen urteilte das Mittel in vier Faellen
        "auffaellig", wo der Median "ok" sagte.
        """
        if not self.crosshair_placement_errors:
            return 0.0
        return median(self.crosshair_placement_errors)

    @property
    def first_sight_median(self) -> float:
        """Typischer Winkelfehler beim ersten Sehen eines Gegners (Median).

        Misst das Vorzielen *vor* dem Duell - anders als crosshair_placement,
        das 0,5 s vor dem Kill misst, also schon mitten im Nachziehen.
        Gemessen 2026-11-13 ueber 133 Matches: beim ersten Sehen 2,57 Grad
        in Siegen gegen 2,95 in Niederlagen (d = +0,36 [+0,02...+0,70],
        unentschieden), 0,5 s vor dem Kill 3,59 gegen 3,56 (d = -0,03).
        """
        if not self.first_sight_errors:
            return 0.0
        return median(self.first_sight_errors)

    @property
    def crosshair_placement_rating(self) -> str:
        avg = self.crosshair_placement_median
        if self.crosshair_placement_kills == 0:
            return "Keine Daten"
        if avg < 5:
            return "Exzellent"
        if avg < 15:
            return "Gut"
        if avg < 30:
            return "Durchschnittlich"
        return "Schwach"

    @property
    def crosshair_placement_str(self) -> str:
        if self.crosshair_placement_kills == 0:
            return "Keine Daten"
        avg = self.crosshair_placement_median
        return (
            f"{avg:.1f}° typ. ({self.crosshair_placement_excellent}× <5° | "
            f"{self.crosshair_placement_good}× 5-15° | "
            f"{self.crosshair_placement_average}× 15-30° | "
            f"{self.crosshair_placement_poor}× >30°)"
        )

    @property
    def death_timing_str(self) -> str:
        total = self.deaths_early + self.deaths_mid + self.deaths_late
        if total == 0:
            return "Keine Daten"
        return (
            f"Early {self.deaths_early} | "
            f"Mid {self.deaths_mid} | "
            f"Late {self.deaths_late}"
        )


@dataclass
class MatchResult:
    map_name: str
    score_team1: int
    score_team2: int
    player_stats: PlayerStats
    all_players: list[PlayerStats] = field(default_factory=list)
    kill_positions: list[dict] = field(default_factory=list)  # kill/death XY positions for map viz
    utility_positions: list[dict] = field(default_factory=list)  # grenade detonation XY positions
    duel_matrix: list[dict] = field(default_factory=list)  # per-opponent duel breakdown
    round_timeline: list[dict] = field(default_factory=list)  # per-round event log
    economy_performance: dict = field(default_factory=dict)  # eco/force/fullbuy stats
    demo_path: str = ""
    match_date: str = ""  # YYYY-MM-DD from .dem.info timestamp
    match_datetime: str = ""  # YYYY-MM-DD HH:MM
    source: str = "valve"  # "faceit" / "valve" / "other" (server_name im Header, Schema 8)
    voice: dict = field(default_factory=dict)  # Sprachanteil (voice.py), nur ausserhalb Valve-MM

    @property
    def result_str(self) -> str:
        if self.score_team1 > self.score_team2:
            return "Sieg"
        if self.score_team1 < self.score_team2:
            return "Niederlage"
        return "Unentschieden"

    @property
    def total_rounds(self) -> int:
        return self.score_team1 + self.score_team2

    @property
    def rating(self) -> float:
        return player_rating(self.player_stats)


def player_rating(s: "PlayerStats") -> float:
    """Eigene Formel (kein HLTV-Rating) - nur innerhalb einer Lobby vergleichbar."""
    impact = (s.kills * 1.0 + s.assists * 0.3) / max(s.rounds_played, 1)
    survival = 1 - (s.deaths / max(s.rounds_played, 1))
    adr_norm = min(s.adr / 100.0, 1.5)
    opening_bonus = (s.opening_kills - s.opening_deaths) * 0.05
    clutch_bonus = s.clutch_wins * 0.03
    util_bonus = min(s.utility_per_round * 0.02, 0.06)
    return round(
        0.28 * impact + 0.22 * survival + 0.32 * adr_norm
        + 0.08 + opening_bonus + clutch_bonus + util_bonus,
        2,
    )


# -- Konstanten --

TRADE_WINDOW_TICKS = 3 * 64  # ~3 Sekunden (Pro-Standard)
INACCURACY_MOVE_THRESHOLD = 0.005  # Engine-Wert ab dem Bewegung zählt

# Geschwindigkeit (units/s), ab der die Bewegungsungenauigkeit greift.
# In CS setzt sie bei etwa 34 Prozent der Maximalgeschwindigkeit ein. An 60
# Treffern mit bekanntem inaccuracy_move kalibriert: stehende Schuesse lagen
# bei bis zu 86 u/s, bewegte ab 75 u/s.
COUNTER_STRAFE_SPEED_THRESHOLD = 80.0

# Nur Schusswaffen zaehlen - Granaten und Messer sind keine Aim-Duelle.
_NON_GUN_WEAPONS = (
    "grenade", "molotov", "incgrenade", "flashbang", "smoke",
    "decoy", "knife", "bayonet", "taser", "karambit", "daggers",
)

AWP_WEAPONS = {"weapon_awp", "awp"}
RIFLE_WEAPONS = {
    "weapon_ak47", "ak47", "weapon_m4a1", "m4a1",
    "weapon_m4a1_silencer", "m4a1_silencer",
    "weapon_aug", "aug", "weapon_sg556", "sg556",
    "weapon_famas", "famas", "weapon_galilar", "galilar",
}
PISTOL_WEAPONS = {
    "weapon_glock", "glock", "weapon_usp_silencer", "usp_silencer",
    "weapon_p250", "p250", "weapon_fiveseven", "fiveseven",
    "weapon_tec9", "tec9", "weapon_deagle", "deagle",
    "weapon_cz75a", "cz75a", "weapon_elite", "elite",
    "weapon_revolver", "revolver",
}


def _get_event_df(parser: DemoParser, event_name: str):
    """Holt ein einzelnes Event als DataFrame."""
    results = parser.parse_events([event_name])
    if results and len(results) > 0:
        _, df = results[0]
        return df
    return None


def _get_enriched_event_df(parser: DemoParser, event_name: str, player_props: list[str]):
    """Holt ein Event mit per-Tick Spieler-Props (Position, Blickwinkel etc.)."""
    try:
        df = parser.parse_event(event_name, player=player_props)
        if df is not None and len(df) > 0:
            return df
    except Exception:
        pass
    return None


def _decode_varint(data: bytes, pos: int) -> tuple[int, int]:
    result = 0
    shift = 0
    while pos < len(data):
        b = data[pos]
        result |= (b & 0x7F) << shift
        pos += 1
        if not (b & 0x80):
            break
        shift += 7
    return result, pos


def _read_demo_timestamp(demo_path: Path) -> datetime:
    """Read match timestamp from .dem.info sidecar (protobuf field 2).

    Falls back to file modification time if the .info file is missing.
    """
    info_path = demo_path.with_suffix(demo_path.suffix + ".info")
    if info_path.exists():
        try:
            data = info_path.read_bytes()
            pos = 0
            # Skip field 1 (match ID)
            _tag, pos = _decode_varint(data, pos)
            _val, pos = _decode_varint(data, pos)
            # Field 2 = Unix timestamp
            _tag2, pos = _decode_varint(data, pos)
            timestamp, _pos = _decode_varint(data, pos)
            if 1_500_000_000 < timestamp < 2_000_000_000:
                return datetime.fromtimestamp(timestamp)
        except Exception:
            pass
    return datetime.fromtimestamp(os.path.getmtime(demo_path))


def parse_demo(demo_path: str, player_name: str = "", steam_id: str = "") -> MatchResult:
    path = Path(demo_path)
    if not path.exists():
        raise FileNotFoundError(f"Demo-Datei nicht gefunden: {demo_path}")

    # Match-Datum aus .dem.info (protobuf field 2 = Unix timestamp)
    match_dt = _read_demo_timestamp(path)
    match_date = match_dt.strftime("%Y-%m-%d")
    match_datetime = match_dt.strftime("%Y-%m-%d %H:%M")

    # FACEIT: Vorrunde vor begin_new_match abschneiden (match_window.py)
    parser = windowed(DemoParser(str(path)))
    header = parser.parse_header()
    map_name = header.get("map_name", "unknown")
    source = demo_source(header.get("server_name", ""))

    # Spieler-Info
    player_info = parser.parse_player_info()
    player_lookup: dict[str, PlayerStats] = {}
    target_steam_id = steam_id

    for _, row in player_info.iterrows():
        sid = str(row.get("steamid", ""))
        name = str(row.get("name", ""))
        team = str(row.get("team_number", ""))
        if sid:
            player_lookup[sid] = PlayerStats(name=name, steam_id=sid, team=team)
            if not target_steam_id and player_name and player_name.lower() in name.lower():
                target_steam_id = sid

    # Events parsen
    kills_df = _get_event_df(parser, "player_death")
    rounds_df = _get_event_df(parser, "round_end")
    hurt_df = _get_event_df(parser, "player_hurt")
    bullet_df = _get_event_df(parser, "bullet_damage")
    blind_df = _get_event_df(parser, "player_blind")
    rank_df = _get_event_df(parser, "rank_update")
    bomb_plant_df = _get_event_df(parser, "bomb_planted")
    bomb_defuse_df = _get_event_df(parser, "bomb_defused")
    round_freeze_df = _get_event_df(parser, "round_freeze_end")

    total_rounds = len(rounds_df) if rounds_df is not None else 0
    round_ticks = sorted(rounds_df["tick"].tolist()) if rounds_df is not None else []
    freeze_ticks = sorted(round_freeze_df["tick"].tolist()) if round_freeze_df is not None else []

    # Determine actual starting side per player from kill events
    _assign_starting_sides(parser, player_lookup, round_ticks)

    # Team-Zugehörigkeit
    team_by_player: dict[str, str] = {sid: s.team for sid, s in player_lookup.items()}

    # 1) Kills verarbeiten
    round_first_kill: dict[int, bool] = {}
    if kills_df is not None:
        _process_kills(kills_df, round_ticks, player_lookup, round_first_kill)

    # 2) Damage
    if hurt_df is not None:
        _process_damage(hurt_df, round_ticks, player_lookup)

    # 3) Counter-Strafing + Spray + Distance (bullet_damage)
    if bullet_df is not None and len(bullet_df):
        _process_bullet_damage(bullet_df, player_lookup)
    elif hurt_df is not None:
        _count_hits_from_hurt(hurt_df, player_lookup)   # FACEIT: kein bullet_damage
    _process_counter_strafe(parser, player_lookup)

    # 4) Utility-Usage
    _process_utility(parser, player_lookup)

    # 5) Flash-Effektivität
    if blind_df is not None:
        _process_flashes(blind_df, player_lookup, team_by_player, round_ticks)

    # 6) Clutches
    if kills_df is not None and rounds_df is not None:
        _process_clutches(kills_df, rounds_df, freeze_ticks, player_lookup, team_by_player)

    # 7) Bomb-Stats
    if bomb_plant_df is not None:
        for _, row in bomb_plant_df.iterrows():
            sid = str(row.get("user_steamid", ""))
            if sid in player_lookup:
                player_lookup[sid].bomb_plants += 1

    if bomb_defuse_df is not None:
        for _, row in bomb_defuse_df.iterrows():
            sid = str(row.get("user_steamid", ""))
            if sid in player_lookup:
                player_lookup[sid].bomb_defuses += 1

    # 8) Rank
    if rank_df is not None:
        for _, row in rank_df.iterrows():
            sid = str(row.get("user_steamid", ""))
            if sid in player_lookup:
                player_lookup[sid].rank_old = int(row.get("rank_old", 0))
                player_lookup[sid].rank_new = int(row.get("rank_new", 0))
                player_lookup[sid].rank_change = float(row.get("rank_change", 0))
                player_lookup[sid].rank_wins = int(row.get("num_wins", 0))

    # 9) Accuracy (shots fired)
    # Nur Schusswaffen: Granaten und Messer sind keine Zielschuesse und
    # blaehten den Nenner um rund zwoelf Prozent auf, was die Accuracy
    # durchgehend zu schlecht aussehen liess.
    shots_df = _get_event_df(parser, "weapon_fire")
    if shots_df is not None:
        if "weapon" in shots_df.columns:
            shots_df = shots_df[~shots_df["weapon"].astype(str).str.contains(
                "|".join(_NON_GUN_WEAPONS), case=False, na=False)]
        for _, row in shots_df.iterrows():
            sid = str(row.get("user_steamid", ""))
            if sid in player_lookup:
                player_lookup[sid].shots_fired += 1

    # 10) Crosshair Placement
    _process_crosshair_placement(parser, player_lookup)
    _process_first_sight(parser, player_lookup, freeze_ticks, round_ticks)

    # 10b) Kill Positions for 2D Map
    kill_positions = _extract_kill_positions(parser, player_lookup, round_ticks)
    utility_positions = _extract_utility_positions(parser, round_ticks, freeze_ticks)

    # 11) Per-Round-Analyse: KAST, Survival, Multi-Kills, CT/T-Split, Death-Timing
    if kills_df is not None and rounds_df is not None:
        _process_per_round(
            kills_df, rounds_df, freeze_ticks,
            player_lookup, team_by_player,
        )

    # Runden setzen
    for stats in player_lookup.values():
        stats.rounds_played = max(total_rounds, 1)

    # Zielspieler
    if not target_steam_id and player_lookup:
        target_steam_id = next(iter(player_lookup))

    target_stats = player_lookup.get(target_steam_id, PlayerStats(
        name=player_name or "Unknown", steam_id=target_steam_id or "", team="",
    ))
    if target_stats.rounds_played == 0:
        target_stats.rounds_played = max(total_rounds, 1)

    target_team = target_stats.team
    score_t1, score_t2 = _extract_scores(rounds_df, target_team)

    # 12) Duel Matrix
    duel_matrix = _build_duel_matrix(kills_df, round_ticks, player_lookup, target_steam_id)

    # 13) Round Timeline
    round_timeline = _build_round_timeline(
        kills_df, bomb_plant_df, bomb_defuse_df, rounds_df,
        freeze_ticks, round_ticks, player_lookup, target_steam_id, target_team,
    )

    # 14) Economy Performance
    round_buy: dict[int, str] = {}
    economy_performance = _process_economy(
        parser, kills_df, hurt_df, rounds_df,
        freeze_ticks, round_ticks, target_steam_id, target_team, player_lookup,
        round_buy=round_buy,
    )
    # Kaufart je Runde in die Timeline (Schema 6): Grundlage der Kennzahl
    # "fruehe Granate im Full Buy" (utility_analysis.early_utility)
    for entry in round_timeline:
        buy = round_buy.get(entry["round"] - 1)
        if buy:
            entry["buy"] = buy

    # Valve-MM nimmt keine Voice auf - den Durchlauf dort sparen
    voice = {} if source == "valve" else voice_from_parser(parser, team_by_player, target_steam_id, round_ticks,
                                                                freeze_ticks, kills_df)

    return MatchResult(
        map_name=_clean_map_name(map_name),
        score_team1=score_t1,
        score_team2=score_t2,
        player_stats=target_stats,
        all_players=list(player_lookup.values()),
        kill_positions=kill_positions,
        utility_positions=utility_positions,
        duel_matrix=duel_matrix,
        round_timeline=round_timeline,
        economy_performance=economy_performance,
        demo_path=demo_path,
        match_date=match_date,
        match_datetime=match_datetime,
        source=source,
        voice=voice,
    )


def demo_source(server_name: str) -> str:
    """Herkunft aus dem Servernamen: "FACEIT.com ..." bzw. "Valve Counter-Strike 2 ..."."""
    s = (server_name or "").lower()
    if "faceit" in s:
        return "faceit"
    if s.startswith("valve") or not s:
        return "valve"
    return "other"


# -- Starting Side Detection --

# In-game team_num values from kill events (NOT parse_player_info team_number)
_MAX_HEALTH = 100
_TICKRATE = 64

_INGAME_T = 2
_INGAME_CT = 3


def _assign_starting_sides(parser: DemoParser, player_lookup: dict[str, PlayerStats], round_ticks: list[int]):
    """Determine each player's starting side from kill event team_num data.

    parse_player_info().team_number is a roster grouping that does NOT correspond
    to T/CT. Instead, we use parse_event('player_death', player=['team_num'])
    which gives the actual in-game team_num (2=T, 3=CT) at the time of each kill.
    We look at first-half kills to determine starting side.
    """
    try:
        enriched_kills = parser.parse_event("player_death", player=["team_num"])
    except Exception:
        return

    if enriched_kills is None or len(enriched_kills) == 0:
        return

    # Half boundary tick: use round 12 end tick if available
    half_tick = round_ticks[_MR12_HALF - 1] if len(round_ticks) >= _MR12_HALF else float("inf")

    # Collect first-half team_num for each player (as attacker or victim)
    side_votes: dict[str, int] = {}  # steamid -> team_num seen in first half

    for _, row in enriched_kills.iterrows():
        tick = int(row.get("tick", 0))
        if tick > half_tick:
            break  # Only look at first half

        for role, col in [("attacker", "attacker_team_num"), ("victim", "user_team_num")]:
            sid_col = "attacker_steamid" if role == "attacker" else "user_steamid"
            sid = str(row.get(sid_col, ""))
            team_num = row.get(col)
            if sid in player_lookup and team_num is not None and not (isinstance(team_num, float) and math.isnan(team_num)):
                team_num = int(team_num)
                if team_num in (_INGAME_T, _INGAME_CT):
                    side_votes[sid] = team_num

    # Assign starting side
    for sid, team_num in side_votes.items():
        if sid in player_lookup:
            player_lookup[sid].team = "CT" if team_num == _INGAME_CT else "T"

    # Second pass: players without kills might share a side with assigned teammates
    # Use kill events to find teammates (same team_num in same round)
    assigned = {sid for sid in side_votes if sid in player_lookup}
    unassigned = {sid for sid in player_lookup if sid not in assigned}
    if unassigned:
        # Find co-occurrence: if two players have same team_num in same kill event
        for _, row in enriched_kills.iterrows():
            att_sid = str(row.get("attacker_steamid", ""))
            vic_sid = str(row.get("user_steamid", ""))
            att_team = row.get("attacker_team_num")
            vic_team = row.get("user_team_num")
            if att_sid in assigned and vic_sid in unassigned:
                if att_team is not None and vic_team is not None:
                    att_t = int(att_team) if not (isinstance(att_team, float) and math.isnan(att_team)) else None
                    vic_t = int(vic_team) if not (isinstance(vic_team, float) and math.isnan(vic_team)) else None
                    if att_t and vic_t:
                        # If victim is on same team as attacker -> same side, else opposite
                        if vic_t == att_t:
                            player_lookup[vic_sid].team = player_lookup[att_sid].team
                        else:
                            player_lookup[vic_sid].team = "T" if player_lookup[att_sid].team == "CT" else "CT"
                        unassigned.discard(vic_sid)
            elif vic_sid in assigned and att_sid in unassigned:
                if att_team is not None and vic_team is not None:
                    att_t = int(att_team) if not (isinstance(att_team, float) and math.isnan(att_team)) else None
                    vic_t = int(vic_team) if not (isinstance(vic_team, float) and math.isnan(vic_team)) else None
                    if att_t and vic_t:
                        if att_t == vic_t:
                            player_lookup[att_sid].team = player_lookup[vic_sid].team
                        else:
                            player_lookup[att_sid].team = "T" if player_lookup[vic_sid].team == "CT" else "CT"
                        unassigned.discard(att_sid)


# -- Kill-Processing --

def _process_damage(hurt_df, round_ticks, player_lookup):
    """Schaden aufsummieren, gedeckelt auf die Rest-HP des Opfers.

    player_hurt.dmg_health meldet den rohen Waffenschaden, nicht die
    tatsaechlich entfernte Gesundheit: ein toedlicher Treffer auf ein Opfer
    mit 20 HP kann dort als 108 oder (bei Explosionen) als 438 auftauchen.
    Ungedeckelt summiert ergab das einen um rund 30 Prozent zu hohen ADR.

    Deshalb werden die HP jedes Opfers je Runde mitgefuehrt und jeder
    Treffer auf den verbleibenden Wert begrenzt. Team- und Selbstschaden
    zaehlen nicht auf das eigene Konto.
    """
    hurt_df = hurt_df.sort_values("tick") if "tick" in hurt_df.columns else hurt_df

    health: dict[tuple[int, str], int] = {}  # (Runde, Opfer) -> aktuelle HP

    for _, dmg in hurt_df.iterrows():
        attacker_id = str(dmg.get("attacker_steamid", ""))
        victim_id = str(dmg.get("user_steamid", ""))
        raw = int(dmg.get("dmg_health", 0) or 0)
        if raw <= 0:
            continue

        key = (_tick_to_round(int(dmg.get("tick", 0)), round_ticks), victim_id)
        remaining = health.get(key, _MAX_HEALTH)
        actual = max(0, min(raw, remaining))
        health[key] = remaining - actual

        if actual == 0 or attacker_id not in player_lookup:
            continue
        # Selbstschaden (Fallschaden, eigene Granate) ist keine Leistung
        if attacker_id == victim_id:
            continue

        player_lookup[attacker_id].damage += actual
        weapon = str(dmg.get("weapon", "")).lower()
        # Fuer Granaten zaehlt nur Schaden am Gegner - eine HE in die eigenen
        # Leute ist kein guter Wurf. Gleiche Startseite heisst gleiches Team,
        # beide wechseln zur selben Zeit. Der ADR bleibt davon unberuehrt.
        a_side = player_lookup[attacker_id].team
        v_side = player_lookup[victim_id].team if victim_id in player_lookup else ""
        if a_side in ("T", "CT") and a_side == v_side:
            continue
        if weapon == "hegrenade":
            player_lookup[attacker_id].he_damage += actual
        elif weapon in ("inferno", "molotov", "incgrenade"):
            player_lookup[attacker_id].fire_damage += actual


def _process_kills(kills_df, round_ticks, player_lookup, round_first_kill):
    for _, kill in kills_df.iterrows():
        attacker_id = str(kill.get("attacker_steamid", ""))
        victim_id = str(kill.get("user_steamid", ""))
        weapon = str(kill.get("weapon", "")).lower()
        headshot = bool(kill.get("headshot", False))
        tick = int(kill.get("tick", 0))
        thru_smoke = bool(kill.get("thrusmoke", False))
        attacker_blind = bool(kill.get("attackerblind", False))
        noscope = bool(kill.get("noscope", False))
        penetrated = int(kill.get("penetrated", 0))
        attacker_air = bool(kill.get("attackerinair", False))

        round_num = _tick_to_round(tick, round_ticks)
        # Erster Tod der Runde: Killer UND Opfer zaehlen. Vorher markierte der
        # Killer die Runde zuerst, das Opfer bekam nie seinen Opening Death
        # (180 Valve-Exporte: 3695 Opening Kills, 124 Opening Deaths).
        opening = round_num not in round_first_kill
        round_first_kill[round_num] = True

        if attacker_id in player_lookup:
            stats = player_lookup[attacker_id]
            stats.kills += 1
            if headshot:
                stats.headshots += 1
            if weapon in AWP_WEAPONS:
                stats.awp_kills += 1
            elif weapon in RIFLE_WEAPONS:
                stats.rifle_kills += 1
            elif weapon in PISTOL_WEAPONS:
                stats.pistol_kills += 1
            # Kill Context
            if thru_smoke:
                stats.kills_thru_smoke += 1
            if attacker_blind:
                stats.kills_while_blind += 1
            if noscope:
                stats.kills_noscope += 1
            if penetrated > 0:
                stats.kills_penetrated += 1
            if attacker_air:
                stats.kills_airborne += 1

            if opening and attacker_id != victim_id:
                stats.opening_kills += 1

        if victim_id in player_lookup:
            player_lookup[victim_id].deaths += 1
            if opening:
                player_lookup[victim_id].opening_deaths += 1

    # Assists
    for _, kill in kills_df.iterrows():
        assister_id = str(kill.get("assister_steamid", ""))
        if assister_id and assister_id != "0" and assister_id in player_lookup:
            player_lookup[assister_id].assists += 1

    # Trade Kills
    _analyze_trades(kills_df, player_lookup)


# -- bullet_damage: Counter-Strafing, Spray, Distance --

def _process_counter_strafe(parser: DemoParser, player_lookup: dict[str, PlayerStats]):
    """Counter-Strafing ueber ALLE Schuesse bestimmen, nicht nur ueber Treffer.

    bullet_damage traegt zwar inaccuracy_move, feuert aber nur bei Treffern.
    Schuesse aus der Bewegung gehen ueberdurchschnittlich oft daneben und
    fehlen dort - in einer Stichprobe waren 81 Prozent aller Schuesse
    unsichtbar, und die Quote fiel dadurch bis zu 17 Punkte zu gut aus.

    weapon_fire kennt jeden Schuss, aber keine Bewegungsdaten. Die
    Geschwindigkeit wird deshalb aus dem Positionsdelta zum vorherigen Tick
    rekonstruiert und gegen COUNTER_STRAFE_SPEED_THRESHOLD geprueft.
    """
    shots_df = _get_event_df(parser, "weapon_fire")
    if shots_df is None or len(shots_df) == 0:
        return
    if "weapon" in shots_df.columns:
        mask = ~shots_df["weapon"].astype(str).str.contains(
            "|".join(_NON_GUN_WEAPONS), case=False, na=False)
        shots_df = shots_df[mask]
    if len(shots_df) == 0:
        return

    shots = []
    for _, row in shots_df.iterrows():
        sid = str(row.get("user_steamid", ""))
        if sid in player_lookup:
            shots.append((int(row.get("tick", 0)), sid, str(row.get("weapon", ""))))
    if not shots:
        return

    ticks = {t for t, _, _ in shots}
    try:
        tick_df = parser.parse_ticks(["X", "Y", "team_num", "is_alive", "approximate_spotted_by"],
                                     ticks=sorted(ticks | {t - 1 for t in ticks}))
    except Exception:
        return
    if tick_df is None or "X" not in tick_df.columns:
        return

    pos: dict[tuple[int, str], tuple] = {}
    # Sichtbar: ein lebender Gegner hat den Schuetzen in approximate_spotted_by (Radar)
    alive_by_tick: dict[int, list[tuple]] = {}
    for _, row in tick_df.iterrows():
        x, y = row.get("X"), row.get("Y")
        if x is None or y is None:
            continue
        tick, sid = int(row["tick"]), str(row.get("steamid", ""))
        pos[(tick, sid)] = (float(x), float(y))
        if tick in ticks and row.get("is_alive"):
            spotted = row.get("approximate_spotted_by")
            alive_by_tick.setdefault(tick, []).append(
                (sid, row.get("team_num"), {str(v) for v in spotted} if spotted is not None else set()))

    for tick, sid, weapon in shots:
        here = pos.get((tick, sid))
        before = pos.get((tick - 1, sid))
        if here is None or before is None:
            continue
        speed = math.dist(before, here) * _TICKRATE
        stats = player_lookup[sid]
        ok = speed <= COUNTER_STRAFE_SPEED_THRESHOLD
        if ok:
            stats.shots_standing += 1
        else:
            stats.shots_running += 1
        w = weapon.lower()
        if w in PISTOL_WEAPONS or w.removeprefix("weapon_") in ("hkp2000", "p2000"):
            stats.cs_pistol_shots += 1
            stats.cs_pistol_standing += ok
            continue
        rows = alive_by_tick.get(tick, [])
        team = next((t for s_, t, _ in rows if s_ == sid), None)
        if team is not None and any(t != team and sid in seen for s_, t, seen in rows if s_ != sid):
            stats.cs_rifle_seen_shots += 1
            stats.cs_rifle_seen_standing += ok


def _count_hits_from_hurt(hurt_df, player_lookup):
    """Treffer fuer die Accuracy, wenn die Demo kein ``bullet_damage`` hat (FACEIT).

    Gemessen 2026-12-20 an zwei Valve-Demos: Schusswaffen-Treffer aus
    ``player_hurt`` (ohne Eigenschaden) = ``bullet_damage``-Treffer, 411/411 und
    464/464, je Spieler exakt 1,00. Inaccuracy, Spray und Distanz bleiben leer.
    """
    pat = "|".join(_NON_GUN_WEAPONS + ("inferno", "world", "c4"))   # Feuer/Bombe nur in player_hurt
    df = hurt_df[hurt_df["attacker_steamid"].astype(str) != hurt_df["user_steamid"].astype(str)]
    if "weapon" in df.columns:
        df = df[~df["weapon"].astype(str).str.contains(pat, case=False, na=False)]
    for sid, n in df["attacker_steamid"].astype(str).value_counts().items():
        if sid in player_lookup:
            player_lookup[sid].total_shots_hit += int(n)


def _process_bullet_damage(bullet_df, player_lookup):
    inaccuracy_sums: dict[str, list[float]] = {}
    recoil_sums: dict[str, list[float]] = {}
    distance_sums: dict[str, list[float]] = {}

    for _, row in bullet_df.iterrows():
        attacker_id = str(row.get("attacker_steamid", ""))
        if attacker_id not in player_lookup:
            continue

        stats = player_lookup[attacker_id]
        inacc_move = float(row.get("inaccuracy_move", 0))
        recoil = float(row.get("recoil_index", 0))
        distance = float(row.get("distance", 0))

        stats.total_shots_hit += 1

        # Counter-Strafing wird NICHT hier bestimmt: bullet_damage feuert nur
        # bei Treffern, und Schuesse aus der Bewegung gehen ueberdurchschnittlich
        # oft daneben. Ueber Treffer gemessen faellt die Quote dadurch rund acht
        # Punkte zu gut aus. Siehe _process_counter_strafe().
        inaccuracy_sums.setdefault(attacker_id, []).append(inacc_move)

        # Spray Control
        recoil_sums.setdefault(attacker_id, []).append(recoil)
        if recoil <= 3.0:
            stats.burst_hits += 1
        elif recoil > 6.0:
            stats.spray_hits += 1

        # Distance
        distance_sums.setdefault(attacker_id, []).append(distance)
        if distance < 400:
            stats.close_range_kills += 1
        elif distance <= 900:
            stats.mid_range_kills += 1
        else:
            stats.long_range_kills += 1

    # Durchschnitte berechnen
    for sid, stats in player_lookup.items():
        if sid in inaccuracy_sums and inaccuracy_sums[sid]:
            stats.avg_inaccuracy_move = sum(inaccuracy_sums[sid]) / len(inaccuracy_sums[sid])
        if sid in recoil_sums and recoil_sums[sid]:
            stats.avg_recoil_index = sum(recoil_sums[sid]) / len(recoil_sums[sid])
        if sid in distance_sums and distance_sums[sid]:
            stats.avg_fight_distance = sum(distance_sums[sid]) / len(distance_sums[sid])


# -- Utility --

def _process_utility(parser, player_lookup):
    event_map = {
        "flashbang_detonate": "flashes_thrown",
        "smokegrenade_detonate": "smokes_thrown",
        "hegrenade_detonate": "he_thrown",
        "inferno_startburn": "molotovs_thrown",
    }
    for event_name, attr in event_map.items():
        df = _get_event_df(parser, event_name)
        if df is None:
            continue
        for _, row in df.iterrows():
            sid = str(row.get("user_steamid", ""))
            if sid in player_lookup:
                setattr(player_lookup[sid], attr, getattr(player_lookup[sid], attr) + 1)


# -- Flash-Effektivität --

def _process_flashes(blind_df, player_lookup, team_by_player, round_ticks):
    enemy_durations: dict[str, list[float]] = {}

    for _, row in blind_df.iterrows():
        attacker_id = str(row.get("attacker_steamid", ""))
        victim_id = str(row.get("user_steamid", ""))
        duration = float(row.get("blind_duration", 0))

        if attacker_id not in player_lookup:
            continue
        if victim_id == attacker_id:
            continue  # Self-flash ignorieren

        attacker_start = team_by_player.get(attacker_id, "")
        victim_start = team_by_player.get(victim_id, "")

        if attacker_start and victim_start:
            tick = int(row.get("tick", 0))
            round_idx = _tick_to_round(tick, round_ticks)
            attacker_side = _own_side_for_round(round_idx, attacker_start)
            victim_side = _own_side_for_round(round_idx, victim_start)

            if attacker_side != victim_side:
                player_lookup[attacker_id].flash_enemies_blinded += 1
                enemy_durations.setdefault(attacker_id, []).append(duration)
            else:
                player_lookup[attacker_id].flash_teammates_blinded += 1

    for sid, durations in enemy_durations.items():
        if durations:
            player_lookup[sid].flash_avg_enemy_duration = sum(durations) / len(durations)


# -- Clutch-Detection --

def _process_clutches(kills_df, rounds_df, freeze_ticks, player_lookup, team_by_player):
    round_ticks = sorted(rounds_df["tick"].tolist())
    kills_sorted = kills_df.sort_values("tick").reset_index(drop=True)

    # Runden-Grenzen: [(start_tick, end_tick), ...]
    round_ranges = []
    for i, end_tick in enumerate(round_ticks):
        start = freeze_ticks[i] if i < len(freeze_ticks) else (round_ticks[i - 1] if i > 0 else 0)
        round_ranges.append((start, end_tick))

    for round_idx, (start, end) in enumerate(round_ranges):
        round_kills = kills_sorted[
            (kills_sorted["tick"] >= start) & (kills_sorted["tick"] <= end)
        ].to_dict("records")

        if not round_kills:
            continue

        # Tracker: wer ist noch alive?
        alive: dict[str, set[str]] = {}
        for sid, stats in player_lookup.items():
            team = team_by_player.get(sid, "")
            alive.setdefault(team, set()).add(sid)

        alive_tracker = {t: set(players) for t, players in alive.items()}
        clutch_player = None
        clutch_started_at_kills = 0

        for kill in round_kills:
            victim_id = str(kill.get("user_steamid", ""))
            victim_team = team_by_player.get(victim_id, "")

            if victim_team in alive_tracker:
                alive_tracker[victim_team].discard(victim_id)

            # Check: Ist jemand allein in seinem Team?
            if clutch_player is None:
                for team, members in alive_tracker.items():
                    if len(members) == 1:
                        other_teams_alive = sum(
                            len(m) for t, m in alive_tracker.items() if t != team
                        )
                        if other_teams_alive >= 1:
                            clutch_player = next(iter(members))
                            clutch_started_at_kills = 0
                            if clutch_player in player_lookup:
                                player_lookup[clutch_player].clutch_attempts += 1
                            break

            if clutch_player:
                attacker_id = str(kill.get("attacker_steamid", ""))
                if attacker_id == clutch_player:
                    clutch_started_at_kills += 1

        # Runde gewonnen? Checke winner
        if clutch_player and clutch_player in player_lookup:
            if round_idx < len(rounds_df):
                winner = str(rounds_df.iloc[round_idx].get("winner", ""))
                player_team = team_by_player.get(clutch_player, "")
                if _is_own_round(round_idx, player_team, winner):
                    player_lookup[clutch_player].clutch_wins += 1
                    player_lookup[clutch_player].clutch_kills += clutch_started_at_kills


# -- Trade Kills --

def _analyze_trades(kills_df, player_lookup):
    kills_sorted = kills_df.sort_values("tick").reset_index(drop=True)
    kill_list = kills_sorted.to_dict("records")

    for i, kill in enumerate(kill_list):
        tick = int(kill.get("tick", 0))
        attacker_id = str(kill.get("attacker_steamid", ""))

        for j in range(i + 1, len(kill_list)):
            other = kill_list[j]
            other_tick = int(other.get("tick", 0))
            if other_tick - tick > TRADE_WINDOW_TICKS:
                break
            other_victim = str(other.get("user_steamid", ""))
            other_attacker = str(other.get("attacker_steamid", ""))
            if other_victim == attacker_id and other_attacker in player_lookup:
                player_lookup[other_attacker].trade_kills += 1
                break


# -- Helpers --

def _tick_to_round(tick: int, round_ticks: list[int]) -> int:
    for i, rt in enumerate(round_ticks):
        if tick <= rt:
            return i
    return len(round_ticks)


# CS2 MR12 constants
_MR12_HALF = 12
_OT_HALF = 3


def _own_side_for_round(round_idx: int, starting_side: str) -> str:
    """Return the side ("T"/"CT") the player is on for a given round.

    starting_side must be "T" or "CT" (the player's side in the first half).
    CS2 MR12: first 12 rounds on starting side, next 12 on swapped side.
    Overtime MR3: the first OT half stays on the second-half side, then
    swaps every 3 rounds. Measured 2026-11-08 (Anubis 16:14): the player was
    CT in rounds 13-27 and T in 28-30; the old "back to the starting side"
    rule flipped all six OT rounds and turned the win into a 14:16 loss.
    Sides only swap at each OT's halftime, never when the next OT starts.
    Measured 2026-12-20 (FACEIT Anubis 17:19, CT start): T 25-27, CT 28-33,
    T 34-36 - the old "every 3 rounds" swap flipped the whole second OT.
    """
    start_side = starting_side if starting_side in ("T", "CT") else "T"
    swap_side = "CT" if start_side == "T" else "T"

    if round_idx < _MR12_HALF:
        return start_side
    if round_idx < _MR12_HALF * 2:
        return swap_side
    # Overtime
    # OT halves: swap, start | start, swap | swap, start | ...
    ot_half = (round_idx - _MR12_HALF * 2) // _OT_HALF
    return swap_side if ((ot_half + 1) // 2) % 2 == 0 else start_side


def _is_own_round(round_idx: int, starting_side: str, winner: str) -> bool:
    """Check if the round winner matches the player's side for that round.

    starting_side: "T" or "CT" (player's first-half side).
    winner: "T" or "CT" from round_end event.
    """
    own_side = _own_side_for_round(round_idx, starting_side)
    return winner == own_side


def _extract_scores(rounds_df, target_team: str) -> tuple[int, int]:
    """Extract (own_score, enemy_score) with correct halftime handling."""
    if rounds_df is None or len(rounds_df) == 0:
        return 0, 0

    own_score = 0
    enemy_score = 0

    for i, (_, r) in enumerate(rounds_df.iterrows()):
        winner = str(r.get("winner", ""))
        if not winner or winner == "0":
            continue
        if _is_own_round(i, target_team, winner):
            own_score += 1
        else:
            enemy_score += 1

    return own_score, enemy_score


def _process_per_round(kills_df, rounds_df, freeze_ticks, player_lookup, team_by_player):
    """KAST%, Survival, Multi-Kills, CT/T-Split, Death-Timing pro Spieler."""
    round_ticks = sorted(rounds_df["tick"].tolist())
    kills_sorted = kills_df.sort_values("tick").reset_index(drop=True)
    n_rounds = min(len(freeze_ticks), len(round_ticks))

    for i in range(n_rounds):
        start = freeze_ticks[i]
        end = round_ticks[i]
        round_dur = max(end - start, 1)

        rk = kills_sorted[
            (kills_sorted["tick"] >= start) & (kills_sorted["tick"] <= end)
        ]

        # Per-player round stats
        kill_counts: dict[str, int] = {}
        died_this_round: set[str] = set()
        assisted_this_round: set[str] = set()
        traded_this_round: set[str] = set()

        kill_records = rk.to_dict("records")
        for kill in kill_records:
            attacker_id = str(kill.get("attacker_steamid", ""))
            victim_id = str(kill.get("user_steamid", ""))
            assister_id = str(kill.get("assister_steamid", ""))

            if attacker_id in player_lookup:
                kill_counts[attacker_id] = kill_counts.get(attacker_id, 0) + 1
            if victim_id in player_lookup:
                died_this_round.add(victim_id)
            if assister_id and assister_id != "0" and assister_id in player_lookup:
                assisted_this_round.add(assister_id)

        # Trade detection for KAST (simplified)
        for idx_k, kill in enumerate(kill_records):
            victim_id = str(kill.get("user_steamid", ""))
            kill_tick = int(kill.get("tick", 0))
            for j in range(idx_k + 1, len(kill_records)):
                other = kill_records[j]
                if int(other.get("tick", 0)) - kill_tick > TRADE_WINDOW_TICKS:
                    break
                if str(other.get("user_steamid", "")) == str(kill.get("attacker_steamid", "")):
                    traded_this_round.add(victim_id)
                    break

        for sid, stats in player_lookup.items():
            if sid not in team_by_player:
                continue

            k = kill_counts.get(sid, 0)
            died = sid in died_this_round
            assisted = sid in assisted_this_round
            was_traded = sid in traded_this_round

            # Survival
            if not died:
                stats.rounds_survived += 1

            # KAST
            if k > 0 or assisted or not died or was_traded:
                stats.kast_rounds += 1

            # Multi-kills
            if k == 2:
                stats.rounds_2k += 1
            elif k == 3:
                stats.rounds_3k += 1
            elif k == 4:
                stats.rounds_4k += 1
            elif k >= 5:
                stats.rounds_5k += 1

            # CT/T Side Split (handles halftime + overtime)
            is_ct = _own_side_for_round(i, stats.team) == "CT"

            if is_ct:
                stats.ct_kills += k
                if died:
                    stats.ct_deaths += 1
            else:
                stats.t_kills += k
                if died:
                    stats.t_deaths += 1

            # Death Timing
            if died:
                death_rows = rk[rk["user_steamid"] == sid]
                if len(death_rows) > 0:
                    death_tick = int(death_rows.iloc[0].get("tick", start))
                    elapsed_pct = (death_tick - start) / round_dur
                    if elapsed_pct < 0.33:
                        stats.deaths_early += 1
                    elif elapsed_pct < 0.66:
                        stats.deaths_mid += 1
                    else:
                        stats.deaths_late += 1


# -- Crosshair Placement --

# Weapons to exclude from crosshair placement analysis
_EXCLUDE_CP_WEAPONS = {
    "weapon_knife", "knife", "weapon_knife_t", "knife_t",
    "weapon_bayonet", "bayonet",
    "weapon_hegrenade", "hegrenade",
    "weapon_molotov", "molotov",
    "weapon_incgrenade", "incgrenade",
    "weapon_inferno", "inferno",
    "weapon_c4", "c4",
    "weapon_taser", "taser",
}


def _angular_error(
    att_x: float, att_y: float, att_z: float,
    att_yaw: float, att_pitch: float,
    vic_x: float, vic_y: float, vic_z: float,
) -> float:
    """Berechnet den Winkel in Grad zwischen Blickrichtung und Zielposition.

    Niedrigerer Wert = bessere Crosshair Placement.
    """
    dx = vic_x - att_x
    dy = vic_y - att_y
    dz = vic_z - att_z

    dist_2d = math.sqrt(dx * dx + dy * dy)
    if dist_2d < 1.0:
        return 0.0  # Basically on top of each other

    # Ideal angles to look directly at victim
    ideal_yaw = math.degrees(math.atan2(dy, dx))
    ideal_pitch = -math.degrees(math.atan2(dz, dist_2d))  # Source: negative = up

    # Yaw difference (handle wrap-around at ±180°)
    dyaw = att_yaw - ideal_yaw
    dyaw = (dyaw + 180) % 360 - 180

    # Pitch difference
    dpitch = att_pitch - ideal_pitch

    # Total angular error (spherical)
    return math.sqrt(dyaw * dyaw + dpitch * dpitch)


PRE_AIM_OFFSET_TICKS = 32  # ~0.5s before kill (64 ticks/s)


def _process_crosshair_placement(parser: DemoParser, player_lookup: dict[str, "PlayerStats"]):
    """Analysiert Crosshair Placement: Blickwinkel ~0.5s VOR dem Kill.

    Misst den Winkel zwischen der Pre-Aim-Position des Fadenkreuzes und
    der Gegner-Position. Niedriger = bessere Vorausrichtung.

    Bekannte Unschaerfe: der Blickwinkel stammt vom Pre-Aim-Tick, die
    Gegnerposition dagegen vom Kill-Tick. Bewegt sich der Gegner in diesen
    0.5 Sekunden (Median 28 units), faellt ein Teil dieser Bewegung als
    Zielfehler an. Auf das Mittel wirkt das mit rund 1.1 Grad, auf den
    Median - die massgebliche Kennzahl - nur mit 0.1 Grad.

    Gemessen wird von Fussposition zu Fussposition. Das ist korrekt: da
    beide Spieler denselben Augen-Offset haben, ist der Vektor identisch
    mit Auge-zu-Kopf, solange beide auf gleicher Hoehe stehen.
    """
    # 1) Get kills with victim positions at kill time
    df = _get_enriched_event_df(
        parser, "player_death",
        ["X", "Y", "Z", "pitch", "yaw"],
    )
    if df is None:
        return

    required_cols = {"attacker_steamid", "attacker_pitch", "attacker_yaw",
                     "user_X", "user_Y", "user_Z"}
    if not required_cols.issubset(set(df.columns)):
        return

    # 2) Collect kill info and pre-aim ticks
    kill_infos = []
    pre_aim_ticks = set()

    for _, row in df.iterrows():
        attacker_id = str(row.get("attacker_steamid", ""))
        if attacker_id not in player_lookup:
            continue

        weapon = str(row.get("weapon", "")).lower()
        if weapon in _EXCLUDE_CP_WEAPONS:
            continue
        if int(row.get("penetrated", 0)) > 0:
            continue

        tick = int(row.get("tick", 0))
        pre_tick = max(tick - PRE_AIM_OFFSET_TICKS, 0)

        try:
            vic_x = float(row["user_X"])
            vic_y = float(row["user_Y"])
            vic_z = float(row["user_Z"])
        except (ValueError, KeyError):
            continue

        kill_infos.append({
            "attacker_id": attacker_id,
            "tick": tick,
            "pre_tick": pre_tick,
            "vic_x": vic_x,
            "vic_y": vic_y,
            "vic_z": vic_z,
        })
        pre_aim_ticks.add(pre_tick)

    if not kill_infos:
        return

    # 3) Fetch attacker view angles at pre-aim ticks via parse_ticks
    try:
        tick_df = parser.parse_ticks(
            ["pitch", "yaw", "X", "Y", "Z"],
            ticks=sorted(pre_aim_ticks),
        )
    except Exception:
        return

    if tick_df is None or len(tick_df) == 0:
        return

    # Build lookup: (steamid, tick) -> (pitch, yaw, x, y, z)
    tick_lookup: dict[tuple[str, int], tuple[float, float, float, float, float]] = {}
    for _, trow in tick_df.iterrows():
        sid = str(trow.get("steamid", ""))
        t = int(trow.get("tick", 0))
        try:
            tick_lookup[(sid, t)] = (
                float(trow["pitch"]),
                float(trow["yaw"]),
                float(trow["X"]),
                float(trow["Y"]),
                float(trow["Z"]),
            )
        except (ValueError, KeyError):
            continue

    # 4) Compute angular error for each kill
    for ki in kill_infos:
        key = (ki["attacker_id"], ki["pre_tick"])
        if key not in tick_lookup:
            continue

        pre_pitch, pre_yaw, pre_x, pre_y, pre_z = tick_lookup[key]

        error = _angular_error(
            pre_x, pre_y, pre_z,
            pre_yaw, pre_pitch,
            ki["vic_x"], ki["vic_y"], ki["vic_z"],
        )

        if error > 180:
            continue

        stats = player_lookup[ki["attacker_id"]]
        stats.crosshair_placement_sum += error
        stats.crosshair_placement_errors.append(error)
        stats.crosshair_placement_kills += 1

        if error < 5:
            stats.crosshair_placement_excellent += 1
        elif error < 15:
            stats.crosshair_placement_good += 1
        elif error < 30:
            stats.crosshair_placement_average += 1
        else:
            stats.crosshair_placement_poor += 1


FIRST_SIGHT_STEP = 4          # Abtastung alle 4 Ticks = 16 Hz
FIRST_SIGHT_QUIET_TICKS = 32  # 0,5 s nicht gesehen -> erneutes Sehen zaehlt neu


def _live_sample_ticks(freeze_ticks: list[int], round_ticks: list[int], step: int) -> list[int]:
    """Abtast-Ticks von jedem Freeze-Ende bis zum folgenden Rundenende."""
    ticks: list[int] = []
    for start in freeze_ticks:
        end = next((r for r in round_ticks if r > start), None)
        if end is not None:
            ticks.extend(range(int(start), int(end), step))
    return ticks


def _process_first_sight(parser: DemoParser, player_lookup: dict[str, "PlayerStats"],
                         freeze_ticks: list[int], round_ticks: list[int]):
    """Winkelfehler in dem Moment, in dem ein Gegner neu in Sicht kommt.

    Sichtbarkeit = ``approximate_spotted_by`` des Gegners (Radar-
    Sichtbarkeit, dieselbe Grundlage wie die Spotted-Maske im Server-
    Training). Ein Sehen zaehlt neu, wenn derselbe Gegner zuvor 0,5 s nicht
    gesehen wurde; beide muessen leben. Gemessen wird Fuss zu Fuss mit
    ``_angular_error`` wie beim Crosshair Placement.

    Das Feld schlaegt leicht verzoegert an (im Training ~124 ms), der Wert
    liegt daher unter Leetifys "Crosshair Placement" (Leetify-Abgleich am
    12.11.: 2,3 statt 9,4 Grad). Verglichen wird nur mit sich selbst.
    """
    ticks = _live_sample_ticks(freeze_ticks, round_ticks, FIRST_SIGHT_STEP)
    if not ticks:
        return
    try:
        df = parser.parse_ticks(
            ["X", "Y", "Z", "pitch", "yaw", "team_num", "is_alive", "approximate_spotted_by"],
            ticks=ticks)
    except Exception:
        return
    if df is None or len(df) == 0 or "approximate_spotted_by" not in df.columns:
        return

    by_tick: dict[int, dict[str, tuple]] = {}
    for tick, sid, x, y, z, pitch, yaw, team, alive, spotted in zip(
            df["tick"], df["steamid"], df["X"], df["Y"], df["Z"], df["pitch"], df["yaw"],
            df["team_num"], df["is_alive"], df["approximate_spotted_by"]):
        by_tick.setdefault(int(tick), {})[str(sid)] = (x, y, z, pitch, yaw, team, alive, spotted)

    last_seen: dict[tuple[str, str], int] = {}
    for tick in sorted(by_tick):
        players = by_tick[tick]
        for enemy_sid, enemy in players.items():
            ex, ey, ez, _, _, eteam, ealive, spotted_by = enemy
            if eteam not in (2, 3) or spotted_by is None:
                continue
            for obs in spotted_by:
                obs_sid = str(obs)
                observer = players.get(obs_sid)
                if observer is None or observer[5] not in (2, 3) or observer[5] == eteam:
                    continue
                key = (obs_sid, enemy_sid)
                new = tick - last_seen.get(key, -10 ** 9) > FIRST_SIGHT_QUIET_TICKS
                last_seen[key] = tick
                stats = player_lookup.get(obs_sid)
                if not new or stats is None or not observer[6] or not ealive:
                    continue
                ox, oy, oz, opitch, oyaw = observer[:5]
                vals = (ox, oy, oz, opitch, oyaw, ex, ey, ez)
                if any(v is None or not math.isfinite(float(v)) for v in vals):
                    continue
                stats.first_sight_errors.append(
                    _angular_error(ox, oy, oz, oyaw, opitch, ex, ey, ez))


def _place(value) -> str:
    """Callout-Name oder "" (NaN, None und leere Namen gibt es bei Welt-Toden)."""
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return ""
    return str(value).strip()


def _extract_kill_positions(
    parser: DemoParser, player_lookup: dict[str, "PlayerStats"],
    round_ticks: list[int],
) -> list[dict]:
    """Extract attacker/victim XY positions for each kill (2D map visualization).

    Dazu der Callout beider Spieler (``last_place_name`` aus dem Nav-Mesh der
    Map, z.B. "Connector") - Grundlage fuer Duelle je Zone ueber alle
    Matches. Keine eigenen Kartenpolygone noetig.
    """
    df = _get_enriched_event_df(
        parser, "player_death",
        ["X", "Y", "Z", "last_place_name"],
    )
    if df is None:
        return []

    positions = []
    for _, row in df.iterrows():
        attacker_id = str(row.get("attacker_steamid", ""))
        victim_id = str(row.get("user_steamid", ""))

        try:
            att_x = float(row.get("attacker_X", 0))
            att_y = float(row.get("attacker_Y", 0))
            att_z = float(row.get("attacker_Z", 0))
            vic_x = float(row.get("user_X", 0))
            vic_y = float(row.get("user_Y", 0))
            vic_z = float(row.get("user_Z", 0))
        except (ValueError, TypeError):
            continue

        att_name = player_lookup[attacker_id].name if attacker_id in player_lookup else "?"
        vic_name = player_lookup[victim_id].name if victim_id in player_lookup else "?"
        tick = int(row.get("tick", 0))
        round_num = _tick_to_round(tick, round_ticks) + 1  # 1-based

        positions.append({
            "tick": tick,
            "attacker_id": attacker_id,
            "attacker_name": att_name,
            "victim_id": victim_id,
            "victim_name": vic_name,
            "attacker_x": att_x,
            "attacker_y": att_y,
            "attacker_z": att_z,
            "victim_x": vic_x,
            "victim_y": vic_y,
            "victim_z": vic_z,
            "weapon": str(row.get("weapon", "")),
            "headshot": bool(row.get("headshot", False)),
            "round": round_num,
            "attacker_place": _place(row.get("attacker_last_place_name")),
            "victim_place": _place(row.get("user_last_place_name")),
        })

    return positions


def _extract_utility_positions(
    parser: DemoParser, round_ticks: list[int],
    freeze_ticks: list[int] | None = None,
) -> list[dict]:
    """Detonationsorte der Granaten, mit Tick und Sekunden seit Rundenstart.

    Rundenstart ist das Ende der Freeze-Time. Der Zeitpunkt zeigt, ob
    Utility vor einem Gefecht vorbereitet oder erst spaet geworfen wird.
    """
    import bisect
    starts = sorted(freeze_ticks or [])
    event_map = {
        "flashbang_detonate": "flash",
        "smokegrenade_detonate": "smoke",
        "hegrenade_detonate": "he",
        "inferno_startburn": "molotov",
    }
    positions = []
    for event_name, util_type in event_map.items():
        result = parser.parse_events([event_name])
        if not result:
            continue
        _, df = result[0]
        for _, row in df.iterrows():
            try:
                x = float(row.get("x", 0))
                y = float(row.get("y", 0))
            except (ValueError, TypeError):
                continue
            tick = int(row.get("tick", 0))
            round_num = _tick_to_round(tick, round_ticks) + 1
            i = bisect.bisect_right(starts, tick) - 1
            seconds = round((tick - starts[i]) / _TICKRATE, 1) if i >= 0 else None
            positions.append({
                "type": util_type,
                "tick": tick,
                "seconds": seconds,
                "player_name": str(row.get("user_name", "?")),
                "player_id": str(row.get("user_steamid", "")),
                "x": x,
                "y": y,
                "round": round_num,
            })
    return positions


# -- Duel Matrix --

def _build_duel_matrix(
    kills_df, round_ticks: list[int], player_lookup: dict[str, PlayerStats], target_steam_id: str
) -> list[dict]:
    """Build per-opponent duel breakdown for the target player."""
    if kills_df is None or not target_steam_id:
        return []

    opponents: dict[str, dict] = {}  # opponent_steamid -> stats

    for _, kill in kills_df.iterrows():
        attacker_id = str(kill.get("attacker_steamid", ""))
        victim_id = str(kill.get("user_steamid", ""))
        weapon = str(kill.get("weapon", ""))
        headshot = bool(kill.get("headshot", False))

        if attacker_id == target_steam_id and victim_id in player_lookup:
            opp = opponents.setdefault(victim_id, {
                "name": player_lookup[victim_id].name, "steam_id": victim_id,
                "kills": 0, "deaths": 0, "hs_kills": 0, "hs_deaths": 0, "weapons_used": {},
            })
            opp["kills"] += 1
            if headshot:
                opp["hs_kills"] += 1
            opp["weapons_used"][weapon] = opp["weapons_used"].get(weapon, 0) + 1

        elif victim_id == target_steam_id and attacker_id in player_lookup:
            opp = opponents.setdefault(attacker_id, {
                "name": player_lookup[attacker_id].name, "steam_id": attacker_id,
                "kills": 0, "deaths": 0, "hs_kills": 0, "hs_deaths": 0, "weapons_used": {},
            })
            opp["deaths"] += 1
            if headshot:
                opp["hs_deaths"] += 1

    result = []
    for sid, data in opponents.items():
        k, d = data["kills"], data["deaths"]
        top_weapons = sorted(data["weapons_used"].items(), key=lambda x: -x[1])[:3]
        result.append({
            "name": data["name"],
            "steam_id": sid,
            "kills": k,
            "deaths": d,
            "kd": round(k / max(d, 1), 2),
            "hs_kills": data["hs_kills"],
            "hs_deaths": data["hs_deaths"],
            "top_weapons": [w[0] for w in top_weapons],
            "total_duels": k + d,
        })
    return sorted(result, key=lambda x: -x["total_duels"])


# -- Round Timeline --

def _build_round_timeline(
    kills_df, bomb_plant_df, bomb_defuse_df, rounds_df, freeze_ticks: list[int],
    round_ticks: list[int], player_lookup: dict[str, PlayerStats],
    target_steam_id: str, target_team: str,
) -> list[dict]:
    """Build per-round event timeline for the target player."""
    if kills_df is None or rounds_df is None:
        return []

    n_rounds = min(len(freeze_ticks), len(round_ticks))
    kills_sorted = kills_df.sort_values("tick").reset_index(drop=True)
    timeline = []

    for i in range(n_rounds):
        start = freeze_ticks[i]
        end = round_ticks[i]
        round_dur = max(end - start, 1)

        winner = str(rounds_df.iloc[i].get("winner", "")) if i < len(rounds_df) else ""
        won = _is_own_round(i, target_team, winner) if winner else False
        side = _own_side_for_round(i, target_team)

        rk = kills_sorted[(kills_sorted["tick"] >= start) & (kills_sorted["tick"] <= end)]

        events = []
        player_kills = 0
        player_died = False
        player_death_pct = None
        player_death_tick = None

        for _, kill in rk.iterrows():
            tick = int(kill.get("tick", start))
            elapsed_pct = round((tick - start) / round_dur * 100, 1)
            attacker_id = str(kill.get("attacker_steamid", ""))
            victim_id = str(kill.get("user_steamid", ""))
            weapon = str(kill.get("weapon", ""))
            headshot = bool(kill.get("headshot", False))

            if attacker_id == target_steam_id:
                events.append({
                    "type": "kill", "pct": elapsed_pct, "weapon": weapon,
                    "headshot": headshot, "target": player_lookup.get(victim_id, PlayerStats("?", "", "")).name,
                })
                player_kills += 1
            elif victim_id == target_steam_id:
                events.append({
                    "type": "death", "pct": elapsed_pct, "weapon": weapon,
                    "headshot": headshot, "killer": player_lookup.get(attacker_id, PlayerStats("?", "", "")).name,
                })
                player_died = True
                player_death_pct = elapsed_pct
                player_death_tick = tick

        # Bomb events
        if bomb_plant_df is not None:
            for _, bp in bomb_plant_df.iterrows():
                tick = int(bp.get("tick", 0))
                if start <= tick <= end:
                    planter_id = str(bp.get("user_steamid", ""))
                    is_self = planter_id == target_steam_id
                    events.append({
                        "type": "bomb_plant", "pct": round((tick - start) / round_dur * 100, 1),
                        "player": player_lookup.get(planter_id, PlayerStats("?", "", "")).name,
                        "is_self": is_self,
                    })

        if bomb_defuse_df is not None:
            for _, bd in bomb_defuse_df.iterrows():
                tick = int(bd.get("tick", 0))
                if start <= tick <= end:
                    defuser_id = str(bd.get("user_steamid", ""))
                    is_self = defuser_id == target_steam_id
                    events.append({
                        "type": "bomb_defuse", "pct": round((tick - start) / round_dur * 100, 1),
                        "player": player_lookup.get(defuser_id, PlayerStats("?", "", "")).name,
                        "is_self": is_self,
                    })

        events.sort(key=lambda e: e["pct"])

        timeline.append({
            "round": i + 1,
            "side": side,
            "won": won,
            "events": events,
            "player_kills": player_kills,
            "player_died": player_died,
            "died_early": player_death_pct is not None and player_death_pct < 33,
            # Sekunde des eigenen Todes ab Freeze-Ende (Schema 6), gleiche Uhr
            # wie "s" an den Granaten
            "death_s": (round((player_death_tick - start) / _TICKRATE, 1)
                        if player_death_tick is not None else None),
        })

    return timeline


# -- Economy Performance --

_ECO_THRESHOLD = 1500
_FORCE_THRESHOLD = 3700


def _process_economy(
    parser: DemoParser, kills_df, hurt_df, rounds_df,
    freeze_ticks: list[int], round_ticks: list[int],
    target_steam_id: str, target_team: str,
    player_lookup: dict[str, PlayerStats],
    round_buy: dict[int, str] | None = None,
) -> dict:
    """Classify rounds by economy and compute per-category performance.

    ``round_buy`` wird, falls uebergeben, mit Rundenindex -> Kategorie gefuellt.
    """
    if not target_steam_id or rounds_df is None or not freeze_ticks:
        return {}

    n_rounds = min(len(freeze_ticks), len(round_ticks))

    # Get equipment value at freeze-end ticks
    try:
        tick_data = parser.parse_ticks(["current_equip_value"], ticks=freeze_ticks[:n_rounds])
    except Exception:
        return {}

    if tick_data is None or len(tick_data) == 0:
        return {}

    # Build per-round equip value for target player
    player_equip = {}
    for _, row in tick_data.iterrows():
        sid = str(row.get("steamid", ""))
        if sid != target_steam_id:
            continue
        tick = int(row.get("tick", 0))
        raw = row.get("current_equip_value", 0)
        if raw is None or raw != raw:
            # NaN: Spieler in diesem Tick nicht im Spiel (Reconnect) - die Demo
            # match730_003848861317981012387 brach daran jeden Sync ab (5.11.)
            continue
        val = int(raw)
        # Map tick to round index
        for ri, ft in enumerate(freeze_ticks[:n_rounds]):
            if tick == ft:
                player_equip[ri] = val
                break

    if not player_equip:
        return {}

    # Classify each round
    categories = {"pistol": [], "eco": [], "force": [], "fullbuy": []}
    for ri in range(n_rounds):
        equip = player_equip.get(ri, 0)
        is_pistol = (ri == 0) or (ri == _MR12_HALF)
        if is_pistol:
            cat = "pistol"
        elif equip < _ECO_THRESHOLD:
            cat = "eco"
        elif equip < _FORCE_THRESHOLD:
            cat = "force"
        else:
            cat = "fullbuy"
        categories[cat].append(ri)
        if round_buy is not None:
            round_buy[ri] = cat

    # Compute per-category stats
    kills_sorted = kills_df.sort_values("tick").reset_index(drop=True) if kills_df is not None else None
    result = {}

    for cat, round_indices in categories.items():
        if not round_indices:
            continue

        total_kills = 0
        total_deaths = 0
        total_damage = 0
        rounds_won = 0

        for ri in round_indices:
            if ri >= n_rounds:
                continue
            start = freeze_ticks[ri]
            end = round_ticks[ri]

            # Round win
            winner = str(rounds_df.iloc[ri].get("winner", "")) if ri < len(rounds_df) else ""
            if winner and _is_own_round(ri, target_team, winner):
                rounds_won += 1

            # Kills/deaths
            if kills_sorted is not None:
                rk = kills_sorted[(kills_sorted["tick"] >= start) & (kills_sorted["tick"] <= end)]
                for _, kill in rk.iterrows():
                    if str(kill.get("attacker_steamid", "")) == target_steam_id:
                        total_kills += 1
                    if str(kill.get("user_steamid", "")) == target_steam_id:
                        total_deaths += 1

            # Damage
            if hurt_df is not None:
                rd = hurt_df[(hurt_df["tick"] >= start) & (hurt_df["tick"] <= end)]
                for _, dmg in rd.iterrows():
                    if str(dmg.get("attacker_steamid", "")) == target_steam_id:
                        total_damage += int(dmg.get("dmg_health", 0))

        n = len(round_indices)
        result[cat] = {
            "rounds": n,
            "kills": total_kills,
            "deaths": total_deaths,
            "kd": round(total_kills / max(total_deaths, 1), 2),
            "adr": round(total_damage / max(n, 1), 1),
            "win_rate": round(rounds_won / max(n, 1) * 100, 1),
            "rounds_won": rounds_won,
        }

    return result


def _clean_map_name(raw: str) -> str:
    name = raw.replace("de_", "").replace("cs_", "")
    return name.capitalize()
