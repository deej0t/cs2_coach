"""Kleine Helfer zum Lesen von Export-Feldern (Crosshair, Spray), von mehreren Seiten genutzt.

Aus web/app.py ausgelagert (reine Builder, die Routen bleiben in app.py).
"""

from __future__ import annotations




def _crosshair_value(cp: dict) -> float:
    """Typischen Winkelfehler lesen, Median bevorzugt.

    Der Median ist massgeblich, weil ein einzelner Ueberraschungs-Kill mit
    ueber 100 Grad Fehler das Mittel verzerrt. Aeltere Exports kennen nur
    avg_degrees.
    """
    if not cp:
        return 0.0
    v = cp.get("median_degrees")
    if v is None:
        v = cp.get("avg_degrees")
    return float(v or 0)


def _spray_count(spray_control: dict, kind: str) -> int:
    """Burst-/Spray-Treffer lesen, alte und neue Schluessel.

    Die Felder hiessen frueher burst_kills/spray_kills, zaehlen aber Treffer
    und keine Kills. Bestehende Exports tragen noch die alten Namen.
    """
    if not spray_control:
        return 0
    return int(spray_control.get(f"{kind}_hits")
               or spray_control.get(f"{kind}_kills") or 0)
