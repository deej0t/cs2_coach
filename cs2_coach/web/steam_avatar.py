"""Steam-Avatar (avatarFull aus dem Community-XML) mit Speicher- und Platten-Cache.

Der Platten-Cache (``.steam_avatars.json`` neben der Config) haelt das letzte gute
Bild ueber Neustarts/Deploys hinweg: kurz nach einem Neustart drosselt Steam
gelegentlich, dann standen oben rechts nur Initialen.
"""

from __future__ import annotations

import json
import re
import threading
import time
import urllib.request
from pathlib import Path

TTL = 3600            # Sekunden, bis ein gutes Bild neu geholt wird
RETRY = 60            # Sekunden bis zum naechsten Versuch nach einem Fehlschlag
_mem: dict[str, tuple[str, float]] = {}
_lock = threading.Lock()


def _disk(config_path: Path) -> Path:
    return Path(config_path).parent / ".steam_avatars.json"


def _read_disk(config_path: Path) -> dict:
    try:
        return json.loads(_disk(config_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _fetch(steam_id: str) -> str:
    req = urllib.request.Request(f"https://steamcommunity.com/profiles/{steam_id}/?xml=1",
                                 headers={"User-Agent": "CS2-Coach/1.0"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        xml = resp.read().decode("utf-8", errors="replace")
    m = re.search(r"<avatarFull><!\[CDATA\[(.*?)\]\]></avatarFull>", xml) or re.search(r"<avatarFull>(.*?)</avatarFull>", xml)
    return m.group(1) if m else ""


def avatar(steam_id: str, config_path: Path) -> str:
    """URL des Steam-Avatars oder '' - nie eine Ausnahme, hoechstens ein Netzversuch je RETRY."""
    if not steam_id:
        return ""
    now = time.time()
    url, ts = _mem.get(steam_id, ("", 0.0))
    if now - ts < (TTL if url else RETRY):
        return url or _read_disk(config_path).get(steam_id, "")
    try:
        fresh = _fetch(steam_id)
    except Exception:  # noqa: BLE001 - offline/gedrosselt
        fresh = ""
    if fresh:
        _mem[steam_id] = (fresh, now)
        with _lock:
            disk = _read_disk(config_path)
            if disk.get(steam_id) != fresh:
                disk[steam_id] = fresh
                try:
                    _disk(config_path).write_text(json.dumps(disk), encoding="utf-8")
                except OSError:
                    pass
        return fresh
    last = url or _read_disk(config_path).get(steam_id, "")
    _mem[steam_id] = (last, now if not last else now - TTL + RETRY)   # retry soon, keep showing the last good one
    return last
