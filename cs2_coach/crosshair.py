"""Crosshair-Teilen-Codes aus der Demo (``crosshair_code`` je Spieler) entschluesseln.

Zwei Formate (Layout nach akiver/csgo-sharecode, MIT; von Valve nicht dokumentiert):
- neu seit dem CS2-Update 09/2026: ``CS`` + 44 Zeichen -> 32 Bytes, Version 1, Pixelwerte bezogen auf ``screen_height``
- alt: ``CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx`` -> 18 Bytes, Version 1 (CS:GO-Einheiten) bzw. 3/4 (Pixel)
Beide: Basis 57 (Alphabet ohne I, g, l, 0, 1), erstes Zeichen = niedrigste Stelle, Byte 0 = Summe der uebrigen mod 256.
Ergebnis fuer den Player: ein dict in Pixeln bei ``screen_height`` - der Browser skaliert auf seine Bildhoehe.
Kaputte oder unbekannte Codes: None (der Player zeichnet dann das Standard-Fadenkreuz).
"""

from __future__ import annotations

import re

ALPHABET = "ABCDEFGHJKLMNOPQRSTUVWXYZabcdefhijkmnopqrstuvwxyz23456789"
_NEW = re.compile(rf"^CS([{ALPHABET}]{{44}})$")
_OLD = re.compile(rf"^CSGO((?:-?[{ALPHABET}]{{5}}){{5}})$")

# Stilnummern (cl_crosshairstyle im neuen Format): welche Form, ob die Luecke mit Bewegung/Schuss waechst
STYLES = {0: ("cross", True), 1: ("circle", True), 2: ("cross", True), 3: ("circle", False), 4: ("cross", False),
          5: ("cross", False), 6: ("dot", False), 7: ("quad", True), 8: ("square", False), 9: ("quad", False)}


def _bytes(chars: str, length: int) -> list[int] | None:
    n = 0
    for ch in reversed(chars):
        n = n * len(ALPHABET) + ALPHABET.index(ch)
    if n >= 1 << (8 * length):
        return None
    raw = n.to_bytes(length, "big")
    if raw[0] != sum(raw[1:]) % 256:
        return None
    return list(raw)


def _int16(lo: int, hi: int) -> int:
    v = lo | (hi << 8)
    return v - 0x10000 if v & 0x8000 else v


def _new_v1(b: list[int]) -> dict | None:
    height = b[2] | (b[3] << 8)
    if not height:
        return None
    bits = b[18] | (b[19] << 8) | (b[20] << 16) | (b[21] << 24)
    style = min(b[4] & 0x1F, 9)
    shape, dynamic = STYLES[style]
    return {"style": style, "shape": shape, "dynamic": dynamic,
            "dot": bool(b[4] & 0x40), "t": bool(b[4] & 0x80),
            "rgba": [b[5], b[6], b[7], b[8]], "outline_rgba": [b[9], b[10], b[11], b[12]],
            "outline": min(b[13] >> 6, 2), "thickness": min(b[13] & 0x3F, 32),
            "gap": max(-3840, min(3840, _int16(b[14], b[15]))), "length": b[16],
            "spread_limit": b[17], "split": bits & 0x7F, "screen_height": max(height, 240)}


def _old(b: list[int]) -> dict | None:
    v = b[1]
    if v == 1:
        # CS:GO-Einheiten (Zehntel); bezogen auf 480 Bildzeilen wie die alte Engine. Groesse/Gap sind Naeherungen.
        style = (b[13] & 0xF) >> 1
        to_i8 = lambda x: x - 256 if x > 127 else x  # noqa: E731
        thick = max(1, round(b[12] / 10))
        return {"style": style, "shape": "cross", "dynamic": style in (0, 1, 2, 3),
                "dot": bool((b[13] >> 4) & 1), "t": bool((b[13] >> 4) & 8),
                "rgba": [b[4], b[5], b[6], b[7] if (b[13] >> 4) & 4 else 255], "outline_rgba": [0, 0, 0, 255],
                "outline": 1 if b[10] & 8 else 0, "thickness": thick,
                "gap": round(to_i8(b[2]) / 10) + 2, "length": max(1, round(b[14] / 10)),
                "spread_limit": 0, "split": b[8] & 7, "screen_height": 480}
    if v in (3, 4):
        bits = b[10] | (b[11] << 8) | (b[12] << 16) | (b[13] << 24)
        style = min(b[2] & 0xF, 9)
        shape, dynamic = STYLES[style]
        return {"style": style, "shape": shape, "dynamic": dynamic,
                "dot": bool(b[2] & 0x40), "t": bool(b[2] & 0x80),
                "rgba": [b[3], b[4], b[5], b[6]], "outline_rgba": [0, 0, 0, 255],
                "outline": (1 if b[2] & 0x20 else 0) if v == 3 else min((b[13] >> 4) & 3, 2),
                "thickness": (bits >> 23) & 0x1F, "gap": b[7] - 256 if b[7] > 127 else b[7], "length": b[8],
                "spread_limit": b[9], "split": bits & 0x7F, "screen_height": max(b[14] | (b[15] << 8), 240)}
    return None


def decode(code) -> dict | None:
    """Teilen-Code -> Fadenkreuz-Einstellungen (Pixel bei ``screen_height``) oder None."""
    if not isinstance(code, str):
        return None
    code = code.strip()
    m = _NEW.match(code)
    if m:
        b = _bytes(m.group(1), 32)
        return _new_v1(b) if b and b[1] == 1 else None
    m = _OLD.match(code)
    if m:
        b = _bytes(m.group(1).replace("-", ""), 18)
        return _old(b) if b else None
    return None
