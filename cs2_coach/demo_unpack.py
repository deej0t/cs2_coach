"""FACEIT-Demos (``.dem.zst``) entpacken.

FACEIT liefert ``1-<match-uuid>-1-1.dem.zst``. Entpackt wird neben die Datei als
``faceit_<name>.dem``; die Aenderungszeit bleibt erhalten, denn ohne ``.dem.info``
ist sie das Match-Datum (parser._read_demo_timestamp). Danach wird die ``.zst``
geloescht, damit der naechste Lauf nicht erneut entpackt.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path

_FACEIT_NAME = re.compile(r"^1-[0-9a-f-]{36}-\d+-\d+\.dem\.zst$", re.I)
_MAGIC = b"PBDEMS2"


def _open_zst(path: Path):
    try:
        from compression import zstd  # Python 3.14+
        return zstd.open(path, "rb")
    except ImportError:
        import zstandard  # Container: Python 3.11
        return zstandard.open(path, "rb")


def target_name(name: str) -> str:
    base = name[:-4] if name.lower().endswith(".zst") else name
    return f"faceit_{base}" if _FACEIT_NAME.match(name) else base


def unpack(path) -> Path:
    """``x.dem.zst`` -> ``x.dem`` (gleicher Ordner). Fehler bei Nicht-Demo."""
    src = Path(path)
    dst = src.with_name(target_name(src.name))
    if not dst.exists():
        tmp = dst.with_name(dst.name + ".part")
        try:
            with _open_zst(src) as i, open(tmp, "wb") as o:
                shutil.copyfileobj(i, o, 16 << 20)
            with open(tmp, "rb") as h:
                if h.read(len(_MAGIC)) != _MAGIC:
                    raise ValueError(f"{src.name} ist keine CS2-Demo")
            st = src.stat()
            os.utime(tmp, (st.st_atime, st.st_mtime))
            tmp.replace(dst)
        finally:
            if tmp.exists():
                tmp.unlink()
    src.unlink()
    return dst


def unpack_folder(folder, log=None) -> list[Path]:
    """Alle ``*.dem.zst`` im Ordner entpacken; Fehler je Datei melden, nicht abbrechen."""
    out = []
    p = Path(folder) if folder else None
    if not p or not p.is_dir():
        return out
    for f in sorted(p.glob("*.dem.zst")):
        try:
            out.append(unpack(f))
            if log:
                log(f"Entpackt: {f.name}")
        except Exception as e:  # noqa: BLE001 - eine kaputte Datei haelt die anderen nicht auf
            if log:
                log(f"Entpacken fehlgeschlagen ({f.name}): {e}")
    return out
