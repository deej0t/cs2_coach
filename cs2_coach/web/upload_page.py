"""Demo-Upload in Stuecken - fuer FACEIT-Demos von unterwegs.

Cloudflare (Tunnel, Free) laesst je Anfrage nur ~100 MB durch; FACEIT-Demos haben
gepackt 150-320 MB. Der Browser schickt darum 50-MB-Stuecke, der Server setzt sie im
Demo-Ordner zusammen. Anders als /analyze bleibt die Demo liegen - Comms, Abschrift,
3D-Replay und Schluesselmomente brauchen sie. Das Datei-Datum kommt aus dem Browser
(``lastModified``): ohne .dem.info ist es das Match-Datum. Danach: entpacken
(demo_unpack), im Hintergrund auswerten (cli batch --only).
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from flask import Blueprint, jsonify, request
from werkzeug.utils import secure_filename

CHUNK_MAX = 60 * 1024 * 1024        # Browser schickt 50 MB; etwas Luft fuer Multipart
FILE_MAX = 800 * 1024 * 1024
_ID = re.compile(r"^[0-9a-f]{8,40}$")
_NAME = re.compile(r"\.dem(\.zst)?$", re.I)


def _demo_dir(cfg: dict) -> Path | None:
    d = Path(cfg.get("demo_folder") or "")
    return d if str(d) not in ("", ".") and d.is_dir() else None


def start_analysis(config_path: Path, demo_dir: Path, dem_name: str) -> None:
    """Auswertung im Hintergrund wie im Sync (eigener Prozess, blockiert keinen Worker)."""
    env = dict(os.environ, CS2COACH_CONFIG=str(config_path))
    subprocess.Popen([sys.executable, "-m", "cs2_coach", "batch", str(demo_dir), "--only-outdated", "--only", dem_name],
                     env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     cwd=str(Path(__file__).resolve().parents[2]))


def analyzed(cfg: dict, dem_name: str) -> str | None:
    """Export-Dateiname, sobald die Demo ausgewertet ist."""
    vault = cfg.get("obsidian_vault_path", "")
    edir = Path(vault) / cfg.get("coach_subfolder", "CS2-Coach") / "exports"
    if not vault or not edir.is_dir():
        return None
    for f in edir.glob("*_coach.json"):
        try:
            if (json.loads(f.read_text(encoding="utf-8")).get("match") or {}).get("demo_file") == dem_name:
                return f.name
        except (OSError, ValueError):
            continue
    return None


def create_blueprint(load_config, config_path) -> Blueprint:
    bp = Blueprint("upload_page", __name__)

    @bp.route("/api/upload-chunk", methods=["POST"])
    def chunk():
        cfg = load_config()
        ddir = _demo_dir(cfg)
        if ddir is None:
            return jsonify({"error": "Kein Demo-Ordner eingerichtet"}), 400
        uid = request.form.get("id", "")
        name = secure_filename(request.form.get("name", ""))
        try:
            index, total = int(request.form.get("index", -1)), int(request.form.get("total", 0))
            last_ms = int(request.form.get("last_modified") or 0)
        except ValueError:
            return jsonify({"error": "Ungueltige Angaben"}), 400
        part = request.files.get("chunk")
        if not _ID.match(uid) or not _NAME.search(name) or not 0 <= index < total or part is None:
            return jsonify({"error": "Nur .dem- und .dem.zst-Dateien"}), 400
        tmp = ddir / ".upload" / f"{uid}.part"
        tmp.parent.mkdir(exist_ok=True)
        have = tmp.stat().st_size if tmp.exists() else 0
        if index == 0 and have:
            tmp.unlink()
            have = 0
        data = part.read(CHUNK_MAX + 1)
        if len(data) > CHUNK_MAX or have + len(data) > FILE_MAX:
            tmp.unlink(missing_ok=True)
            return jsonify({"error": "Datei zu gross"}), 413
        if index > 0 and not tmp.exists():
            return jsonify({"error": "Upload unterbrochen - bitte neu starten"}), 409
        with open(tmp, "ab") as fh:
            fh.write(data)
        if index < total - 1:
            return jsonify({"ok": True, "received": index + 1})
        dst = ddir / name
        os.replace(tmp, dst)
        if last_ms > 0:
            os.utime(dst, (last_ms / 1000, last_ms / 1000))
        if name.lower().endswith(".zst"):
            from ..demo_unpack import unpack
            try:
                dst = unpack(dst)
            except Exception as e:  # noqa: BLE001
                dst.unlink(missing_ok=True)
                return jsonify({"error": f"Entpacken fehlgeschlagen: {e}"}), 400
        start_analysis(Path(config_path()), ddir, dst.name)
        return jsonify({"ok": True, "done": True, "demo": dst.name})

    @bp.route("/api/upload-status/<path:dem_name>")
    def status(dem_name):
        export = analyzed(load_config(), secure_filename(dem_name))
        return jsonify({"done": bool(export), "export": export})

    return bp
