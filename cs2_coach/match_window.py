"""Nur das eigentliche Match aus einer Demo lesen.

FACEIT-Demos beginnen vor dem Match: ein leeres ``round_end`` bei Tick 1 und eine
Vorrunde (Messer/Aufwaermen), danach ``begin_new_match``. Ohne Schnitt zaehlten
diese als Runden (Cache 11:13 wurde zu 11:15) samt ihren Kills und Schaden.
Valve-Demos feuern ``begin_new_match`` vor der ersten Runde - dort aendert sich nichts.

``windowed(parser)`` gibt den Parser unveraendert zurueck, wenn es nichts zu
schneiden gibt; sonst einen Stellvertreter, der jede DataFrame-Rueckgabe mit
``tick``-Spalte auf ``tick >= Match-Start`` kuerzt.
"""

from __future__ import annotations


def _ticks(parser, event: str) -> list[int]:
    try:
        df = parser.parse_event(event)
    except Exception:  # noqa: BLE001 - nie gefeuerte Events wirft demoparser2 als Fehler
        return []
    if df is None or not len(df) or "tick" not in getattr(df, "columns", ()):
        return []
    return [int(t) for t in df["tick"].tolist()]


def match_start_tick(parser) -> int:
    """Tick des letzten ``begin_new_match`` mit Runden danach, sonst 0."""
    starts = _ticks(parser, "begin_new_match")
    if not starts:
        return 0
    start = max(starts)
    ends = _ticks(parser, "round_end")
    if not any(t < start for t in ends) or not any(t > start for t in ends):
        return 0
    return start


class MatchWindow:
    """Wie der umhuellte Parser, nur ohne alles vor ``start``."""

    def __init__(self, parser, start: int):
        self._p = parser
        self.match_start_tick = start

    def _cut(self, df):
        if df is not None and len(df) and "tick" in getattr(df, "columns", ()):
            return df[df["tick"] >= self.match_start_tick].reset_index(drop=True)
        return df

    def parse_event(self, *a, **kw):
        return self._cut(self._p.parse_event(*a, **kw))

    def parse_events(self, *a, **kw):
        return [(name, self._cut(df)) for name, df in self._p.parse_events(*a, **kw)]

    def parse_ticks(self, *a, **kw):
        return self._cut(self._p.parse_ticks(*a, **kw))

    def parse_grenades(self, *a, **kw):
        return self._cut(self._p.parse_grenades(*a, **kw))

    def __getattr__(self, name):
        return getattr(self._p, name)


def windowed(parser):
    start = match_start_tick(parser)
    return MatchWindow(parser, start) if start else parser
