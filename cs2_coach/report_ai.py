"""KI-Nachbesprechung pro Match: was war in DIESEM Match anders als sonst?

Der Coach-Report (coach.py) ist aus Textbausteinen gebaut und wiederholt sich
("es kommen zu oft die selben Saetze", 6.11.). Hier schreibt die KI (Gemini,
sonst Ollama) 4-6 Saetze - aber nur aus Fakten: die Befunde dieses Matches
(findings.evaluate) neben dem eigenen Median der 10 Matches davor, dazu die
Trainingsziele. Wie beim Briefing wird ein Text verworfen, der Zahlen ohne
Grundlage enthaelt oder zu lang ist; dann bleibt es beim Bausteine-Report.

Erzeugt im Hintergrund nach jedem Sync (die KI braucht Sekunden bis Minuten,
bei 503 mit Wiederholung), gespeichert in report_ai/<export>.txt neben der
Config; die Match-Seite zeigt ihn, sobald er da ist.
"""

from __future__ import annotations

import json
from pathlib import Path
from statistics import median
from types import SimpleNamespace

DIR = "report_ai"
LOOKBACK = 10
MAX_LEN = 900
PER_SYNC = 5  # so viele neue Matches pro Sync (jede Anfrage kostet bis zu 2,5 min bei 503)
OUTCOME = {"adr", "kd", "kast", "survival"}  # steigen mit dem Rundengewinn
LOWER_BETTER = {"crosshair_placement"}

SYSTEM = """Du bist der persoenliche CS2-Coach eines Spielers und schreibst die Nachbesprechung zu EINEM Match.

- Deutsch, per du, direkt wie ein Trainer im Gespraech. 4 bis 6 Saetze, hoechstens 700 Zeichen. Kein Markdown, keine Aufzaehlung.
- Nur was in den FAKTEN steht. Jede Zahl, die du nennst, muss genau so in den FAKTEN stehen - immer als Ziffern, nie ausgeschrieben. Erfinde keine Spielstaende oder Rundennummern.
- Vergleiche mit SEINEM Normalwert (Median der Matches davor), nicht mit Profis: was war in diesem Match anders als sonst - besser und schlechter?
- K/D, ADR, KAST und Survival steigen einfach mit gewonnenen Runden. Erklaere damit nicht das Ergebnis, nenne sie hoechstens als Folge.
- Schliesse mit dem FOKUS FUERS NAECHSTE MATCH aus den Fakten - genau diesem, mit seinem Tipp in eigenen Worten.
- "Besser als sonst" und "Schlechter als sonst" stehen in den Fakten. Lobe nichts, was dort als schlechter steht, und umgekehrt.
- Keine Floskeln ("Kopf hoch", "weiter so", "insgesamt", "konzentriere dich voll"). Beginne nicht mit dem Ergebnis, der Map oder "Dein".
- Nutze den Rundenverlauf (Serien, Seiten, fruehe Tode, Opening-Duelle), damit man merkt, dass es um GENAU dieses Match geht.
- Klingt nicht wie die FRUEHEREN NACHBESPRECHUNGEN: andere Satzanfaenge, anderer Aufbau, andere Schwerpunkte.
- Steht eine MISSION in den Fakten, sage in genau einem Satz, ob er sie in diesem Match erfuellt hat - mit den Zahlen aus den Fakten.
- Stehen TEUERSTE TODE in den Fakten, nenne den teuersten in genau einem Satz mit Runde, Lage und Punkten - als Szene zum Anschauen, nicht als Fehlerurteil (ein teurer Tod kann richtig gewesen sein)."""


def _fmt(v: float) -> str:
    return f"{v:.2f}" if abs(v) < 10 else f"{v:.1f}"


def _timeline(data: dict) -> list[str]:
    """Rundenverlauf in Worten: Seiten, laengste Serien, fruehe Tode, Mehrfach-Kills."""
    rounds = data.get("round_timeline") or []
    if not rounds:
        return []
    out = []
    for side in ("CT", "T"):
        rs = [r for r in rounds if r.get("side") == side]
        if rs:
            out.append(f"Als {side}: {sum(1 for r in rs if r.get('won'))} von {len(rs)} Runden gewonnen.")
    best = worst = cur = 0
    last = None
    for r in rounds:
        won = bool(r.get("won"))
        cur = cur + 1 if won == last else 1
        last = won
        if won:
            best = max(best, cur)
        else:
            worst = max(worst, cur)
    out.append(f"Laengste Siegesserie {best}, laengste Niederlagenserie {worst} Runden.")
    early = sum(1 for r in rounds if r.get("died_early"))
    multi = sum(1 for r in rounds if (r.get("player_kills") or 0) >= 3)
    out.append(f"Frueh gestorben in {early} Runden, 3+ Kills in {multi} Runden.")
    return out


MISSION_ADVICE = "Im Full Buy in den ersten 35 Sekunden eine Granate werfen."


def mission(data: dict, goal) -> dict | None:
    """Stand der Mission (training._early_goal) in diesem Match.

    Seit 13.11. ist die fruehe Granate im Full Buy das Trainingsziel - die
    Nachbesprechung sprach aber ueber Crosshair und Utility pro Runde und
    widersprach damit der Startseite. None ohne Mission.
    """
    if goal is None:
        return None
    from .training import MIN_EARLY_ROUNDS
    from .utility_analysis import early_utility
    counts = early_utility(data)
    out = {"label": goal.label, "target": round(goal.target), "k": None, "n": None, "met": None}
    if counts and counts[1] >= MIN_EARLY_ROUNDS:
        k, n = counts
        out.update(k=k, n=n, pct=round(100 * k / n), met=100 * k / n >= goal.target)
    return out


def _mission_line(m: dict) -> str:
    head = f"MISSION (sein Trainingsziel, Ziel aus seinen Siegen {m['target']} %): {m['label']}"
    if m["met"] is None:
        return head + " - in diesem Match zu wenige Full-Buy-Runden, nicht gezaehlt."
    return (head + f" - in diesem Match in {m['k']} von {m['n']} Full-Buy-Runden ({m['pct']} %): "
            + ("erfuellt." if m["met"] else "nicht erfuellt."))


def choose_focus(worse: list, m: dict | None):
    """Fokus fuers naechste Match: die verfehlte Mission vor dem groessten Rueckschritt."""
    if m and m["met"] is False:
        return SimpleNamespace(key="early_util", label=m["label"], advice=MISSION_ADVICE)
    return focus_of(worse)


def facts(data: dict, history: list[dict], goals: list[str], mission_state: dict | None = None,
          moments: list[dict] | None = None, calls: list[dict] | None = None) -> str:
    """Faktenblock fuer die KI. history = Exporte VOR diesem Match, aelteste zuerst.

    ``moments``: die teuersten eigenen Tode (costly_moments.for_match).
    """
    from .findings import evaluate
    m = data.get("match") or {}
    lines = [f"Match: {m.get('map', '?')}, {m.get('result', '?')} {m.get('score_own', '?')}:{m.get('score_enemy', '?')}, "
             f"{m.get('total_rounds', '?')} Runden."]
    past: dict[str, list[float]] = {}
    for h in history[-LOOKBACK:]:
        for f in evaluate(h.get("player") or {}):
            past.setdefault(f.key, []).append(f.value)
    sev = {"ok": "im gruenen Bereich", "warning": "auffaellig", "critical": "deutlich schwach"}
    better, worse = [], []  # (relative Abweichung, Finding)
    for f in evaluate(data.get("player") or {}):
        ref = past.get(f.key) or []
        base = f" (dein Median der letzten {len(ref)}: {_fmt(median(ref))}{f.unit})" if len(ref) >= 3 else ""
        if len(ref) >= 3 and f.key not in OUTCOME and median(ref):
            rel = (f.value - median(ref)) / abs(median(ref)) * (-1 if f.key in LOWER_BETTER else 1)
            if abs(rel) >= 0.05:
                (better if rel > 0 else worse).append((abs(rel), f))
        note = " [haengt am Rundengewinn]" if f.key in OUTCOME else ""
        lines.append(f"- {f.label}: {_fmt(f.value)}{f.unit}{base}, {sev.get(f.severity, f.severity)}{note}."
                     + (f" Tipp: {f.advice}" if f.is_issue and f.key not in OUTCOME else ""))
    p = data.get("player") or {}
    if "opening_kills" in p:
        lines.append(f"Opening-Duelle: {p.get('opening_kills', 0)} gewonnen, {p.get('opening_deaths', 0)} verloren; "
                     f"Trade-Kills {p.get('trade_kills', 0)}.")
    lines += _timeline(data)
    if better:
        lines.append("Besser als sonst: " + ", ".join(f.label for _, f in sorted(better, key=lambda x: -x[0])) + ".")
    if worse:
        lines.append("Schlechter als sonst: " + ", ".join(f.label for _, f in sorted(worse, key=lambda x: -x[0])) + ".")
    if mission_state:
        lines.append(_mission_line(mission_state))
    if moments:
        from .costly_moments import facts_line
        lines.append(facts_line(moments))
    lines += _comms_lines(data.get("voice") or {}, calls)
    # Fokus legt der Coach fest, nicht die KI: verfehlte Mission, sonst groesster Rueckschritt,
    # sonst das erste Trainingsziel
    focus = choose_focus(worse, mission_state)
    if focus is not None:
        lines.append(f"FOKUS FUERS NAECHSTE MATCH: {focus.label} - {focus.advice}")
    elif goals:
        lines.append(f"FOKUS FUERS NAECHSTE MATCH: {goals[0]}")
    if goals:
        lines.append("Trainingsziele (belegt aus seinen Matches): " + "; ".join(goals) + ".")
    return "\n".join(lines)


MAX_CALLS = 40


def _comms_lines(voice: dict, calls: list[dict] | None) -> list[str]:
    """Comms aus der Sprachaufnahme (voice.py) und die eigenen Calls (voice_transcript.py)."""
    from .voice import PACKET_SECONDS
    if (voice.get("team_total") or 0) * PACKET_SECONDS < 30:     # Aufnahme aus
        return []
    out = [f"Comms: {voice.get('own_seconds', 0)} s gesprochen, "
           f"{round((voice.get('own_share') or 0) * 100)} % der Team-Sprechzeit."]
    c = voice.get("clutch") or {}
    if c.get("mates_clutches"):
        out.append(f"Clutch-Disziplin: in {c.get('own_talked_in', 0)} von {c['mates_clutches']} Clutches "
                   f"seiner Mates mehr als 1 s geredet ({c.get('own_talk_seconds', 0)} s).")
    if calls:
        out.append("Seine Calls (automatisch abgeschrieben, Hoerfehler moeglich; bewerte kurz Info-Gehalt "
                   "wie Position/Anzahl/HP und Timing, keine Zitate von Beleidigungen):")
        by_round: dict[int, list[str]] = {}
        for c in calls:
            by_round.setdefault(c["round"], []).append(c["text"])
        out += [f"  R{r}: {' '.join(t)}" for r, t in list(by_round.items())[:MAX_CALLS]]
    return out


def instruction(previous: list[str]) -> str:
    """Fruehere Texte gehen in die Anweisung, nicht in die Fakten - ihre Zahlen gehoeren zu
    anderen Matches und duerfen die Zahlenpruefung nicht bestehen."""
    text = "Schreibe die Nachbesprechung zu diesem Match."
    if previous:
        text += ("\n\nFRUEHERE NACHBESPRECHUNGEN (andere Matches - nicht so klingen, keine Zahlen daraus):\n"
                 + "\n---\n".join(previous))
    return text


def focus_of(worse: list) -> object | None:
    """Fokus = groesster Rueckschritt gegenueber dem eigenen Median (ohne rundenabhaengige Werte)."""
    return max(worse, key=lambda x: x[0])[1] if worse else None


def worse_of(data: dict, history: list[dict]) -> list:
    from .findings import evaluate
    past: dict[str, list[float]] = {}
    for h in history[-LOOKBACK:]:
        for f in evaluate(h.get("player") or {}):
            past.setdefault(f.key, []).append(f.value)
    out = []
    for f in evaluate(data.get("player") or {}):
        ref = past.get(f.key) or []
        if len(ref) >= 3 and f.key not in OUTCOME and median(ref):
            rel = (f.value - median(ref)) / abs(median(ref)) * (-1 if f.key in LOWER_BETTER else 1)
            if rel <= -0.05:
                out.append((-rel, f))
    return out


FOCUS_FILE = "focus.json"


def load_focus(config_path: Path) -> dict:
    """Fokus aus dem neuesten Match: {export, map, key, label, advice} - fuer Training und Briefing."""
    try:
        return json.loads((Path(config_path).parent / DIR / FOCUS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _notify(cfg: dict, config_path: Path, data: dict, text: str, focus, log,
            moments: list[dict] | None = None) -> None:
    """Nachbesprechung aufs Handy: Discord (briefing_webhook/discord_webhook) und Telegram."""
    m = data.get("match") or {}
    head = f"**Nachbesprechung {m.get('map', '')} {m.get('score_own', '')}:{m.get('score_enemy', '')}** ({m.get('date', '')})"
    task = ""
    if focus is not None:
        bsp = "de_" + str(m.get("map", "")).lower()
        short = bsp.removeprefix("de_")
        task = (f"\n\nHausaufgabe: {focus.label} - auf dem Server `!granaten {short}`."
                if focus.key in ("utility", "early_util") else
                f"\n\nHausaufgabe: {focus.label} - auf dem Server `!training {short}` "
                "(deine verlorenen Duelle aus diesem Match kommen zuerst).")
    scene = ""
    if moments:
        from .costly_moments import notify_line
        scene = "\n\n" + notify_line(moments)
    _send_text(cfg, config_path, f"{head}\n{text}{task}{scene}", log)


def _send_text(cfg: dict, config_path: Path, msg: str, log) -> None:
    """Text an Discord (briefing_webhook/discord_webhook) und Telegram - Fehler nur ins Log."""
    hook = cfg.get("briefing_webhook") or cfg.get("discord_webhook") or ""
    try:
        import requests
        if hook:
            requests.post(hook, json={"content": msg[:1900]}, timeout=15)
        token = (cfg.get("telegram_bot_token") or "").strip()
        if token:
            from . import telegram
            chat = telegram.find_chat_id(token, config_path)
            if chat:
                telegram.send(token, chat, msg)  # send() wandelt selbst in HTML um
    except Exception as e:  # noqa: BLE001 - die Nachbesprechung steht trotzdem auf der Seite
        log(f"Nicht verschickt: {e}")


def path_for(config_path: Path, export_name: str) -> Path:
    return Path(config_path).parent / DIR / (Path(export_name).stem + ".txt")


def load(config_path: Path, export_name: str) -> str | None:
    try:
        return path_for(config_path, export_name).read_text(encoding="utf-8")
    except OSError:
        return None


def _exports(cfg: dict) -> list[Path]:
    from .obsidian import export_sort_key
    vault = (cfg.get("obsidian_vault_path") or "").strip()
    if not vault:
        return []
    return sorted((Path(vault) / cfg.get("coach_subfolder", "CS2-Coach") / "exports").glob("*_coach.json"),
                  key=export_sort_key)


def generate_pending(cfg: dict, config_path: Path, log=print, limit: int = PER_SYNC, ask=None,
                     notify: bool = True) -> int:
    """KI-Nachbesprechung fuer die neuesten Matches ohne eine. Gibt die Zahl der neuen zurueck."""
    from .briefing import ask_ai
    from .voice_transcript import load as load_calls
    from .findings import training_priorities
    from .training import _early_goal
    ask = ask or ask_ai
    files = _exports(cfg)
    todo = [f for f in reversed(files) if load(config_path, f.name) is None][:limit]
    if not todo:
        return 0
    datas = {}
    for f in files:
        try:
            datas[f.name] = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    ordered = [datas[f.name] for f in files if f.name in datas]
    try:
        goals = [t.label for t in training_priorities(ordered)]
    except Exception:  # noqa: BLE001 - Ziele sind nur Beiwerk
        goals = []
    try:
        goal = _early_goal(ordered)
    except Exception:  # noqa: BLE001 - ohne Mission bleibt es beim alten Fokus
        goal = None
    made = 0
    previous = [t for t in (load(config_path, g.name) for g in reversed(files)) if t][:2]
    # Preise der eigenen Tode (winprob): die Demos dieser Matches zuerst einlesen - der Sync
    # bespricht nach, bevor die Hebel-Suche den Demo-Cache auffuellt
    try:
        from .costly_moments import for_match, priced_own_deaths
        stems = [Path((datas.get(f.name, {}).get("match") or {}).get("demo_file") or "").stem for f in todo]
        own = priced_own_deaths(cfg, config_path, str(cfg.get("steam_id") or ""),
                                prefer=[x for x in stems if x], scan_new=len(todo))
    except Exception:  # noqa: BLE001 - ohne Preise bleibt die Nachbesprechung wie bisher
        own, for_match = {}, None
    for f in todo:
        if f.name not in datas:
            continue
        idx = [g.name for g in files].index(f.name)
        history = [datas[g.name] for g in files[:idx] if g.name in datas]
        state = mission(datas[f.name], goal)
        moments = for_match(datas[f.name], own) if own and for_match else []
        mt = datas[f.name].get("match") or {}
        sid = str(cfg.get("steam_id") or "")
        calls = load_calls(config_path, mt["demo_file"], sid) if sid and mt.get("demo_file") else None
        text = ask(cfg, facts(datas[f.name], history, goals, state, moments, calls), log=log, system=SYSTEM,
                   instruction=instruction(previous), max_len=MAX_LEN)
        if not text:
            continue
        out = path_for(config_path, f.name)
        out.parent.mkdir(exist_ok=True)
        out.write_text(text, encoding="utf-8")
        made += 1
        previous = [text, *previous][:2]
        if f.name == files[-1].name:  # nur das neueste Match bestimmt die Hausaufgabe
            focus = choose_focus(worse_of(datas[f.name], history), state)
            m = datas[f.name].get("match") or {}
            (out.parent / FOCUS_FILE).write_text(json.dumps(
                {"export": f.name, "map": "de_" + str(m.get("map", "")).lower(),
                 **({"key": focus.key, "label": focus.label, "advice": focus.advice} if focus else {})}),
                encoding="utf-8")
            if notify:
                _notify(cfg, config_path, datas[f.name], text, focus, log, moments)
        log(f"KI-Nachbesprechung: {f.name}")
    return made
