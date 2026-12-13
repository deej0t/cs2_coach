"""Crosshair-Codes aus der Demo (crosshair.py): echte Codes aus einem Dust2-Match (alle 10 Spieler gueltig)."""

from cs2_coach import crosshair


def test_new_format_real_codes():
    # Cyan, statisches Kreuz, Bildhoehe 960 (TALENT im Dust2-Match vom 14.11.)
    x = crosshair.decode("CSXkvRSisOjFdHyyQ8ZeUQwwnM9xm4KjhvDTvKcAZRLNnR")
    assert x["shape"] == "cross" and not x["dynamic"] and x["rgba"] == [0, 255, 255, 255]
    assert (x["thickness"], x["gap"], x["length"], x["outline"], x["screen_height"]) == (1, 1, 3, 0, 960)
    # Kreis-Stil mit Umrandung auf 2160 Zeilen (Lavundi)
    c = crosshair.decode("CSfFpiSiktyHFPvZPc3euyD2yHrdqpuJFvpGYA2Rxd5ZNP")
    assert c["shape"] == "circle" and c["outline"] == 1 and c["length"] == 16 and c["screen_height"] == 2160


def test_broken_codes_are_none():
    good = "CSWx9ZB5GRpXas28Ed4OXU6BUPENhHc8AR3zcwibQoOohD"
    assert crosshair.decode(good) is not None
    assert crosshair.decode(good[:-1] + "A") is None          # Tippfehler -> Pruefsumme falsch
    assert crosshair.decode(good[:-1]) is None                # zu kurz
    assert crosshair.decode("CSGO-xxxxx") is None
    assert crosshair.decode(None) is None and crosshair.decode(float("nan")) is None


def test_legacy_format_roundtrip():
    """Altes CSGO-xxxxx-Format, Version 1: selbst kodiert (Pruefsumme + Basis 57 wie im Spiel)."""
    raw = [0] * 18
    raw[1] = 1                       # Version
    raw[2] = (-2) & 0xFF             # gap -0.2
    raw[4:8] = [10, 200, 30, 255]    # Farbe
    raw[10] = 8                      # Umrandung an
    raw[12] = 10                     # Dicke 1.0
    raw[13] = (4 << 1)               # Stil 4 (statisch)
    raw[14] = 30                     # Laenge 3.0
    raw[0] = sum(raw[1:]) % 256
    n = int.from_bytes(bytes(raw), "big")
    chars = []
    for _ in range(25):
        n, r = divmod(n, len(crosshair.ALPHABET))
        chars.append(crosshair.ALPHABET[r])
    s = "".join(chars)
    code = "CSGO-" + "-".join(s[i:i + 5] for i in range(0, 25, 5))
    x = crosshair.decode(code)
    assert x["rgba"][:3] == [10, 200, 30] and x["outline"] == 1 and x["thickness"] == 1 and x["length"] == 3
    assert x["screen_height"] == 480
