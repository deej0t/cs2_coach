

def test_overtime_first_half_keeps_second_half_side():
    """Gemessen 2026-11-08 (Anubis 16:14): T-Start, CT in Runde 13-27, T in 28-30."""
    from cs2_coach.parser import _own_side_for_round
    sides = [_own_side_for_round(i, "T") for i in range(36)]
    assert sides[:12] == ["T"] * 12 and sides[12:24] == ["CT"] * 12
    assert sides[24:27] == ["CT"] * 3 and sides[27:30] == ["T"] * 3


def test_next_overtime_keeps_side():
    """Gemessen 2026-12-20 (FACEIT Anubis 17:19, CT-Start): Wechsel nur zur OT-Halbzeit,
    nicht zu Beginn der naechsten Verlaengerung."""
    from cs2_coach.parser import _own_side_for_round
    sides = [_own_side_for_round(i, "CT") for i in range(42)]
    assert sides[24:27] == ["T"] * 3
    assert sides[27:33] == ["CT"] * 6
    assert sides[33:39] == ["T"] * 6
    assert sides[39:42] == ["CT"] * 3


def test_match_window_cuts_faceit_pre_match():
    """FACEIT: leeres round_end bei Tick 1 + Vorrunde vor begin_new_match fallen weg."""
    import pandas as pd
    from cs2_coach.match_window import MatchWindow, windowed

    events = {
        "begin_new_match": pd.DataFrame({"tick": [3835]}),
        "round_end": pd.DataFrame({"tick": [1, 3381, 9679, 13253], "winner": [None, "CT", "T", "T"]}),
        "player_death": pd.DataFrame({"tick": [2000, 3000, 9000]}),
    }

    class Fake:
        def parse_event(self, name, **kw):
            if name not in events:
                raise KeyError(name)
            return events[name].copy()

        def parse_events(self, names, **kw):
            return [(n, events[n].copy()) for n in names if n in events]

        def parse_header(self):
            return {"map_name": "de_anubis"}

    w = windowed(Fake())
    assert isinstance(w, MatchWindow) and w.match_start_tick == 3835
    assert w.parse_event("round_end")["tick"].tolist() == [9679, 13253]
    assert dict(w.parse_events(["player_death"]))["player_death"]["tick"].tolist() == [9000]
    assert w.parse_header()["map_name"] == "de_anubis"


def test_match_window_leaves_valve_demo_alone():
    """Valve: begin_new_match vor der ersten Runde -> Parser unveraendert."""
    import pandas as pd
    from cs2_coach.match_window import windowed

    class Fake:
        def parse_event(self, name, **kw):
            return {"begin_new_match": pd.DataFrame({"tick": [66]}),
                    "round_end": pd.DataFrame({"tick": [6479, 15448]})}[name]

    p = Fake()
    assert windowed(p) is p
