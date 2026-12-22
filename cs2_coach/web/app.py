"""Flask-App für CS2 Coach Web-Interface."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path

import yaml
from flask import Flask, render_template, request, redirect, url_for, flash, jsonify, Response, stream_with_context, session
from werkzeug.utils import secure_filename

from demoparser2 import DemoParser

from ..parser import parse_demo, MatchResult
from ..demo_unpack import unpack, unpack_folder
from ..coach import generate_report
from ..report_ai import load as _report_ai_load
from ..obsidian import export_match, export_sort_key, is_own_player
from ..maps import MAP_RADAR_DATA, game_to_radar
from .. import findings as findings_mod
from .. import chat_store
from ..export_version import export_status
from . import auth, users_web
from .. import users
from ..ai_chat import (
    build_player_context, stream_gemini, stream_ollama, check_ollama_status,
    call_gemini, call_ollama, build_practice_context, PRACTICE_PLAN_SYSTEM,
)
from ..practice import (
    build_practice_data, generate_practice_cfg, generate_retake_cfg,
    generate_spray_cfg, generate_challenge_cfg, generate_utility_cfg,
    generate_server_cfg, generate_warmup_cfg, _load_positions,
)
from .i18n import make_translator
from .insight_builders import (
    _analyze_rounds,
    _build_digest,
    _build_match_narration_context,
    _build_round_narration_context,
    _build_session_insights,
    _build_watch_status,
    _get_analyzed_filenames,
    _render_digest_markdown,
)
from .progress_builders import (
    _build_achievements,
    _build_briefing,
    _build_economy_iq,
    _build_habit_tracker,
    _build_highlights,
    _build_map_mastery,
    _build_map_veto,
    _build_warmup,
)
from .opponent_team_builders import (
    _build_clutch_analysis,
    _build_death_analysis,
    _build_h2h,
    _build_leaderboard,
    _build_nemesis,
    _build_scout_data,
    _build_team_analysis,
    _build_teammates,
)
from .review_builders import (
    _build_bookmarks, _build_utility_analysis,
)
from .export_helpers import (
    _crosshair_value, _spray_count,
)
from .skill_builders import (
    _build_mechanics, _build_motor_skills, _build_round_timeline, _build_zone_analysis,
)
from .goal_builders import (
    _build_habits, _build_personal_records, _build_sessions, _compute_goal_progress, _load_goals, _save_goals,
)
from .stats_builders import (
    _build_compare_achievements, _build_opponent_stats, _build_opponent_strength, _build_period_comparison, _build_viewer_data, _build_weapon_stats, _get_map_stats,
)
from .replay_builders import (
    build_round_replay,
)
from .analysis_builders import (
    _build_duel_analysis, _build_opponent_prediction, _build_pistol_analysis,
    _build_role_detection, _build_side_analysis, _build_tilt_analysis,
)

CONFIG_PATH = Path(os.environ.get("CS2COACH_CONFIG", "")) if os.environ.get("CS2COACH_CONFIG") else Path(__file__).parent.parent.parent / "config.yaml"
UPLOAD_FOLDER = tempfile.mkdtemp(prefix="cs2coach_")
ALLOWED_EXTENSIONS = {".dem"}

# Steam avatar cache: {steam_id: (url, timestamp)}
def _fetch_steam_avatar(steam_id: str) -> str:
    """Steam avatar URL or '' (memory + disk cache, see steam_avatar.py)."""
    from .steam_avatar import avatar
    return avatar(steam_id, CONFIG_PATH)


_inventory_cache: dict = {}  # steam_id -> (data, timestamp)
_INVENTORY_CACHE_TTL = 600  # 10 min


def _fetch_steam_inventory(steam_id: str) -> dict:
    """Fetch CS2 inventory from Steam Community API. Returns grouped items."""
    if not steam_id:
        return {"all_items": [], "total": 0, "groups": {}}

    # Check cache
    if steam_id in _inventory_cache:
        data, ts = _inventory_cache[steam_id]
        if time.time() - ts < _INVENTORY_CACHE_TTL:
            return data

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Accept": "application/json",
        "Referer": f"https://steamcommunity.com/profiles/{steam_id}/inventory/",
    }

    all_assets = []
    all_descs: dict[str, dict] = {}
    last_assetid = None

    try:
        import requests
        for _ in range(20):  # max 20 pages
            url = f"https://steamcommunity.com/inventory/{steam_id}/730/2"
            params: dict = {"l": "german", "count": 75}
            if last_assetid:
                params["start_assetid"] = last_assetid

            r = requests.get(url, params=params, headers=headers, timeout=15)
            if r.status_code != 200:
                break

            page = r.json()
            if not page.get("success"):
                break

            for a in page.get("assets", []):
                all_assets.append(a)
            for d in page.get("descriptions", []):
                key = f"{d['classid']}_{d['instanceid']}"
                all_descs[key] = d

            if not page.get("more_items"):
                break
            last_assetid = page.get("last_assetid")
            time.sleep(0.5)
    except Exception:
        if steam_id in _inventory_cache:
            return _inventory_cache[steam_id][0]
        return {"all_items": [], "total": 0, "groups": {}}

    # Build item list
    items = []
    for asset in all_assets:
        key = f"{asset['classid']}_{asset['instanceid']}"
        desc = all_descs.get(key, {})
        name = desc.get("market_hash_name", desc.get("name", "?"))
        item_type = desc.get("type", "Sonstiges")
        # Extract rarity color from tags
        rarity_color = ""
        for tag in desc.get("tags", []):
            if tag.get("category") == "Rarity":
                rarity_color = tag.get("color", "")
                break
        # Extract category
        category = ""
        for tag in desc.get("tags", []):
            if tag.get("category") == "Type":
                category = tag.get("localized_tag_name", "")
                break
        icon = desc.get("icon_url", "")
        items.append({
            "name": name,
            "type": item_type,
            "category": category or item_type.split("(")[0].strip() if "(" in item_type else item_type,
            "rarity_color": f"#{rarity_color}" if rarity_color else "",
            "tradable": desc.get("tradable", 0),
            "marketable": desc.get("marketable", 0),
            "icon": f"https://community.akamai.steamstatic.com/economy/image/{icon}" if icon else "",
        })

    # Group by category
    groups: dict[str, list] = {}
    for item in sorted(items, key=lambda x: (x["category"], x["name"])):
        cat = item["category"]
        if cat not in groups:
            groups[cat] = []
        groups[cat].append(item)

    result_data = {"all_items": items, "total": len(items), "groups": groups}
    _inventory_cache[steam_id] = (result_data, time.time())
    return result_data


def _post_discord(webhook_url: str, result, cfg: dict) -> None:
    """Post a match summary to Discord via webhook. Fire-and-forget."""
    if not webhook_url:
        return
    try:
        s = result.player_stats
        player = cfg.get("player_name", s.name)
        result_emoji = {"Sieg": ":green_circle:", "Niederlage": ":red_circle:"}.get(result.result_str, ":yellow_circle:")

        embed = {
            "title": f"{result_emoji} {result.result_str} — {result.map_name} {result.score_team1}:{result.score_team2}",
            "color": 0x4ade80 if result.result_str == "Sieg" else (0xf87171 if result.result_str == "Niederlage" else 0xfbbf24),
            "fields": [
                {"name": "K/D", "value": f"**{s.kills}/{s.deaths}** ({s.kd_ratio:.2f})", "inline": True},
                {"name": "Rating", "value": f"**{result.rating}**", "inline": True},
                {"name": "ADR", "value": f"**{s.adr:.0f}**", "inline": True},
                {"name": "HS%", "value": f"{s.hs_pct:.0f}%", "inline": True},
                {"name": "KAST", "value": f"{s.kast_pct:.0f}%", "inline": True},
                {"name": "Utility/R", "value": f"{s.utility_per_round:.1f}", "inline": True},
            ],
            "footer": {"text": f"{player} • CS2 Coach"},
            "timestamp": datetime.now().isoformat(),
        }

        # Add rank change if available
        rank = getattr(s, "rank", None)
        if rank and hasattr(rank, "change") and rank.change:
            sign = "+" if rank.change > 0 else ""
            embed["fields"].append({"name": "Rating Change", "value": f"{sign}{rank.change:.0f}", "inline": True})

        payload = json.dumps({"embeds": [embed]}).encode("utf-8")
        req = urllib.request.Request(
            webhook_url,
            data=payload,
            headers={"Content-Type": "application/json", "User-Agent": "CS2-Coach/1.0"},
        )
        urllib.request.urlopen(req, timeout=5)
    except Exception:
        pass  # Fire-and-forget


def _read_base_config() -> dict:
    if CONFIG_PATH.exists():
        with open(CONFIG_PATH, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


# Je angemeldetem Spieler (Admin oder Mate, users_web): Config, ihr Pfad, Speichern (Mate: nur eigene Schluessel)
def load_config() -> dict:
    return users_web.load(CONFIG_PATH, _read_base_config)


def _cfg_path() -> Path:
    return users_web.config_path(CONFIG_PATH)


def _write_config(data: dict) -> None:
    users_web.write(CONFIG_PATH, dict(data), _write_base_config)


def _write_base_config(data: dict) -> None:
    """Persist the config to disk, preserving every key it is given."""
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        f.write("# CS2-Coach Konfiguration\n")
        yaml.dump(dict(data), f, allow_unicode=True, default_flow_style=False)


def create_app() -> Flask:
    app = Flask(__name__, template_folder="templates", static_folder="static")
    # Must be stable across restarts and gunicorn workers, otherwise every
    # worker would sign session cookies with a different key.
    app.secret_key = auth.load_or_create_secret_key(CONFIG_PATH)
    app.permanent_session_lifetime = timedelta(days=30)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
    app.config["MAX_CONTENT_LENGTH"] = 500 * 1024 * 1024  # 500MB max
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0  # no static file caching in dev

    cfg = users_web.ConfigProxy(_read_base_config(), lambda: CONFIG_PATH)

    @app.context_processor
    def _inject_auth_state():
        return {"auth_enabled": auth.is_enabled(CONFIG_PATH), "current_user": users_web.current_user()}

    # ── Authentication ──────────────────────────────────────────────
    # Only active once a password is configured; otherwise the app stays
    # open so an update can never lock anyone out of a running instance.
    @app.before_request
    def _require_login():
        users.ACTIVE.set(session.get("user") or None)   # Steam-Sitzung u. a. je Spieler
        if not auth.is_enabled(CONFIG_PATH):
            return None
        if request.endpoint in auth.PUBLIC_ENDPOINTS:
            return None
        if session.get("authenticated"):
            err = users_web.guard(CONFIG_PATH, cfg.base, request)
            return None if not err else (jsonify({"error": err}), 403) if request.path.startswith("/api/") \
                else redirect(url_for("index"))
        if request.path.startswith("/api/"):
            return jsonify({"error": "Nicht angemeldet"}), 401
        wants_html = "text/html" in request.headers.get("Accept", "")
        if request.method == "GET" and wants_html:
            return redirect(url_for("login", next=request.full_path.rstrip("?")))
        return redirect(url_for("login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if not auth.is_enabled(CONFIG_PATH):
            return redirect(url_for("index"))

        next_url = request.values.get("next", "") or url_for("index")
        # Only allow relative targets, so ?next= cannot bounce to another host.
        if not next_url.startswith("/") or next_url.startswith("//"):
            next_url = url_for("index")

        if session.get("authenticated"):
            return redirect(next_url)

        if request.method == "POST":
            ip = request.remote_addr or "?"
            wait = auth.lockout_remaining(ip)
            if wait:
                flash(f"Zu viele Fehlversuche. Bitte {wait}s warten.", "error")
                return render_template("login.html", next_url=next_url), 429

            name = request.form.get("username", "").strip().lower()
            pw = request.form.get("password", "")
            ok = auth.verify_password(CONFIG_PATH, pw) if name in ("", "admin") \
                else users.verify(CONFIG_PATH, name, pw)
            if ok:
                auth.record_success(ip)
                session.clear()
                session["authenticated"] = True
                session["user"] = name if name not in ("", "admin") else None
                session.permanent = True
                return redirect(next_url)

            auth.record_failure(ip)
            flash("Falsches Passwort.", "error")
            return render_template("login.html", next_url=next_url), 401

        return render_template("login.html", next_url=next_url)

    @app.route("/logout", methods=["GET", "POST"])
    def logout():
        session.clear()
        if auth.is_enabled(CONFIG_PATH):
            return redirect(url_for("login"))
        return redirect(url_for("index"))

    def _resolve_steam_id() -> str:
        """Get SteamID64 from config or first export."""
        sid = load_config().get("steam_id") or cfg.get("steam_id", "")  # shown player (?als=, mate login), not admin
        if sid:
            return sid
        vault = cfg.get("obsidian_vault_path", "")
        sub = cfg.get("coach_subfolder", "CS2-Coach")
        if not vault:
            return ""
        edir = Path(vault) / sub / "exports"
        if not edir.exists():
            return ""
        for f in sorted(edir.glob("*_coach.json"), key=export_sort_key, reverse=True):
            try:
                d = json.loads(f.read_text(encoding="utf-8"))
                sid = d.get("player", {}).get("steam_id", "")
                if sid:
                    return str(sid)
            except Exception:
                continue
        return ""

    @app.context_processor
    def inject_globals():
        sid = _resolve_steam_id()
        lang = cfg.get("language", "de")
        return {
            "steam_avatar_url": _fetch_steam_avatar(sid) if sid else "",
            "_": make_translator(lang),
            "lang": lang,
        }

    @app.route("/", methods=["GET", "POST"])
    def index():
        from ..dashboard import build as _dashboard
        return render_template("index.html", d=_dashboard(cfg, _cfg_path()), config=cfg)

    @app.route("/analyze", methods=["GET", "POST"])
    def analyze():
        if request.method == "GET":
            return redirect(url_for("index"))
        player_name = request.form.get("player", cfg.get("player_name", ""))
        steam_id = request.form.get("steamid", cfg.get("steam_id", ""))

        # File upload
        if "demo" not in request.files:
            flash("Keine Demo-Datei ausgewählt.", "error")
            return redirect(url_for("index"))

        file = request.files["demo"]
        if file.filename == "":
            flash("Keine Demo-Datei ausgewählt.", "error")
            return redirect(url_for("index"))

        if not file.filename.lower().endswith((".dem", ".dem.zst")):
            flash("Nur .dem- und .dem.zst-Dateien werden unterstützt.", "error")
            return redirect(url_for("index"))

        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        file.save(filepath)

        try:
            if filepath.lower().endswith(".zst"):     # FACEIT (demo_unpack.py)
                filepath = str(unpack(filepath))
            result = parse_demo(filepath, player_name, steam_id)
            report = generate_report(result)

            # Obsidian export
            vault_path = cfg.get("obsidian_vault_path", "")
            subfolder = cfg.get("coach_subfolder", "CS2-Coach")
            obsidian_path = None
            json_filename = None
            if vault_path:
                md_path, json_filename = export_match(result, report, vault_path, subfolder)
                obsidian_path = str(md_path)

            # Discord webhook (file upload route)
            _post_discord(cfg.get("discord_webhook", ""), result, cfg)

            if json_filename:
                return redirect(url_for("view_export", filename=json_filename))

            return render_template(
                "result.html",
                result=result,
                report=report,
                stats=result.player_stats,
                obsidian_path=obsidian_path,
                kill_map_data=_build_kill_map_data(result),
                duel_matrix=result.duel_matrix,
                round_timeline=result.round_timeline,
                economy=result.economy_performance,
                config=cfg,
            )
        except Exception as e:
            flash(f"Fehler beim Parsen: {e}", "error")
            return redirect(url_for("index"))
        finally:
            if os.path.exists(filepath):
                os.remove(filepath)

    @app.route("/analyze-path", methods=["GET", "POST"])
    def analyze_path():
        """Analyze a demo from a local file path (no upload needed)."""
        if request.method == "GET":
            return redirect(url_for("index"))
        demo_path = request.form.get("demo_path", "").strip()
        player_name = request.form.get("player", cfg.get("player_name", ""))
        steam_id = request.form.get("steamid", cfg.get("steam_id", ""))

        if not demo_path or not Path(demo_path).exists():
            flash(f"Demo nicht gefunden: {demo_path}", "error")
            return redirect(url_for("index"))

        try:
            result = parse_demo(demo_path, player_name, steam_id)
            report = generate_report(result)

            vault_path = cfg.get("obsidian_vault_path", "")
            subfolder = cfg.get("coach_subfolder", "CS2-Coach")
            obsidian_path = None
            json_filename = None
            # Die Analyse eines Mitspielers ist eine Ansicht, kein Teil der
            # eigenen Historie: sie wuerde den eigenen Export zum selben
            # Match ueberschreiben (gleicher Dateiname) und seine Zahlen als
            # eigenes Match-Ergebnis nach Discord schicken.
            own = is_own_player(result.player_stats, cfg)
            if vault_path and own:
                md_path, json_filename = export_match(result, report, vault_path, subfolder)
                obsidian_path = str(md_path)

            if own:
                # Discord webhook (path-based route)
                _post_discord(cfg.get("discord_webhook", ""), result, cfg)
            else:
                flash(f"Analyse fuer {result.player_stats.name} - wird nicht gespeichert, "
                      f"damit sie deine eigene Auswertung dieses Matches nicht ueberschreibt.", "info")

            if json_filename:
                return redirect(url_for("view_export", filename=json_filename))

            return render_template(
                "result.html",
                result=result,
                report=report,
                stats=result.player_stats,
                obsidian_path=obsidian_path,
                kill_map_data=_build_kill_map_data(result),
                duel_matrix=result.duel_matrix,
                round_timeline=result.round_timeline,
                economy=result.economy_performance,
                config=cfg,
            )
        except Exception as e:
            flash(f"Fehler beim Parsen: {e}", "error")
            return redirect(url_for("index"))

    @app.route("/api/analyze", methods=["POST"])
    def api_analyze():
        """JSON-API: Demo analysieren und Raw-JSON zurückgeben."""
        player_name = request.form.get("player", cfg.get("player_name", ""))
        steam_id = request.form.get("steamid", cfg.get("steam_id", ""))

        if "demo" not in request.files:
            return jsonify({"error": "Keine Demo-Datei"}), 400

        file = request.files["demo"]
        if not file.filename.lower().endswith(".dem"):
            return jsonify({"error": "Nur .dem-Dateien"}), 400

        filename = secure_filename(file.filename)
        filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
        file.save(filepath)

        try:
            result = parse_demo(filepath, player_name, steam_id)
            raw = _build_api_json(result)
            return jsonify(raw)
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            if os.path.exists(filepath):
                os.remove(filepath)

    @app.route("/api/players", methods=["POST"])
    def api_players():
        """Return player list from a demo file (upload or local path)."""
        demo_path = request.form.get("demo_path", "").strip()

        if demo_path and Path(demo_path).exists():
            filepath = demo_path
            cleanup = False
        elif "demo" in request.files and request.files["demo"].filename:
            file = request.files["demo"]
            filename = secure_filename(file.filename)
            filepath = os.path.join(app.config["UPLOAD_FOLDER"], filename)
            file.save(filepath)
            if filepath.lower().endswith(".zst"):
                filepath = str(unpack(filepath))
            cleanup = True
        else:
            return jsonify({"error": "Keine Demo angegeben"}), 400

        try:
            p = DemoParser(str(filepath))
            info = p.parse_player_info()
            players = []
            for _, row in info.iterrows():
                name = str(row.get("name", ""))
                sid = str(row.get("steamid", ""))
                if name and sid:
                    players.append({"name": name, "steamid": sid})
            return jsonify({"players": players})
        except Exception as e:
            return jsonify({"error": str(e)}), 500
        finally:
            if cleanup and os.path.exists(filepath):
                os.remove(filepath)

    @app.route("/batch", methods=["GET"])
    def batch():
        return render_template("batch.html", config=cfg)

    @app.route("/api/scan-folder")
    def scan_folder():
        """List .dem files in a folder and mark which are already analyzed."""
        folder = request.args.get("folder", "").strip()
        folder_path = Path(folder)
        if not folder_path.is_dir():
            return jsonify({"error": "Ordner nicht gefunden"}), 400

        demos = sorted(folder_path.glob("*.dem"), key=lambda p: p.name, reverse=True)
        if not demos:
            return jsonify({"error": "Keine .dem-Dateien gefunden"}), 400

        # Collect analyzed demo filenames from exports
        analyzed_files = set()
        vault_path = cfg.get("obsidian_vault_path", "")
        sub = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / sub / "exports" if vault_path else None
        if export_dir and export_dir.exists():
            for ef in export_dir.glob("*_coach.json"):
                try:
                    data = json.loads(ef.read_text(encoding="utf-8"))
                    demo_file = data.get("match", {}).get("demo_file", "")
                    if demo_file:
                        analyzed_files.add(demo_file)
                except Exception:
                    pass

        from cs2_coach.parser import _read_demo_timestamp
        result = []
        for d in demos:
            date_str = _read_demo_timestamp(d).strftime("%Y-%m-%d %H:%M")
            size_mb = round(d.stat().st_size / (1024 * 1024), 1)
            result.append({
                "filename": d.name,
                "path": str(d),
                "date": date_str,
                "size_mb": size_mb,
                "analyzed": d.name in analyzed_files,
            })

        analyzed_count = sum(1 for r in result if r["analyzed"])
        return jsonify({
            "demos": result,
            "total": len(result),
            "analyzed": analyzed_count,
            "new": len(result) - analyzed_count,
        })

    @app.route("/api/batch-stream")
    def batch_stream():
        """SSE endpoint: streams progress for each demo in a folder."""
        folder = request.args.get("folder", "").strip()
        player_name = request.args.get("player", cfg.get("player_name", ""))
        steam_id = request.args.get("steamid", cfg.get("steam_id", ""))
        new_only = request.args.get("new_only", "") == "1"

        folder_path = Path(folder)
        if not folder_path.is_dir():
            def err():
                yield f"data: {json.dumps({'type': 'error', 'message': 'Ordner nicht gefunden'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        demos = sorted(folder_path.glob("*.dem"))
        if not demos:
            def err():
                yield f"data: {json.dumps({'type': 'error', 'message': 'Keine .dem-Dateien gefunden'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        if new_only:
            analyzed_files: set[str] = set()
            vault_path = cfg.get("obsidian_vault_path", "")
            sub = cfg.get("coach_subfolder", "CS2-Coach")
            export_dir = Path(vault_path) / sub / "exports" if vault_path else None
            if export_dir and export_dir.exists():
                for ef in export_dir.glob("*_coach.json"):
                    try:
                        data = json.loads(ef.read_text(encoding="utf-8"))
                        demo_file = data.get("match", {}).get("demo_file", "")
                        if demo_file:
                            analyzed_files.add(demo_file)
                    except Exception:
                        pass
            demos = [d for d in demos if d.name not in analyzed_files]
            if not demos:
                def err():
                    yield f"data: {json.dumps({'type': 'error', 'message': 'Keine neuen Demos gefunden'})}\n\n"
                return Response(err(), mimetype="text/event-stream")

        def generate():
            total = len(demos)
            yield f"data: {json.dumps({'type': 'init', 'total': total})}\n\n"

            for i, demo in enumerate(demos):
                try:
                    result = parse_demo(str(demo), player_name, steam_id)
                    report = generate_report(result)

                    vault_path = cfg.get("obsidian_vault_path", "")
                    sub = cfg.get("coach_subfolder", "CS2-Coach")
                    if vault_path:
                        export_match(result, report, vault_path, sub)
                    _post_discord(cfg.get("discord_webhook", ""), result, cfg)

                    s = result.player_stats
                    yield f"data: {json.dumps({'type': 'result', 'current': i + 1, 'total': total, 'demo_path': str(demo), 'filename': demo.name, 'map': result.map_name, 'date': result.match_date, 'score': f'{result.score_team1}:{result.score_team2}', 'result_str': result.result_str, 'kills': s.kills, 'deaths': s.deaths, 'assists': s.assists, 'adr': round(s.adr, 1), 'hs_pct': round(s.headshot_pct, 1), 'kast_pct': round(s.kast_pct, 1), 'rating': result.rating})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'type': 'error_item', 'current': i + 1, 'total': total, 'filename': demo.name, 'message': str(e)})}\n\n"

            yield f"data: {json.dumps({'type': 'done'})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/trends")
    def trends():
        export_list = _get_exports(cfg)
        map_stats = _get_map_stats(export_list)
        return render_template("trends.html", exports=export_list, map_stats=map_stats, config=cfg)

    @app.route("/sessions")
    def sessions():
        export_list = _get_exports(cfg)
        session_data = _build_sessions(export_list)
        insights = _build_session_insights(export_list)
        return render_template("sessions.html", sessions=session_data, insights=insights, config=cfg)

    @app.route("/weapons")
    def weapons():
        export_list = _get_exports(cfg)
        weapon_data = _build_weapon_stats(cfg)
        return render_template("weapons.html", weapons=weapon_data, exports=export_list, config=cfg)

    @app.route("/goals")
    def goals():
        export_list = _get_exports(cfg)
        goals_data = _load_goals(cfg)
        progress = _compute_goal_progress(goals_data, export_list)
        records = _build_personal_records(export_list)
        habits = _build_habits(export_list)
        return render_template("goals.html", goals=progress, records=records,
                               habits=habits, exports=export_list, config=cfg)

    @app.route("/coaching")
    def coaching():
        """Nachverfolgung: welche Empfehlung kam wann, und hat sie gewirkt?"""
        matches = _load_match_findings(cfg)
        tracks = findings_mod.build_tracks(matches)
        by_status = {}
        for t in tracks:
            by_status.setdefault(t.status, []).append(t)
        latest_issues = []
        if matches:
            latest_issues = findings_mod.issues(matches[-1].get("player", {}))
        baselines = findings_mod.build_baselines(matches)
        relevance = findings_mod.build_relevance(matches)
        return render_template(
            "coaching.html",
            tracks=tracks,
            by_status=by_status,
            matches=matches,
            baselines=baselines,
            relevance=relevance,
            latest=matches[-1] if matches else None,
            latest_issues=latest_issues,
            status_labels={
                findings_mod.CHRONIC: "Chronisch",
                findings_mod.NEW: "Neu",
                findings_mod.STABLE: "Schwankend",
                findings_mod.IMPROVING: "Auf dem Weg",
                findings_mod.RESOLVED: "Erledigt",
            },
            config=cfg,
        )

    @app.route("/goals/add", methods=["POST"])
    def goals_add():
        goals_data = _load_goals(cfg)
        new_goal = {
            "metric": request.form.get("metric", ""),
            "target": float(request.form.get("target", 0)),
            "label": request.form.get("label", ""),
            "created": datetime.now().strftime("%Y-%m-%d"),
            "achieved": False,
        }
        if new_goal["metric"] and new_goal["target"]:
            goals_data.append(new_goal)
            _save_goals(cfg, goals_data)
            flash("Ziel hinzugefuegt!", "success")
        return redirect(url_for("goals"))

    @app.route("/goals/delete", methods=["POST"])
    def goals_delete():
        idx = int(request.form.get("index", -1))
        goals_data = _load_goals(cfg)
        if 0 <= idx < len(goals_data):
            goals_data.pop(idx)
            _save_goals(cfg, goals_data)
            flash("Ziel entfernt.", "success")
        return redirect(url_for("goals"))

    @app.route("/opponents")
    def opponents():
        opponent_data = _build_opponent_stats(cfg)
        strength = _build_opponent_strength(cfg)
        return render_template("opponents.html", opponents=opponent_data, ostr=strength, config=cfg)

    @app.route("/compare")
    def compare():
        export_list = _get_exports(cfg)
        periods = _build_period_comparison(export_list)
        achievements = _build_compare_achievements(export_list, cfg)
        return render_template("compare.html", periods=periods,
                               achievements=achievements, exports=export_list, config=cfg)

    @app.route("/economy")
    def economy():
        export_list = _get_exports(cfg)
        eco_data = _build_economy_iq(export_list, cfg)
        return render_template("economy.html", eco=eco_data, config=cfg)

    @app.route("/utility")
    def utility():
        util_data = _build_utility_analysis(cfg)
        return render_template("utility.html", util=util_data,
                               umap=_build_utility_map_data(cfg), config=cfg)

    @app.route("/calendar")
    def calendar():
        # Entfernt 2026-11-16 - ueberschnitt sich mit /sessions
        return redirect(url_for("sessions"))

    @app.route("/duels")
    def duels():
        duel_data = _build_duel_analysis(cfg)
        return render_template("duels.html", da=duel_data, config=cfg)

    @app.route("/sides")
    def sides():
        side_data = _build_side_analysis(cfg)
        return render_template("sides.html", sa=side_data, config=cfg)

    @app.route("/digest")
    def digest():
        export_list = _get_exports(cfg)
        digest_data = _build_digest(export_list)
        return render_template("digest.html", digest=digest_data, config=cfg)

    @app.route("/digest/export", methods=["POST"])
    def digest_export():
        export_list = _get_exports(cfg)
        digest_data = _build_digest(export_list)
        period_key = request.form.get("period", "")
        period = None
        for p in digest_data.get("periods", []):
            if p["key"] == period_key:
                period = p
                break
        if not period:
            flash("Zeitraum nicht gefunden.", "error")
            return redirect(url_for("digest"))
        # Write Obsidian note
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        if not vault_path:
            flash("Vault-Pfad nicht konfiguriert.", "error")
            return redirect(url_for("digest"))
        out_dir = Path(vault_path) / subfolder
        out_dir.mkdir(parents=True, exist_ok=True)
        fname = f"Digest_{period['key']}.md"
        filepath = out_dir / fname
        md = _render_digest_markdown(period)
        filepath.write_text(md, encoding="utf-8")
        flash(f"Digest exportiert: {fname}", "success")
        return redirect(url_for("digest"))

    @app.route("/digest/discord", methods=["POST"])
    def digest_discord():
        webhook_url = cfg.get("discord_webhook", "")
        if not webhook_url:
            flash("Kein Discord-Webhook konfiguriert (Einstellungen).", "error")
            return redirect(url_for("digest"))
        export_list = _get_exports(cfg)
        digest_data = _build_digest(export_list)
        period_key = request.form.get("period", "")
        period = None
        for source in [digest_data.get("periods", []), digest_data.get("weekly", [])]:
            for p in source:
                if p["key"] == period_key:
                    period = p
                    break
        if not period:
            flash("Zeitraum nicht gefunden.", "error")
            return redirect(url_for("digest"))
        try:
            p = period
            result_emoji = ":green_circle:" if p["win_rate"] >= 55 else (":red_circle:" if p["win_rate"] < 45 else ":yellow_circle:")
            player = cfg.get("player_name", "Spieler")
            delta_text = ""
            if p.get("delta"):
                d = p["delta"]
                parts = []
                for key, label in [("rating", "Rating"), ("win_rate", "WR"), ("kd", "K/D")]:
                    v = d.get(key, 0)
                    if v != 0:
                        sign = "+" if v > 0 else ""
                        parts.append(f"{label} {sign}{v}")
                if parts:
                    delta_text = f"\n📊 vs. Vorperiode: {' | '.join(parts)}"
            embed = {
                "title": f"{result_emoji} Digest: {p['label']}",
                "color": 0x4ade80 if p["win_rate"] >= 55 else (0xf87171 if p["win_rate"] < 45 else 0xfbbf24),
                "description": f"**{p['matches']}** Matches — {p['wins']}W / {p['losses']}L{delta_text}",
                "fields": [
                    {"name": "Win-Rate", "value": f"**{p['win_rate']}%**", "inline": True},
                    {"name": "Rating", "value": f"**{p['avg_rating']}**", "inline": True},
                    {"name": "K/D", "value": f"**{p['avg_kd']}**", "inline": True},
                    {"name": "ADR", "value": f"**{p['avg_adr']}**", "inline": True},
                    {"name": "HS%", "value": f"{p['avg_hs']}%", "inline": True},
                    {"name": "KAST%", "value": f"{p['avg_kast']}%", "inline": True},
                ],
                "footer": {"text": f"{player} • CS2 Coach Digest"},
                "timestamp": datetime.now().isoformat(),
            }
            if p.get("best"):
                embed["fields"].append({"name": "Bestes Match", "value": f"{p['best']['map']} ({p['best']['score']}) — {p['best']['rating']}", "inline": False})
            payload = json.dumps({"embeds": [embed]}).encode("utf-8")
            req = urllib.request.Request(
                webhook_url, data=payload,
                headers={"Content-Type": "application/json", "User-Agent": "CS2-Coach/1.0"},
            )
            urllib.request.urlopen(req, timeout=5)
            flash(f"Digest an Discord gesendet: {p['label']}", "success")
        except Exception as exc:
            flash(f"Discord-Fehler: {exc}", "error")
        return redirect(url_for("digest"))

    @app.route("/exports")
    def exports():
        export_list = _get_exports(cfg)
        # Build unique players list across all exports
        players_seen = {}
        for e in export_list:
            for sid, p in e.get("player_stats_map", {}).items():
                if sid not in players_seen:
                    players_seen[sid] = p.get("name", sid)
        all_players = sorted(players_seen.items(), key=lambda x: x[1].lower())
        return render_template("exports.html", exports=export_list,
                               all_players=all_players, config=cfg)

    @app.route("/export/<path:filename>")
    def view_export(filename):
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports"
        filepath = export_dir / filename

        if not filepath.resolve().is_relative_to(export_dir.resolve()) or not filepath.exists():
            flash("Export nicht gefunden.", "error")
            return redirect(url_for("exports"))

        data = json.loads(filepath.read_text(encoding="utf-8"))
        analysis = _analyze_rounds(data)
        # Resolve demo path for re-analysis with different player
        demo_file = data.get("match", {}).get("demo_file", "")
        demo_path = ""
        if demo_file:
            demo_folder = cfg.get("demo_folder", "")
            if demo_folder:
                candidate = Path(demo_folder) / demo_file
                if candidate.exists():
                    demo_path = str(candidate)
        # Build player averages for trend comparison
        all_exports = _get_exports(cfg)
        avg = {}
        if len(all_exports) >= 2:
            n = len(all_exports)
            avg = {
                "kd": round(sum(e.get("kd", 0) for e in all_exports) / n, 2),
                "adr": round(sum(e.get("adr", 0) for e in all_exports) / n, 1),
                "rating": round(sum(e.get("rating", 0) for e in all_exports) / n, 2),
                "kast": round(sum(e.get("kast", 0) for e in all_exports) / n, 1),
                "hs_pct": round(sum(e.get("hs_pct", 0) for e in all_exports) / n, 1),
            }
        from ..match_compare import build as _match_compare
        try:
            mc = _match_compare(export_dir, filename, data)
        except Exception:  # noqa: BLE001 - Zusatzkarte, darf die Seite nicht kippen
            mc = None
        return render_template("export_detail.html", data=data, analysis=analysis,
                               filename=filename, demo_path=demo_path, mc=mc,
                               player_avg=avg, ai_report=_report_ai_load(_cfg_path(), filename),
                               kill_map_data=_build_kill_map_data_from_export(data),
                               config=cfg)

    @app.route("/api/replay/<path:filename>/<int:round_num>")
    def api_replay(filename, round_num):
        """Positionsdaten einer Runde fuer das 2D-Replay."""
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports"
        filepath = export_dir / filename
        if not filepath.resolve().is_relative_to(export_dir.resolve()) or not filepath.exists():
            return jsonify({"error": "Export nicht gefunden"}), 404

        data = json.loads(filepath.read_text(encoding="utf-8"))
        demo_file = data.get("match", {}).get("demo_file", "")
        demo_folder = cfg.get("demo_folder", "")
        if not demo_file or not demo_folder:
            return jsonify({"error": "Keine Demo hinterlegt"}), 404
        demo_path = Path(demo_folder) / demo_file
        if not demo_path.exists():
            return jsonify({"error": f"Demo fehlt: {demo_file}"}), 404

        map_key = (data.get("match", {}).get("map") or "").lower()
        if map_key not in MAP_RADAR_DATA:
            return jsonify({"error": f"Map ohne Radardaten: {map_key}"}), 400

        result = build_round_replay(str(demo_path), round_num,
                                    _resolve_steam_id(), map_key)
        if "error" in result:
            return jsonify(result), 400
        result["map"] = map_key
        return jsonify(result)

    @app.route("/share/<path:filename>")
    def share_card(filename):
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports"
        filepath = export_dir / filename

        if not filepath.resolve().is_relative_to(export_dir.resolve()) or not filepath.exists():
            flash("Export nicht gefunden.", "error")
            return redirect(url_for("exports"))

        data = json.loads(filepath.read_text(encoding="utf-8"))
        return render_template("share.html", data=data)

    @app.route("/watch")
    def watch():
        demo_folder = cfg.get("demo_folder", "")
        watch_data = _build_watch_status(cfg) if demo_folder else {"has_folder": False}
        return render_template("watch.html", watch=watch_data, config=cfg)

    @app.route("/api/watch-check")
    def watch_check():
        """Check for new demos in the configured folder."""
        demo_folder = cfg.get("demo_folder", "")
        if not demo_folder:
            return jsonify({"error": "Kein Demo-Ordner konfiguriert"}), 400
        folder_path = Path(demo_folder)
        if not folder_path.is_dir():
            return jsonify({"error": "Ordner nicht gefunden"}), 400
        unpack_folder(folder_path)   # FACEIT .dem.zst

        analyzed_files = _get_analyzed_filenames(cfg)
        demos = sorted(folder_path.glob("*.dem"), key=lambda p: p.name, reverse=True)
        new_demos = [d for d in demos if d.name not in analyzed_files]

        def _demo_date(d):
            from cs2_coach.parser import _read_demo_timestamp
            return _read_demo_timestamp(d).strftime("%Y-%m-%d %H:%M")

        return jsonify({
            "total": len(demos),
            "analyzed": len(demos) - len(new_demos),
            "new": len(new_demos),
            "new_files": [{"name": d.name, "path": str(d), "size_mb": round(d.stat().st_size / (1024*1024), 1), "date": _demo_date(d)} for d in new_demos[:20]],
        })

    @app.route("/api/watch-analyze")
    def watch_analyze():
        """SSE endpoint: auto-analyze all new demos in the watch folder."""
        demo_folder = cfg.get("demo_folder", "")
        player_name = cfg.get("player_name", "")
        steam_id = _resolve_steam_id()

        folder_path = Path(demo_folder)
        if not folder_path.is_dir():
            def err():
                yield f"data: {json.dumps({'type': 'error', 'message': 'Ordner nicht gefunden'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        analyzed_files = _get_analyzed_filenames(cfg)
        demos = sorted(
            [d for d in folder_path.glob("*.dem") if d.name not in analyzed_files],
            key=lambda p: p.name,
        )

        if not demos:
            def err():
                yield f"data: {json.dumps({'type': 'done', 'message': 'Keine neuen Demos'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        def generate():
            total = len(demos)
            yield f"data: {json.dumps({'type': 'init', 'total': total})}\n\n"
            for i, demo in enumerate(demos):
                try:
                    result = parse_demo(str(demo), player_name, steam_id)
                    report = generate_report(result)
                    vault_path = cfg.get("obsidian_vault_path", "")
                    sub = cfg.get("coach_subfolder", "CS2-Coach")
                    if vault_path:
                        export_match(result, report, vault_path, sub)
                    _post_discord(cfg.get("discord_webhook", ""), result, cfg)
                    s = result.player_stats
                    yield f"data: {json.dumps({'type': 'result', 'current': i+1, 'total': total, 'filename': demo.name, 'map': result.map_name, 'score': f'{result.score_team1}:{result.score_team2}', 'result_str': result.result_str, 'rating': result.rating, 'kills': s.kills, 'deaths': s.deaths})}\n\n"
                except Exception as e:
                    yield f"data: {json.dumps({'type': 'error_item', 'current': i+1, 'total': total, 'filename': demo.name, 'message': str(e)})}\n\n"
            yield f"data: {json.dumps({'type': 'done'})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/sharecode")
    def sharecode():
        return render_template("sharecode.html", config=cfg)

    @app.route("/api/sharecode-decode", methods=["POST"])
    def sharecode_decode():
        """Decode a share code and return match info."""
        from ..sharecode import decode_sharecode, validate_sharecode
        code = request.form.get("code", "").strip()
        if not code:
            return jsonify({"error": "Kein Share-Code angegeben"}), 400
        if not validate_sharecode(code):
            return jsonify({"error": "Ungueltiges Format. Erwartet: CSGO-xxxxx-xxxxx-xxxxx-xxxxx-xxxxx"}), 400
        try:
            info = decode_sharecode(code)
            return jsonify({"ok": True, **info})
        except Exception as e:
            return jsonify({"error": str(e)}), 400

    @app.route("/api/sharecode-analyze")
    def sharecode_analyze():
        """SSE endpoint: find demo locally via share code match_id and analyze it."""
        from ..sharecode import decode_sharecode, validate_sharecode, find_demo_by_match_id, find_cs2_replays_folders
        code = request.args.get("code", "").strip()
        player_name = request.args.get("player", "") or cfg.get("player_name", "")
        steam_id = request.args.get("steamid", "") or _resolve_steam_id()
        demo_folder = cfg.get("demo_folder", "")

        if not validate_sharecode(code):
            def err():
                yield f"data: {json.dumps({'type': 'error', 'message': 'Ungueltiger Share-Code'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        def generate():
            yield f"data: {json.dumps({'type': 'status', 'message': 'Share-Code wird dekodiert...'})}\n\n"
            try:
                info = decode_sharecode(code)
                match_id = info["match_id"]
                yield f"data: {json.dumps({'type': 'decoded', 'match_id': match_id, 'outcome_id': info['outcome_id'], 'token': info['token']})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'type': 'error', 'message': f'Dekodierung fehlgeschlagen: {e}'})}\n\n"
                return

            yield f"data: {json.dumps({'type': 'status', 'message': f'Suche Demo lokal (Match-ID: {match_id})...'})}\n\n"

            # Build search directories
            search_dirs = []
            if demo_folder and Path(demo_folder).is_dir():
                search_dirs.append(Path(demo_folder))
            for rdir in find_cs2_replays_folders():
                if rdir not in search_dirs:
                    search_dirs.append(rdir)

            dem_path = find_demo_by_match_id(match_id, search_dirs)

            if not dem_path:
                dirs_str = ", ".join(str(d) for d in search_dirs) if search_dirs else "(kein Ordner konfiguriert)"
                yield f"data: {json.dumps({'type': 'error', 'message': f'Demo nicht lokal gefunden (Match-ID: {match_id}). Durchsuchte Ordner: {dirs_str}. Lade die Demo zuerst in CS2 herunter: Persoenliches Spiellog > Match auswaehlen > Download.'})}\n\n"
                return

            yield f"data: {json.dumps({'type': 'status', 'message': f'Demo gefunden: {dem_path.name}'})}\n\n"
            yield f"data: {json.dumps({'type': 'status', 'message': 'Demo wird analysiert...'})}\n\n"
            try:
                result = parse_demo(str(dem_path), player_name, steam_id)
                report = generate_report(result)
                vault_path = cfg.get("obsidian_vault_path", "")
                sub = cfg.get("coach_subfolder", "CS2-Coach")
                if vault_path:
                    export_match(result, report, vault_path, sub)

                s = result.player_stats
                yield f"data: {json.dumps({'type': 'result', 'map': result.map_name, 'score': f'{result.score_team1}:{result.score_team2}', 'result_str': result.result_str, 'rating': result.rating, 'kills': s.kills, 'deaths': s.deaths, 'kd': round(s.kd_ratio, 2), 'adr': round(s.adr, 1), 'player': s.name})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'type': 'error', 'message': f'Analyse fehlgeschlagen: {e}'})}\n\n"
                return

            yield f"data: {json.dumps({'type': 'done'})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/api/auto-sync")
    def auto_sync():
        """SSE endpoint: fetch new matches via Steam API, find local demos, analyze.

        Workflow:
        1. Fetch new share codes via GetNextMatchSharingCode
        2. Match share code match_ids to local demo files (CS2 replays folder)
        3. If Steam logged in: download missing demos from GCPD
        4. Also scan demo_folder for any unanalyzed demos
        5. Analyze all found demos
        """
        from ..sharecode import (fetch_all_new_codes, find_cs2_replays_folders,
            load_steam_session, fetch_gcpd_demo_urls, download_demo_bz2)
        api_key = cfg.get("steam_api_key", "")
        auth_token = cfg.get("cs2_auth_token", "")
        steam_id = _resolve_steam_id()
        last_code = cfg.get("last_sharecode", "")
        player_name = cfg.get("player_name", "")
        demo_folder = cfg.get("demo_folder", "")

        if not api_key or not auth_token or not steam_id:
            def err():
                missing = []
                if not api_key:
                    missing.append("Steam API Key")
                if not auth_token:
                    missing.append("CS2 Auth Token")
                if not steam_id:
                    missing.append("Steam ID")
                yield f"data: {json.dumps({'type': 'error', 'message': 'Fehlende Konfiguration: ' + ', '.join(missing) + '. Bitte in Einstellungen eintragen.'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        if not last_code:
            def err():
                yield f"data: {json.dumps({'type': 'error', 'message': 'Kein Start-Code gesetzt. Bitte zuerst einen Match Share-Code manuell analysieren oder unter Share-Code einfuegen.'})}\n\n"
            return Response(err(), mimetype="text/event-stream")

        def _get_analyzed_demos() -> set[str]:
            """Return set of demo filenames already analyzed (from exports)."""
            vault_path = cfg.get("obsidian_vault_path", "")
            subfolder = cfg.get("coach_subfolder", "CS2-Coach")
            if not vault_path:
                return set()
            export_dir = Path(vault_path) / subfolder / "exports"
            if not export_dir.exists():
                return set()
            analyzed = set()
            for f in export_dir.glob("*_coach.json"):
                try:
                    data = json.loads(f.read_text(encoding="utf-8"))
                    src = data.get("match", {}).get("demo_file", "")
                    if src:
                        analyzed.add(Path(src).name)
                except (json.JSONDecodeError, OSError):
                    pass
            return analyzed

        def generate():
            analyzed = _get_analyzed_demos()
            success_count = 0
            demos_to_analyze = []  # (label, path)
            latest_code = last_code

            # Phase 1: Check Steam API for new matches (signal only — share code
            # match_ids use a different ID space than demo filenames/GCPD)
            yield f"data: {json.dumps({'type': 'status', 'message': 'Pruefe auf neue Matches via Steam API...'})}\n\n"

            new_codes = []
            try:
                new_codes = fetch_all_new_codes(api_key, steam_id, auth_token, last_code)
            except Exception as e:
                yield f"data: {json.dumps({'type': 'status', 'message': f'Steam API: {e}'})}\n\n"

            if new_codes:
                yield f"data: {json.dumps({'type': 'status', 'message': f'{len(new_codes)} neue Matches erkannt!'})}\n\n"
                latest_code = new_codes[-1]
            else:
                yield f"data: {json.dumps({'type': 'status', 'message': 'Keine neuen Codes via API.'})}\n\n"

            # Phase 2: Download all unanalyzed demos from GCPD (if Steam logged in)
            steam_session = load_steam_session()
            if steam_session:
                yield f"data: {json.dumps({'type': 'status', 'message': 'Steam-Session aktiv — pruefe GCPD fuer herunterladbare Demos...'})}\n\n"

                gcpd_msgs = []
                gcpd_demos = fetch_gcpd_demo_urls(
                    steam_session, steam_id,
                    on_status=lambda msg: gcpd_msgs.append(msg),
                )
                for msg in gcpd_msgs:
                    yield f"data: {json.dumps({'type': 'status', 'message': msg})}\n\n"

                # Determine download destination
                dl_folder = demo_folder if demo_folder and Path(demo_folder).is_dir() else None
                if not dl_folder:
                    replay_dirs = find_cs2_replays_folders()
                    if replay_dirs:
                        dl_folder = str(replay_dirs[0])
                    else:
                        dl_folder = str(Path(__file__).resolve().parent.parent.parent / "demos")
                        Path(dl_folder).mkdir(exist_ok=True)

                downloaded_count = 0
                for demo_info in gcpd_demos:
                    # Check if already analyzed (match by reservation ID in filename)
                    dem_prefix = f"match730_{str(demo_info['match_id']).zfill(21)}"
                    if any(dem_prefix in a for a in analyzed):
                        continue

                    dl_msgs = []
                    dem_path = download_demo_bz2(
                        demo_info["url"], dl_folder,
                        match_date=demo_info.get("date", ""),
                        on_status=lambda msg: dl_msgs.append(msg),
                    )
                    for msg in dl_msgs:
                        yield f"data: {json.dumps({'type': 'status', 'message': msg})}\n\n"

                    if dem_path and dem_path.name not in analyzed:
                        demos_to_analyze.append(("GCPD", dem_path))
                        downloaded_count += 1

                if downloaded_count:
                    yield f"data: {json.dumps({'type': 'status', 'message': f'{downloaded_count} Demos von Valve heruntergeladen!'})}\n\n"
                elif gcpd_demos:
                    yield f"data: {json.dumps({'type': 'status', 'message': 'Alle GCPD-Demos bereits vorhanden oder analysiert.'})}\n\n"

            # Phase 3: Scan local demo folders for unanalyzed demos
            search_dirs = []
            if demo_folder and Path(demo_folder).is_dir():
                search_dirs.append(Path(demo_folder))
            for rdir in find_cs2_replays_folders():
                if rdir not in search_dirs:
                    search_dirs.append(rdir)

            already_queued = {p.name for _, p in demos_to_analyze}
            for d in search_dirs:
                for f in sorted(d.glob("*.dem"), key=lambda p: p.stat().st_mtime, reverse=True):
                    if f.stat().st_size > 1_000_000 and f.name not in analyzed and f.name not in already_queued:
                        demos_to_analyze.append(("lokal", f))
                        already_queued.add(f.name)

            local_count = sum(1 for src, _ in demos_to_analyze if src == "lokal")
            if local_count:
                yield f"data: {json.dumps({'type': 'status', 'message': f'{local_count} unanalysierte Demos im lokalen Ordner gefunden!'})}\n\n"

            # Phase 4: Analyze all found demos
            # Phase 4: Analyze all found demos
            total_to_analyze = len(demos_to_analyze)

            if total_to_analyze == 0:
                yield f"data: {json.dumps({'type': 'done', 'message': 'Keine neuen Demos zum Analysieren gefunden.', 'count': 0})}\n\n"
            else:
                yield f"data: {json.dumps({'type': 'init', 'total': total_to_analyze, 'message': f'{total_to_analyze} Demos werden analysiert...'})}\n\n"

            for idx, (source, dem_path) in enumerate(demos_to_analyze):
                current = idx + 1
                yield f"data: {json.dumps({'type': 'status', 'message': f'Analysiere {current}/{total_to_analyze}: {dem_path.name} ({source})...'})}\n\n"
                try:
                    result = parse_demo(str(dem_path), player_name, steam_id)
                    report = generate_report(result)
                    vault_path = cfg.get("obsidian_vault_path", "")
                    sub = cfg.get("coach_subfolder", "CS2-Coach")
                    if vault_path:
                        export_match(result, report, vault_path, sub)
                    _post_discord(cfg.get("discord_webhook", ""), result, cfg)

                    s = result.player_stats
                    result_str = result.result_str
                    yield f"data: {json.dumps({'type': 'result', 'current': current, 'total': total_to_analyze, 'filename': dem_path.name, 'source': source, 'map': result.map_name, 'score': f'{result.score_team1}:{result.score_team2}', 'result_str': result_str, 'rating': result.rating, 'kills': s.kills, 'deaths': s.deaths})}\n\n"
                    success_count += 1
                except Exception as e:
                    yield f"data: {json.dumps({'type': 'error_item', 'current': current, 'total': total_to_analyze, 'filename': dem_path.name, 'message': str(e)})}\n\n"

            # Save the latest share code for next sync
            if latest_code != last_code:
                cfg["last_sharecode"] = latest_code
                try:
                    _write_config(dict(cfg))
                except Exception:
                    pass

            if total_to_analyze > 0:
                yield f"data: {json.dumps({'type': 'done', 'message': f'{success_count} Matches analysiert', 'count': success_count})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/api/set-last-sharecode", methods=["POST"])
    def set_last_sharecode():
        """Set the starting share code for auto-sync."""
        code = request.form.get("code", "").strip()
        from ..sharecode import validate_sharecode
        if not code or not validate_sharecode(code):
            return jsonify({"error": "Ungueltiger Share-Code"}), 400
        cfg["last_sharecode"] = code
        try:
            _write_config(dict(cfg))
        except Exception:
            pass
        return jsonify({"ok": True, "code": code})

    @app.route("/api/steam-qr-begin", methods=["POST"])
    def api_steam_qr_begin():
        """QR-Anmeldung starten und den Code als SVG zurueckgeben."""
        from ..sharecode import steam_login_qr_begin, SteamLoginError
        try:
            data = steam_login_qr_begin()
        except SteamLoginError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": f"Steam nicht erreichbar: {e}"}), 502
        data["svg"] = _qr_svg(data["challenge_url"])
        return jsonify(data)

    @app.route("/api/steam-qr-poll", methods=["POST"])
    def api_steam_qr_poll():
        """Status der QR-Anmeldung abfragen."""
        from ..sharecode import steam_login_qr_poll, SteamLoginError
        body = request.get_json(silent=True) or {}
        client_id = str(body.get("client_id", ""))
        request_id = str(body.get("request_id", ""))
        if not client_id or not request_id:
            return jsonify({"error": "client_id und request_id erforderlich"}), 400
        try:
            result = steam_login_qr_poll(client_id, request_id)
        except SteamLoginError as e:
            return jsonify({"error": str(e)}), 400
        except Exception as e:
            return jsonify({"error": f"Steam nicht erreichbar: {e}"}), 502

        # Steam rotiert den Code waehrend des Wartens
        if result.get("challenge_url"):
            result["svg"] = _qr_svg(result["challenge_url"])
        if result.get("status") == "ok" and result.get("steamid"):
            # SteamID nur uebernehmen, wenn noch keine hinterlegt ist
            if not cfg.get("steam_id"):
                cfg["steam_id"] = result["steamid"]
                _write_config(cfg)
        return jsonify(result)

    @app.route("/api/steam-login", methods=["POST"])
    def steam_login_api():
        """Authenticate to Steam for automatic demo downloads."""
        from ..sharecode import steam_login, Steam2FARequired, SteamEmailCodeRequired, SteamLoginError
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "").strip()
        twofactor = request.form.get("twofactor", "").strip()
        email_code = request.form.get("email_code", "").strip()

        if not username or not password:
            return jsonify({"error": "Benutzername und Passwort erforderlich."}), 400

        try:
            steam_login(username, password, twofactor_code=twofactor, email_code=email_code)
            # Save username in config (password is NOT saved)
            cfg["steam_username"] = username
            try:
                _write_config(dict(cfg))
            except Exception:
                pass
            return jsonify({"ok": True, "message": "Steam-Login erfolgreich!"})
        except Steam2FARequired:
            return jsonify({"error": "Steam Guard 2FA-Code erforderlich.", "need_2fa": True}), 401
        except SteamEmailCodeRequired:
            return jsonify({"error": "Steam Guard E-Mail-Code erforderlich. Pruefe deine E-Mails.", "need_email": True}), 401
        except SteamLoginError as e:
            return jsonify({"error": str(e)}), 401
        except Exception as e:
            return jsonify({"error": f"Login fehlgeschlagen: {e}"}), 401

    @app.route("/api/steam-logout", methods=["POST"])
    def steam_logout_api():
        """Clear stored Steam session."""
        from ..sharecode import clear_steam_session
        clear_steam_session()
        return jsonify({"ok": True})

    @app.route("/api/steam-status")
    def steam_status_api():
        """Check if Steam session is active.

        is_steam_logged_in() laedt die Sitzung und erneuert dabei bei Bedarf
        den Zugriffstoken; steam_session_status() liest nur die Datei und
        liefert die Laufzeiten fuer die Anzeige.
        """
        from ..sharecode import is_steam_logged_in, steam_session_status
        logged_in = is_steam_logged_in()
        st = steam_session_status()
        return jsonify({
            "logged_in": logged_in,
            "username": cfg.get("steam_username", ""),
            "days_left": st.get("days_left", 0),
            "access_hours_left": st.get("access_hours_left", 0),
        })

    @app.route("/api/steam-gcpd-debug")
    def steam_gcpd_debug():
        """Debug endpoint: show raw GCPD AJAX response for diagnosing demo download."""
        from ..sharecode import load_steam_session
        import re as _re

        session = load_steam_session()
        if not session:
            return jsonify({"error": "Nicht eingeloggt"}), 401

        steam_id = _resolve_steam_id()
        tab = request.args.get("tab", "matchhistorypremier")

        base_url = "https://steamcommunity.com"
        profile_url = f"{base_url}/profiles/{steam_id}/gcpd/730" if steam_id else f"{base_url}/my/gcpd/730"
        page_url = f"{profile_url}?tab={tab}"

        try:
            resp = session.get(page_url, timeout=20, allow_redirects=True)
            html = resp.text
            gcpd_base = resp.url.split("?")[0]

            result = {
                "initial_url": page_url,
                "final_url": resp.url,
                "status": resp.status_code,
                "page_size": len(html),
                "found_personal_data": None,
                "continue_token": None,
                "session_id": None,
                "initial_demo_urls": [],
                "ajax_response_preview": None,
                "ajax_demo_urls": [],
                "ajax_status": None,
            }

            # Extract key variables from initial page
            fpd = _re.search(r"g_bFoundPersonalData\s*=\s*(\d+)", html)
            if fpd:
                result["found_personal_data"] = int(fpd.group(1))

            cont_m = _re.search(r"g_sGcContinueToken\s*=\s*['\"]([^'\"]*)['\"]", html)
            sess_m = _re.search(r"g_sessionID\s*=\s*['\"]([^'\"]*)['\"]", html)

            # Fallback: get sessionid from cookies if not in page JS
            result["cookie_sessionid"] = session.cookies.get("sessionid", domain="steamcommunity.com")

            if cont_m:
                result["continue_token"] = cont_m.group(1)
            if sess_m:
                result["session_id"] = sess_m.group(1)

            # Check for demo URLs in initial page
            from ..sharecode import _GCPD_DEMO_URL_RE
            for m in _GCPD_DEMO_URL_RE.finditer(html):
                result["initial_demo_urls"].append(m.group(1))

            # Try AJAX call
            if result["continue_token"] and result["session_id"]:
                ajax_url = (
                    f"{gcpd_base}?tab={tab}"
                    f"&continue_token={result['continue_token']}"
                    f"&sessionid={result['session_id']}"
                    f"&ajax=1"
                )
                aresp = session.get(
                    ajax_url, timeout=20,
                    headers={
                        "X-Requested-With": "XMLHttpRequest",
                        "Referer": f"{gcpd_base}?tab={tab}",
                        "Accept": "text/html, */*; q=0.01",
                    },
                )
                result["ajax_status"] = aresp.status_code
                ajax_text = aresp.text
                result["ajax_response_length"] = len(ajax_text)

                # Parse JSON response and extract HTML
                search_text = ajax_text
                try:
                    jdata = aresp.json()
                    result["ajax_is_json"] = True
                    result["ajax_json_keys"] = list(jdata.keys()) if isinstance(jdata, dict) else "not_dict"
                    if isinstance(jdata, dict):
                        html_part = jdata.get("html", jdata.get("results_html", ""))
                        if html_part:
                            search_text = html_part
                        result["ajax_continue_token"] = jdata.get("continue_token", "")
                except ValueError:
                    result["ajax_is_json"] = False

                result["ajax_response_preview"] = search_text[:2000]

                for m in _GCPD_DEMO_URL_RE.finditer(search_text):
                    result["ajax_demo_urls"].append(m.group(1))

            return jsonify(result)
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/achievements")
    def achievements():
        exports = _get_exports(cfg)
        ach_data = _build_achievements(exports, cfg)
        return render_template("achievements.html", ach=ach_data, config=cfg)

    @app.route("/maps")
    def maps():
        exports = _get_exports(cfg)
        map_stats = _get_map_stats(exports)
        veto = _build_map_veto(map_stats, exports)
        mastery = _build_map_mastery(exports, map_stats)
        return render_template("maps.html", map_stats=map_stats, veto=veto, mastery=mastery, config=cfg)

    @app.route("/briefing")
    @app.route("/briefing/<map_name>")
    def briefing(map_name=None):
        exports = _get_exports(cfg)
        map_stats = _get_map_stats(exports)
        brief = _build_briefing(map_name, exports, map_stats)
        return render_template("briefing.html", brief=brief, map_stats=map_stats, config=cfg)

    @app.route("/warmup")
    def warmup():
        exports = _get_exports(cfg)
        map_stats = _get_map_stats(exports)
        wu_data = _build_warmup(exports, map_stats)
        return render_template("warmup.html", wu=wu_data, config=cfg)

    @app.route("/highlights")
    def highlights():
        hl_data = _build_highlights(cfg)
        return render_template("highlights.html", hl=hl_data, config=cfg)

    @app.route("/habits")
    def habits():
        exports = _get_exports(cfg)
        habit_data = _build_habit_tracker(exports)
        return render_template("habits.html", habits=habit_data, config=cfg)

    @app.route("/nemesis")
    def nemesis():
        nem_data = _build_nemesis(cfg)
        return render_template("nemesis.html", nem=nem_data, config=cfg)

    @app.route("/scout")
    def scout():
        scout_data = _build_scout_data(cfg)
        return render_template("scout.html", scout=scout_data, config=cfg)

    @app.route("/practice")
    def practice():
        pdata = build_practice_data(cfg)
        # Auto-detect CS2 cfg path from demo_folder
        demo_folder = cfg.get("demo_folder", "")
        default_cfg_path = ""
        if demo_folder:
            csgo_cfg = Path(demo_folder).parent / "cfg"
            if csgo_cfg.exists():
                default_cfg_path = str(csgo_cfg)
        pdata["default_cfg_path"] = cfg.get("practice_cfg_path", "") or default_cfg_path
        return render_template("practice.html", pdata=pdata, config=cfg)

    @app.route("/practice/generate", methods=["POST"])
    def practice_generate():
        """Generate practice .cfg files into docker/cfg/coach/ + custom path."""
        positions = _load_positions(cfg)
        if not positions:
            flash("Keine Positionsdaten vorhanden.", "error")
            return redirect(url_for("practice"))

        # Primary output: docker/cfg/ (or practice_cfg_path if set)
        practice_base = cfg.get("practice_cfg_path", "")
        if practice_base and Path(practice_base).is_dir():
            docker_cfg = Path(practice_base)
        else:
            docker_cfg = Path(__file__).parent.parent.parent / "docker" / "cfg"
        coach_dir = docker_cfg / "coach"
        coach_dir.mkdir(parents=True, exist_ok=True)

        # Get custom output path from form
        custom_path = request.form.get("cfg_path", "").strip()
        if custom_path:
            cfg["practice_cfg_path"] = custom_path
            _write_config(dict(cfg))

        # Resolve custom output coach subfolder
        output_coach = None
        if custom_path:
            p = Path(custom_path)
            if p.exists() and p.is_dir():
                output_coach = p / "coach"
                output_coach.mkdir(exist_ok=True)

        def _write(dir_path, filename, content):
            """Write cfg to coach_dir and optionally output_coach."""
            (dir_path / filename).write_text(content, encoding="utf-8")
            if output_coach:
                (output_coach / filename).write_text(content, encoding="utf-8")

        generated = []
        map_names = []
        for map_name, pos_data in positions.items():
            if len(pos_data["kills"]) + len(pos_data["deaths"]) < 5:
                continue
            mn = map_name.lower()
            map_names.append(map_name)

            # 5 modes per map
            _write(coach_dir, f"practice_{mn}.cfg",
                   generate_practice_cfg(map_name, pos_data))
            _write(coach_dir, f"retake_{mn}.cfg",
                   generate_retake_cfg(map_name, pos_data))
            _write(coach_dir, f"spray_{mn}.cfg",
                   generate_spray_cfg(map_name, pos_data))
            _write(coach_dir, f"challenge_{mn}.cfg",
                   generate_challenge_cfg(map_name, pos_data))
            generated.extend([
                f"practice_{mn}", f"retake_{mn}",
                f"spray_{mn}", f"challenge_{mn}",
            ])

        # Utility (map-independent)
        _write(coach_dir, "utility.cfg", generate_utility_cfg())
        generated.append("utility")

        # Main practice.cfg — menu with all modes
        main_lines = [
            '// CS2 Coach — Practice Loader',
            '// exec coach/practice', '',
            'sv_cheats 1', 'mp_warmup_end', 'mp_freezetime 0',
            'mp_roundtime 60', 'mp_roundtime_defuse 60',
            'mp_buy_anywhere 1', 'mp_buytime 9999',
            'mp_startmoney 65535', 'mp_maxmoney 65535',
            'mp_free_armor 1', 'sv_infinite_ammo 1',
            'mp_autoteambalance 0', 'mp_limitteams 0',
            'bot_quota 0', 'bot_kick', '',
            'echo ""',
            'echo "══════════════════════════════════════"',
            'echo " CS2 Coach Practice Server"', 'echo ""',
        ]
        for mn in sorted(map_names):
            mnl = mn.lower()
            main_lines.append(f'echo " {mn}:"')
            main_lines.append(f'echo "   exec coach/practice_{mnl}   (Prefire)"')
            main_lines.append(f'echo "   exec coach/retake_{mnl}     (Retake)"')
            main_lines.append(f'echo "   exec coach/spray_{mnl}      (Spray)"')
            main_lines.append(f'echo "   exec coach/challenge_{mnl}  (Challenge)"')
        main_lines.extend([
            'echo ""',
            'echo " Global:"',
            'echo "   exec coach/utility   (Grenades)"',
            'echo "   exec coach/warmup    (Warmup)"',
            'echo "══════════════════════════════════════"',
            'echo ""',
        ])
        _write(coach_dir, "practice.cfg", "\n".join(main_lines))
        generated.append("practice")

        # Warmup config
        _write(coach_dir, "warmup.cfg", generate_warmup_cfg(positions))
        generated.append("warmup")

        # Server.cfg for Docker container (goes to docker/cfg/ root)
        (docker_cfg / "server.cfg").write_text(
            generate_server_cfg(), encoding="utf-8")
        generated.append("server")

        dest = str(output_coach or coach_dir)
        flash(f"{len(generated)} Configs gespeichert → {dest}", "success")
        return redirect(url_for("practice"))

    @app.route("/api/practice-plan", methods=["POST"])
    def api_practice_plan():
        """AI-driven config adjustment — analyzes data, regenerates cfgs."""
        pdata = build_practice_data(cfg)
        if not pdata.get("has_data"):
            return jsonify({"error": "Keine Daten"}), 400

        provider = cfg.get("ai_provider", "ollama")
        context = PRACTICE_PLAN_SYSTEM + "\n\n" + build_practice_context(pdata["maps"])
        prompt = (
            "Analysiere meine Spielerdaten und erstelle map_overrides "
            "um meine Practice-Server-Configs individuell anzupassen."
        )

        try:
            if provider == "gemini":
                api_key = cfg.get("gemini_api_key", "")
                if not api_key:
                    return jsonify({"error": "Kein Gemini API Key"}), 400
                model = cfg.get("ai_model", "") or "gemini-2.0-flash"
                raw = call_gemini(prompt, context, api_key, model)
            else:
                ollama_url = cfg.get("ollama_url", "http://localhost:11434")
                model = cfg.get("ai_model", "") or "llama3.1:8b"
                raw = call_ollama(prompt, context, ollama_url, model)

            if raw.startswith("**Fehler:**"):
                return jsonify({"error": raw}), 500

            # Parse JSON from response (strip markdown fences if present)
            cleaned = raw.strip()
            if cleaned.startswith("```"):
                cleaned = cleaned.split("\n", 1)[-1]
            if cleaned.endswith("```"):
                cleaned = cleaned.rsplit("```", 1)[0]
            cleaned = cleaned.strip()

            plan = json.loads(cleaned)

            # ── Apply overrides: regenerate cfgs and write to disk ──
            map_overrides = plan.get("map_overrides", {})
            positions = _load_positions(cfg)
            changed_cfgs = []

            if map_overrides and positions:
                # Case-insensitive map name lookup
                pos_lookup = {k.lower(): (k, v) for k, v in positions.items()}

                docker_cfg = Path(__file__).parent.parent.parent / "docker" / "cfg"
                coach_dir = docker_cfg / "coach"
                coach_dir.mkdir(parents=True, exist_ok=True)

                custom_path = cfg.get("practice_cfg_path", "")
                output_coach = None
                if custom_path:
                    p = Path(custom_path)
                    if p.exists() and p.is_dir():
                        output_coach = p / "coach"
                        output_coach.mkdir(exist_ok=True)

                def _write(filename, content):
                    (coach_dir / filename).write_text(content, encoding="utf-8")
                    if output_coach:
                        (output_coach / filename).write_text(content, encoding="utf-8")

                normalized_overrides = {}
                for ai_map_name, modes in map_overrides.items():
                    match = pos_lookup.get(ai_map_name.lower())
                    if not match:
                        continue
                    map_name, pos_data = match
                    mn = map_name.lower()
                    normalized_overrides[map_name] = modes

                    if "prefire" in modes:
                        _write(f"practice_{mn}.cfg",
                               generate_practice_cfg(map_name, pos_data,
                                                     overrides=modes["prefire"]))
                        changed_cfgs.append(f"practice_{mn}")
                    if "retake" in modes:
                        _write(f"retake_{mn}.cfg",
                               generate_retake_cfg(map_name, pos_data,
                                                   overrides=modes["retake"]))
                        changed_cfgs.append(f"retake_{mn}")
                    if "spray" in modes:
                        _write(f"spray_{mn}.cfg",
                               generate_spray_cfg(map_name, pos_data,
                                                  overrides=modes["spray"]))
                        changed_cfgs.append(f"spray_{mn}")
                    if "challenge" in modes:
                        _write(f"challenge_{mn}.cfg",
                               generate_challenge_cfg(map_name, pos_data,
                                                      overrides=modes["challenge"]))
                        changed_cfgs.append(f"challenge_{mn}")

                plan["map_overrides"] = normalized_overrides
            plan["changed_cfgs"] = changed_cfgs
            return jsonify(plan)
        except json.JSONDecodeError:
            return jsonify({
                "analysis": raw[:500],
                "map_overrides": {},
                "focus_mode": {},
                "routine": [],
                "total_time": "?",
                "tips": [],
                "changed_cfgs": [],
            })
        except Exception as e:
            return jsonify({"error": str(e)}), 500

    @app.route("/momentum")
    def momentum():
        # Entfernt 2026-11-16 - ueberschnitt sich mit /tilt
        return redirect(url_for("tilt"))

    @app.route("/teammates")
    def teammates():
        tm_data = _build_teammates(cfg)
        return render_template("teammates.html", tm=tm_data, config=cfg)

    @app.route("/leaderboard")
    def leaderboard():
        lb_data = _build_leaderboard(cfg)
        return render_template("leaderboard.html", lb=lb_data, config=cfg)

    @app.route("/h2h")
    def h2h():
        target_sid = request.args.get("vs", "")
        h2h_data = _build_h2h(cfg, target_sid)
        return render_template("h2h.html", h2h=h2h_data, config=cfg)

    @app.route("/clutches")
    def clutches():
        cl_data = _build_clutch_analysis(cfg)
        return render_template("clutches.html", cl=cl_data, config=cfg)

    @app.route("/mechanics")
    def mechanics():
        mech_data = _build_mechanics(cfg)
        return render_template("mechanics.html", mech=mech_data, config=cfg)

    @app.route("/rounds")
    def rounds():
        rd_data = _build_round_timeline(cfg)
        return render_template("rounds.html", rd=rd_data, config=cfg)

    @app.route("/pistol")
    def pistol():
        pdata = _build_pistol_analysis(cfg)
        return render_template("pistol.html", p=pdata, config=cfg)

    @app.route("/tilt")
    def tilt():
        tilt_data = _build_tilt_analysis(cfg)
        return render_template("tilt.html", t=tilt_data, config=cfg)

    @app.route("/role")
    def role():
        role_data = _build_role_detection(cfg)
        return render_template("role.html", r=role_data, config=cfg)

    @app.route("/predict")
    def predict():
        pred_data = _build_opponent_prediction(cfg)
        return render_template("predict.html", p=pred_data, config=cfg)

    @app.route("/deaths")
    def deaths():
        death_data = _build_death_analysis(cfg)
        return render_template("deaths.html", da=death_data, config=cfg)

    @app.route("/inventory")
    def inventory():
        steam_id = cfg.get("steam_id", "")
        inv = _fetch_steam_inventory(steam_id) if steam_id else {"all_items": [], "total": 0, "groups": {}}
        return render_template("inventory.html", inv=inv, config=cfg)

    @app.route("/inventory/export")
    def inventory_export():
        steam_id = cfg.get("steam_id", "")
        inv = _fetch_steam_inventory(steam_id) if steam_id else {"all_items": [], "total": 0, "groups": {}}
        lines = [f"CS2 Inventar - {cfg.get('player_name', steam_id)}", f"Insgesamt: {inv['total']} Items", "=" * 60, ""]
        for cat, items in sorted(inv["groups"].items()):
            lines.append(f"\n--- {cat} ({len(items)}) ---")
            for item in items:
                lines.append(f"  {item['name']}  [{item['type']}]")
        text = "\n".join(lines)
        return Response(text, mimetype="text/plain",
                        headers={"Content-Disposition": "attachment; filename=cs2_inventar.txt"})

    @app.route("/status")
    def status():
        from .. import health
        current = load_config()
        return render_template(
            "status.html", checks=health.run_checks(current, _cfg_path()),
            webhook_set=bool(current.get("health_webhook") or current.get("discord_webhook")),
            config=current)

    from .upload_page import create_blueprint as _upload_bp
    app.register_blueprint(_upload_bp(load_config, lambda: _cfg_path()))
    from .daily_briefing import create_blueprint as _daily_bp
    app.register_blueprint(_daily_bp(load_config, lambda: _cfg_path()))
    from .server_board import create_blueprint as _server_bp
    app.register_blueprint(_server_bp(lambda: CONFIG_PATH, load_config))
    from .training_page import create_blueprint as _training_bp
    app.register_blueprint(_training_bp(load_config, lambda: _cfg_path()))
    from .live_page import create_blueprint as _live_bp
    app.register_blueprint(_live_bp(load_config, lambda: _cfg_path()))
    from .lineups_page import create_blueprint as _lineups_bp
    app.register_blueprint(_lineups_bp(load_config, lambda: _cfg_path()))
    from .levers_page import create_blueprint as _levers_bp
    app.register_blueprint(_levers_bp(load_config, lambda: _cfg_path()))
    from .moments_page import create_blueprint as _moments_bp
    app.register_blueprint(_moments_bp(load_config, lambda: _cfg_path()))
    from .round3d_page import create_blueprint as _round3d_bp
    app.register_blueprint(_round3d_bp(load_config, lambda: _cfg_path()))
    from .aim_profile_page import create_blueprint as _aim_bp
    app.register_blueprint(_aim_bp(load_config, lambda: _cfg_path()))
    from .users_page import create_blueprint as _users_bp
    app.register_blueprint(_users_bp(lambda: CONFIG_PATH))
    from .steam_openid import create_blueprint as _steam_bp
    app.register_blueprint(_steam_bp(lambda: CONFIG_PATH, _read_base_config))

    @app.route("/settings")
    def settings():
        # Always reload config from disk
        current = load_config()
        # Count exports
        vault_path = current.get("obsidian_vault_path", "")
        subfolder = current.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports" if vault_path else None
        export_count = len(list(export_dir.glob("*_coach.json"))) if export_dir and export_dir.exists() else 0
        notes_dir = Path(vault_path) / subfolder if vault_path else None
        notes_count = len(list(notes_dir.glob("*.md"))) if notes_dir and notes_dir.exists() else 0
        # Count pycache
        project_root = Path(__file__).parent.parent.parent
        pycache_dirs = list(project_root.rglob("__pycache__"))
        pyc_count = sum(len(list(d.glob("*.pyc"))) for d in pycache_dirs)
        return render_template(
            "settings.html",
            config=current,
            config_path=str(CONFIG_PATH),
            export_count=export_count,
            notes_count=notes_count,
            pyc_count=pyc_count,
            pycache_count=len(pycache_dirs),
            auth_enabled=auth.is_enabled(CONFIG_PATH),
            auth_env_managed=bool(os.environ.get("CS2COACH_PASSWORD")),
        )

    @app.route("/settings/save", methods=["POST"])
    def settings_save():
        # Start from the existing config so keys this form does not manage
        # (auth block, future additions) survive a save.
        new_cfg = dict(cfg)
        new_cfg.update({
            "obsidian_vault_path": request.form.get("obsidian_vault_path", "").strip(),
            "coach_subfolder": request.form.get("coach_subfolder", "CS2-Coach").strip(),
            "player_name": request.form.get("player_name", "").strip(),
            "steam_id": request.form.get("steam_id", "").strip(),
            "demo_folder": request.form.get("demo_folder", "").strip(),
            "language": request.form.get("language", "de").strip(),
            "discord_webhook": request.form.get("discord_webhook", "").strip(),
            "telegram_bot_token": request.form.get("telegram_bot_token", cfg.get("telegram_bot_token", "")).strip(),
            "public_url": request.form.get("public_url", cfg.get("public_url", "")).strip(),
            "steam_api_key": request.form.get("steam_api_key", "").strip(),
            "cs2_auth_token": request.form.get("cs2_auth_token", "").strip(),
            "last_sharecode": cfg.get("last_sharecode", ""),
            "ai_provider": request.form.get("ai_provider", cfg.get("ai_provider", "ollama")).strip(),
            "gemini_api_key": request.form.get("gemini_api_key", cfg.get("gemini_api_key", "")).strip(),
            "ollama_url": request.form.get("ollama_url", cfg.get("ollama_url", "http://localhost:11434")).strip(),
            "ai_model": request.form.get("ai_model", cfg.get("ai_model", "")).strip(),
        })
        _write_config(new_cfg)
        # Reload into running app
        cfg.clear()
        cfg.update(new_cfg)
        flash("Einstellungen gespeichert.", "success")
        return redirect(url_for("settings"))

    @app.route("/settings/password", methods=["POST"])
    def settings_password():
        current = request.form.get("current_password", "")
        new_pw = request.form.get("new_password", "")
        confirm = request.form.get("confirm_password", "")

        if os.environ.get("CS2COACH_PASSWORD"):
            flash("Passwort wird per CS2COACH_PASSWORD gesetzt und kann hier nicht geaendert werden.", "error")
            return redirect(url_for("settings"))

        # Changing an existing password requires the old one.
        if auth.is_enabled(CONFIG_PATH) and not auth.verify_password(CONFIG_PATH, current):
            flash("Aktuelles Passwort ist falsch.", "error")
            return redirect(url_for("settings"))

        if new_pw == "":
            # Empty new password turns the protection off again.
            cfg.pop("auth", None)
            _write_config(cfg)
            session.clear()
            flash("Passwortschutz deaktiviert.", "success")
            return redirect(url_for("settings"))

        if len(new_pw) < 6:
            flash("Passwort muss mindestens 6 Zeichen haben.", "error")
            return redirect(url_for("settings"))
        if new_pw != confirm:
            flash("Passwoerter stimmen nicht ueberein.", "error")
            return redirect(url_for("settings"))

        cfg["auth"] = {"password_hash": auth.hash_password(new_pw)}
        _write_config(cfg)
        session["authenticated"] = True
        session.permanent = True
        flash("Passwort gesetzt. Die App ist jetzt geschuetzt.", "success")
        return redirect(url_for("settings"))

    @app.route("/settings/clear-cache", methods=["POST"])
    def settings_clear_cache():
        project_root = Path(__file__).parent.parent.parent
        cleared = 0
        for d in project_root.rglob("__pycache__"):
            shutil.rmtree(d, ignore_errors=True)
            cleared += 1
        flash(f"{cleared} __pycache__-Ordner geloescht. Neustart empfohlen.", "success")
        return redirect(url_for("settings"))

    @app.route("/settings/reset-exports", methods=["POST"])
    def settings_reset_exports():
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        if not vault_path:
            flash("Kein Vault-Pfad konfiguriert.", "error")
            return redirect(url_for("settings"))
        removed = 0
        export_dir = Path(vault_path) / subfolder / "exports"
        if export_dir.exists():
            for f in export_dir.glob("*_coach.json"):
                f.unlink()
                removed += 1
        flash(f"{removed} Export-Dateien geloescht.", "success")
        return redirect(url_for("settings"))

    @app.route("/settings/reset-notes", methods=["POST"])
    def settings_reset_notes():
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        if not vault_path:
            flash("Kein Vault-Pfad konfiguriert.", "error")
            return redirect(url_for("settings"))
        removed = 0
        notes_dir = Path(vault_path) / subfolder
        if notes_dir.exists():
            for f in notes_dir.glob("*.md"):
                f.unlink()
                removed += 1
        flash(f"{removed} Obsidian-Notizen geloescht.", "success")
        return redirect(url_for("settings"))

    @app.route("/settings/reset-all", methods=["POST"])
    def settings_reset_all():
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        removed = 0
        if vault_path:
            base = Path(vault_path) / subfolder
            for subdir in ["exports", "matches", "concepts"]:
                d = base / subdir
                if d.exists():
                    for f in d.iterdir():
                        if f.is_file():
                            f.unlink()
                            removed += 1
        # Also clear pycache
        project_root = Path(__file__).parent.parent.parent
        for d in project_root.rglob("__pycache__"):
            shutil.rmtree(d, ignore_errors=True)
        flash(f"Komplett-Reset: {removed} Dateien + __pycache__ geloescht.", "success")
        return redirect(url_for("settings"))

    @app.route("/zones")
    def zones():
        zone_data = _build_zone_analysis(cfg)
        return render_template("zones.html", zd=zone_data, config=cfg)

    @app.route("/team")
    def team():
        team_data = _build_team_analysis(cfg)
        return render_template("team.html", td=team_data, config=cfg)

    @app.route("/motor")
    def motor():
        motor_data = _build_motor_skills(cfg)
        return render_template("motor.html", ms=motor_data, config=cfg)

    @app.route("/export/csv")
    def export_csv():
        import csv
        import io
        exports = _get_exports(cfg)
        if not exports:
            flash("Keine Daten zum Exportieren.", "error")
            return redirect(url_for("settings"))

        buf = io.StringIO()
        fields = [
            "date", "map", "result", "score", "kills", "deaths", "assists",
            "kd", "adr", "rating", "hs_pct", "kast",
            "counter_strafe", "crosshair_placement", "utility_per_round",
            "opening_kills", "opening_deaths", "trade_kills", "survival_rate",
            "clutch_wins", "clutch_attempts",
        ]
        writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for e in exports:
            writer.writerow({f: e.get(f, "") for f in fields})

        output = buf.getvalue()
        return Response(
            output,
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=cs2_coach_stats.csv"},
        )

    @app.route("/bookmarks")
    def bookmarks():
        bm_data = _build_bookmarks(cfg)
        return render_template("bookmarks.html", bm=bm_data, config=cfg)

    @app.route("/viewer")
    def viewer():
        vd = _build_viewer_data(cfg)
        return render_template("viewer.html", vd=vd, config=cfg)

    @app.route("/chat")
    def chat():
        provider = cfg.get("ai_provider", "ollama")
        ollama_url = cfg.get("ollama_url", "http://localhost:11434")
        ollama_status = check_ollama_status(ollama_url) if provider == "ollama" else {"online": False, "models": []}
        return render_template("chat.html", config=cfg,
                               ollama_status=ollama_status,
                               sessions=chat_store.list_sessions(
                                   cfg.get("obsidian_vault_path", ""),
                                   cfg.get("coach_subfolder", "CS2-Coach")))

    @app.route("/api/ai-analyze-export", methods=["POST"])
    def api_ai_analyze_export():
        """SSE endpoint: AI deep analysis of a single export."""
        data = request.get_json(silent=True) or {}
        report = data.get("report", "")
        player = data.get("player", {})
        match = data.get("match", {})

        if not report and not player:
            return jsonify({"error": "Keine Daten"}), 400

        provider = cfg.get("ai_provider", "ollama")
        player_name = player.get("name", cfg.get("player_name", ""))

        context = (
            f"Spieler: {player_name}\n"
            f"Map: {match.get('map', '?')} — {match.get('score_own', '?')}:{match.get('score_enemy', '?')} "
            f"({match.get('result', '?')})\n"
            f"K/D: {player.get('kd', '?')} | ADR: {player.get('adr', '?')} | "
            f"KAST: {player.get('kast_pct', '?')}% | Rating: {player.get('rating', '?')}\n"
            f"HS%: {player.get('hs_pct', '?')} | Accuracy: {player.get('accuracy', '?')}%\n"
            f"Opening Kills: {player.get('opening_kills', 0)} | Opening Deaths: {player.get('opening_deaths', 0)}\n"
            f"Trade Kills: {player.get('trade_kills', 0)} | Survival Rate: {player.get('survival_rate', '?')}%\n"
            f"Counter-Strafe: {player.get('counter_strafe_score', '?')} | "
            f"Utility/Runde: {player.get('utility_per_round', '?')}\n\n"
            f"--- Regelbasierter Coach-Report ---\n{report}"
        )

        prompt = (
            "Du bist ein erfahrener CS2-Coach. Analysiere dieses Match tiefgehend. "
            "Gib 3 konkrete Staerken und 3 konkrete Schwaechen basierend auf den Daten. "
            "Erstelle dann einen priorisierten Trainingsplan mit 3 Uebungen. "
            "Beziehe dich auf die tatsaechlichen Zahlen. Antworte auf Deutsch."
        )

        messages = [{"role": "user", "content": prompt}]

        def generate():
            try:
                if provider == "gemini":
                    api_key = cfg.get("gemini_api_key", "")
                    if not api_key:
                        yield f"data: {json.dumps({'text': '**Fehler:** Kein Gemini API Key konfiguriert.'})}\n\n"
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        return
                    model = cfg.get("ai_model", "") or "gemini-2.0-flash"
                    for chunk in stream_gemini(messages, context, api_key, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"
                else:
                    ollama_url = cfg.get("ollama_url", "http://localhost:11434")
                    model = cfg.get("ai_model", "")
                    if not model:
                        status = check_ollama_status(ollama_url)
                        model = status["models"][0] if status["online"] and status["models"] else "llama3.1:8b"
                    for chunk in stream_ollama(messages, context, ollama_url, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'text': f'**Fehler:** {e}'})}\n\n"
            yield f"data: {json.dumps({'done': True})}\n\n"

        return app.response_class(generate(), mimetype="text/event-stream")

    def _vault_pair():
        return (cfg.get("obsidian_vault_path", ""),
                cfg.get("coach_subfolder", "CS2-Coach"))

    @app.route("/api/chat-sessions", methods=["GET"])
    def api_chat_sessions():
        """Gespeicherte Chat-Sitzungen auflisten."""
        return jsonify({"sessions": chat_store.list_sessions(*_vault_pair())})

    @app.route("/api/chat-sessions", methods=["POST"])
    def api_chat_session_save():
        """Sitzung anlegen oder fortschreiben."""
        data = request.get_json(silent=True) or {}
        messages = data.get("messages", [])
        if not messages:
            return jsonify({"error": "Keine Nachrichten"}), 400
        vault, sub = _vault_pair()
        if not vault:
            return jsonify({"error": "Kein Vault konfiguriert"}), 400
        meta = chat_store.save_session(vault, sub, messages, data.get("id"))
        if meta is None:
            return jsonify({"error": "Speichern fehlgeschlagen"}), 500
        return jsonify(meta)

    @app.route("/api/chat-sessions/<session_id>", methods=["GET"])
    def api_chat_session_load(session_id):
        rec = chat_store.load_session(*_vault_pair(), session_id)
        if rec is None:
            return jsonify({"error": "Sitzung nicht gefunden"}), 404
        return jsonify(rec)

    @app.route("/api/chat-sessions/<session_id>", methods=["DELETE"])
    def api_chat_session_delete(session_id):
        if not chat_store.delete_session(*_vault_pair(), session_id):
            return jsonify({"error": "Sitzung nicht gefunden"}), 404
        return jsonify({"ok": True})

    @app.route("/api/chat", methods=["POST"])
    def api_chat():
        """SSE endpoint for AI coach chat streaming."""
        data = request.get_json(silent=True) or {}
        messages = data.get("messages", [])
        if not messages:
            return jsonify({"error": "Keine Nachricht"}), 400

        provider = cfg.get("ai_provider", "ollama")
        exports = _get_exports(cfg)
        context = build_player_context(exports, cfg.get("player_name", ""))

        def generate():
            try:
                if provider == "gemini":
                    api_key = cfg.get("gemini_api_key", "")
                    if not api_key:
                        yield f"data: {json.dumps({'text': '**Fehler:** Kein Gemini API Key konfiguriert. Gehe zu Einstellungen.'})}\n\n"
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        return
                    model = cfg.get("ai_model", "") or "gemini-2.0-flash"
                    for chunk in stream_gemini(messages, context, api_key, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"
                else:
                    ollama_url = cfg.get("ollama_url", "http://localhost:11434")
                    model = cfg.get("ai_model", "")
                    if not model:
                        # Auto-detect first available model
                        status = check_ollama_status(ollama_url)
                        if status["online"] and status["models"]:
                            model = status["models"][0]
                        else:
                            model = "llama3.1:8b"
                    for chunk in stream_ollama(messages, context, ollama_url, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"

                yield f"data: {json.dumps({'done': True})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'text': f'**Fehler:** {e}'})}\n\n"
                yield f"data: {json.dumps({'done': True})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/api/narrate-round", methods=["POST"])
    def api_narrate_round():
        """SSE endpoint — AI narrates a specific round with coaching advice."""
        data = request.get_json(silent=True) or {}
        filename = data.get("filename", "")
        round_num = data.get("round")
        if not filename or round_num is None:
            return jsonify({"error": "filename und round erforderlich"}), 400

        # Load the export
        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports"
        filepath = export_dir / filename
        if not filepath.resolve().is_relative_to(export_dir.resolve()) or not filepath.exists():
            return jsonify({"error": "Export nicht gefunden"}), 404

        match_data = json.loads(filepath.read_text(encoding="utf-8"))
        timeline = match_data.get("round_timeline", [])
        player = match_data.get("player", {})
        match_info = match_data.get("match", {})

        # Find the requested round
        target_round = None
        for r in timeline:
            if r.get("round") == round_num:
                target_round = r
                break
        if not target_round:
            return jsonify({"error": f"Runde {round_num} nicht gefunden"}), 404

        # Build round context for the AI
        round_ctx = _build_round_narration_context(
            target_round, round_num, timeline, player, match_info
        )

        narration_prompt = f"""Du bist ein CS2 Coach-Kommentator. Erzaehle diese Runde wie ein professioneller Analyst — lebendig, konkret, mit taktischem Einblick.

Regeln:
- Antworte auf Deutsch
- Erzaehle die Runde chronologisch, als wuerdest du ein Pro-Match analysieren
- Nenne den Spieler beim Namen
- Bewerte die Entscheidungen des Spielers (Peek-Timing, Position, Waffenwahl, Trade-Verhalten)
- Gib am Ende 1-2 konkrete Coaching-Tipps fuer genau diese Situation
- Halte die Erzaehlung unter 250 Woerter
- Nutze CS2-Terminologie (Peek, Trade, Off-Angle, Rotate, Default, etc.)

{round_ctx}"""

        messages = [{"role": "user", "content": narration_prompt}]
        provider = cfg.get("ai_provider", "ollama")

        def generate():
            try:
                if provider == "gemini":
                    api_key = cfg.get("gemini_api_key", "")
                    if not api_key:
                        yield f"data: {json.dumps({'text': '**Fehler:** Kein Gemini API Key konfiguriert.'})}\n\n"
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        return
                    model = cfg.get("ai_model", "") or "gemini-2.0-flash"
                    for chunk in stream_gemini(messages, "", api_key, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"
                else:
                    ollama_url = cfg.get("ollama_url", "http://localhost:11434")
                    model = cfg.get("ai_model", "")
                    if not model:
                        status = check_ollama_status(ollama_url)
                        if status["online"] and status["models"]:
                            model = status["models"][0]
                        else:
                            model = "llama3.1:8b"
                    for chunk in stream_ollama(messages, "", ollama_url, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"

                yield f"data: {json.dumps({'done': True})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'text': f'**Fehler:** {e}'})}\n\n"
                yield f"data: {json.dumps({'done': True})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/api/narrate-match", methods=["POST"])
    def api_narrate_match():
        """SSE endpoint — AI narrates the entire match with coaching analysis."""
        data = request.get_json(silent=True) or {}
        filename = data.get("filename", "")
        if not filename:
            return jsonify({"error": "filename erforderlich"}), 400

        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports"
        filepath = export_dir / filename
        if not filepath.resolve().is_relative_to(export_dir.resolve()) or not filepath.exists():
            return jsonify({"error": "Export nicht gefunden"}), 404

        match_data = json.loads(filepath.read_text(encoding="utf-8"))
        match_ctx = _build_match_narration_context(match_data)

        narration_prompt = f"""Du bist ein professioneller CS2 Analyst und Coach. Erzaehle dieses komplette Match wie eine Post-Match-Analyse bei einem Turnier — strukturiert, lebendig, mit taktischer Tiefe.

Regeln:
- Antworte auf Deutsch
- Nenne den Spieler beim Namen
- Strukturiere die Analyse so:
  1. **Ueberblick** — Map, Ergebnis, Rating, ein-Satz-Zusammenfassung der Performance
  2. **Erste Haelfte** — Wie lief die erste Seite? Schluesselrunden? Momentum?
  3. **Zweite Haelfte** — Seitenwechsel, wie hat sich die Performance veraendert?
  4. **Schluesselmomente** — Die 2-3 Runden die das Match entschieden haben (Hero Rounds, Throw Rounds, Clutches)
  5. **Staerken** — Was hat der Spieler gut gemacht? Konkrete Beispiele
  6. **Baustellen** — Was muss besser werden? Konkrete Beispiele
  7. **Coaching-Fazit** — 2-3 konkrete Trainings-Empfehlungen basierend auf diesem Match
- Beziehe dich auf echte Runden-Nummern und Events
- Sei ehrlich aber konstruktiv
- Nutze CS2-Terminologie
- Max 600 Woerter

{match_ctx}"""

        messages = [{"role": "user", "content": narration_prompt}]
        provider = cfg.get("ai_provider", "ollama")

        def generate():
            try:
                if provider == "gemini":
                    api_key = cfg.get("gemini_api_key", "")
                    if not api_key:
                        yield f"data: {json.dumps({'text': '**Fehler:** Kein Gemini API Key konfiguriert.'})}\n\n"
                        yield f"data: {json.dumps({'done': True})}\n\n"
                        return
                    model = cfg.get("ai_model", "") or "gemini-2.0-flash"
                    for chunk in stream_gemini(messages, "", api_key, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"
                else:
                    ollama_url = cfg.get("ollama_url", "http://localhost:11434")
                    model = cfg.get("ai_model", "")
                    if not model:
                        status = check_ollama_status(ollama_url)
                        if status["online"] and status["models"]:
                            model = status["models"][0]
                        else:
                            model = "llama3.1:8b"
                    for chunk in stream_ollama(messages, "", ollama_url, model):
                        yield f"data: {json.dumps({'text': chunk})}\n\n"

                yield f"data: {json.dumps({'done': True})}\n\n"
            except Exception as e:
                yield f"data: {json.dumps({'text': f'**Fehler:** {e}'})}\n\n"
                yield f"data: {json.dumps({'done': True})}\n\n"

        return Response(stream_with_context(generate()), mimetype="text/event-stream")

    @app.route("/api/save-narration", methods=["POST"])
    def api_save_narration():
        """Persist a narration (match or round) into the export JSON file."""
        data = request.get_json(silent=True) or {}
        filename = data.get("filename", "")
        narration_type = data.get("type", "")  # "match" or "round"
        text = data.get("text", "")
        round_num = data.get("round")

        if not filename or not narration_type or not text:
            return jsonify({"error": "filename, type, text erforderlich"}), 400

        vault_path = cfg.get("obsidian_vault_path", "")
        subfolder = cfg.get("coach_subfolder", "CS2-Coach")
        export_dir = Path(vault_path) / subfolder / "exports"
        filepath = export_dir / filename
        if not filepath.resolve().is_relative_to(export_dir.resolve()) or not filepath.exists():
            return jsonify({"error": "Export nicht gefunden"}), 404

        export_data = json.loads(filepath.read_text(encoding="utf-8"))

        if narration_type == "match":
            export_data["match_narration"] = text
        elif narration_type == "round" and round_num is not None:
            rn = export_data.setdefault("round_narrations", {})
            rn[str(round_num)] = text
        else:
            return jsonify({"error": "type muss 'match' oder 'round' sein"}), 400

        filepath.write_text(json.dumps(export_data, ensure_ascii=False, indent=2), encoding="utf-8")
        return jsonify({"ok": True})

    @app.route("/api/ollama-status")
    def api_ollama_status():
        ollama_url = cfg.get("ollama_url", "http://localhost:11434")
        status = check_ollama_status(ollama_url)
        return jsonify(status)

    return app


def _load_match_findings(cfg: dict) -> list[dict]:
    """Alle Exports chronologisch aufsteigend fuer die Befund-Nachverfolgung.

    Liest die vollstaendigen Spieler-Dicts, die _get_exports() wegflacht.
    Die Befunde werden hier bewusst nicht gespeichert, sondern bei Bedarf
    berechnet: so gibt es nur eine Quelle der Wahrheit fuer die Schwellen,
    und Aenderungen daran wirken rueckwirkend auf alle Matches.
    """
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return []

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return []

    matches = []
    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        match = data.get("match", {})
        matches.append({
            "date": match.get("date", ""),
            "datetime": match.get("datetime", "") or match.get("date", ""),
            "map": match.get("map", ""),
            "result": match.get("result", ""),
            "filename": f.name,
            "player": data.get("player", {}) or {},
        })

    matches.sort(key=lambda m: m.get("datetime") or m.get("date") or "")
    return matches


def _get_exports(cfg: dict) -> list[dict]:
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return []

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return []

    exports = []
    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key, reverse=True):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            match = data.get("match", {})
            player = data.get("player", {})
            weapons = player.get("weapons", {})
            side = player.get("side_split", {})
            # Extract time of day from datetime field or filename
            dt_str = match.get("datetime", "")
            time_hour = -1
            if dt_str and " " in dt_str:
                try:
                    time_hour = int(dt_str.split(" ")[1].split(":")[0])
                except (ValueError, IndexError):
                    pass
            # Build per-player stats lookup from scoreboard
            scoreboard = data.get("scoreboard", [])
            player_stats_map = {}
            for sp in scoreboard:
                sid = sp.get("steam_id", "")
                if sid:
                    player_stats_map[sid] = {
                        "name": sp.get("name", ""),
                        "kd": sp.get("kd", 0),
                        "adr": sp.get("adr", 0),
                        "kast": sp.get("kast_pct", 0),
                        "rating": sp.get("rating", ""),
                    }
            exports.append({
                "filename": f.name,
                "date": match.get("date", match.get("datetime", "?")),
                "datetime": dt_str,
                "time_hour": time_hour,
                "map": match.get("map", "?"),
                "source": match.get("source", "valve"),
                "total_rounds": match.get("total_rounds", 0),
                "score": f"{match.get('score_own', '?')}:{match.get('score_enemy', '?')}",
                "result": match.get("result", "?"),
                "kd": player.get("kd", 0),
                "adr": player.get("adr", 0),
                "rating": player.get("rating", 0),
                "kast": player.get("kast_pct", 0),
                "hs_pct": player.get("hs_pct", 0),
                "kills": player.get("kills", 0),
                "deaths": player.get("deaths", 0),
                "assists": player.get("assists", 0),
                "crosshair_placement": _crosshair_value(player.get("crosshair_placement", {})),
                "counter_strafe": player.get("counter_strafe_score", 0),
                "utility_per_round": player.get("utility_per_round", 0),
                "opening_kills": player.get("opening_kills", 0),
                "opening_deaths": player.get("opening_deaths", 0),
                "trade_kills": player.get("trade_kills", 0),
                "survival_rate": player.get("survival_rate", 0),
                "awp_kills": weapons.get("awp_kills", 0),
                "rifle_kills": weapons.get("rifle_kills", 0),
                "pistol_kills": weapons.get("pistol_kills", 0),
                "avg_fight_distance": player.get("engagement_distance", {}).get("avg", 0),
                "clutch_wins": player.get("clutches", {}).get("wins", 0),
                "clutch_attempts": player.get("clutches", {}).get("attempts", 0),
                "ct_kills": side.get("ct_kills", 0),
                "ct_deaths": side.get("ct_deaths", 0),
                "t_kills": side.get("t_kills", 0),
                "t_deaths": side.get("t_deaths", 0),
                "deaths_early": player.get("death_timing", {}).get("early", 0),
                "deaths_mid": player.get("death_timing", {}).get("mid", 0),
                "deaths_late": player.get("death_timing", {}).get("late", 0),
                "flash_enemies": player.get("flash_effectiveness", {}).get("enemies_blinded", 0),
                "flash_teammates": player.get("flash_effectiveness", {}).get("teammates_blinded", 0),
                "accuracy": player.get("accuracy", 0),
                "burst_kills": _spray_count(player.get("spray_control", {}), "burst"),
                "spray_kills": _spray_count(player.get("spray_control", {}), "spray"),
                "target_player": player.get("steam_id", ""),
                "player_stats_map": player_stats_map,
                # Stand der Datei, nicht des Matches: welche Auswertungen
                # fehlen und ob die Zahlen noch der aktuellen Rechnung
                # entsprechen. Siehe export_version.py.
                "version": export_status(data),
            })
        except (json.JSONDecodeError, KeyError):
            continue

    exports.sort(key=lambda e: e.get("datetime", e.get("date", "")), reverse=True)
    return exports


def _build_api_json(result: MatchResult) -> dict:
    s = result.player_stats
    scoreboard = []
    for p in sorted(result.all_players, key=lambda x: x.kills, reverse=True):
        scoreboard.append({
            "name": p.name,
            "kills": p.kills,
            "deaths": p.deaths,
            "assists": p.assists,
            "adr": round(p.adr, 1),
            "kd": round(p.kd_ratio, 2),
            "is_target": p.steam_id == s.steam_id,
        })

    return {
        "match": {
            "map": result.map_name,
            "score_own": result.score_team1,
            "score_enemy": result.score_team2,
            "result": result.result_str,
            "total_rounds": result.total_rounds,
        },
        "player": {
            "name": s.name,
            "kills": s.kills,
            "deaths": s.deaths,
            "assists": s.assists,
            "kd": round(s.kd_ratio, 2),
            "adr": round(s.adr, 1),
            "hs_pct": round(s.headshot_pct, 1),
            "kast_pct": round(s.kast_pct, 1),
            "rating": result.rating,
        },
        "report": generate_report(result),
        "scoreboard": scoreboard,
    }


def _build_kill_map_data(result: MatchResult) -> dict | None:
    """Build kill map JSON for canvas rendering. Returns None if map not supported."""
    map_key = result.map_name.lower()
    if map_key not in MAP_RADAR_DATA:
        return None
    if not result.kill_positions:
        return None

    target_id = result.player_stats.steam_id
    total_rounds = result.score_team1 + result.score_team2
    dots = []
    for kp in result.kill_positions:
        att_pos = game_to_radar(kp["attacker_x"], kp["attacker_y"], map_key)
        vic_pos = game_to_radar(kp["victim_x"], kp["victim_y"], map_key)
        if not att_pos or not vic_pos:
            continue

        is_attacker = kp["attacker_id"] == target_id
        is_victim = kp["victim_id"] == target_id
        round_num = kp.get("round", 0)

        if is_attacker:
            dots.append({
                "x": round(att_pos[0], 1), "y": round(att_pos[1], 1),
                "type": "kill", "weapon": kp["weapon"],
                "headshot": kp["headshot"],
                "label": f"Kill: {kp['victim_name']}",
                "round": round_num,
            })
        if is_victim:
            dots.append({
                "x": round(vic_pos[0], 1), "y": round(vic_pos[1], 1),
                "type": "death", "weapon": kp["weapon"],
                "label": f"Death by {kp['attacker_name']}",
                "round": round_num,
            })

    # Utility positions
    utils = []
    for up in getattr(result, "utility_positions", []):
        pos = game_to_radar(up["x"], up["y"], map_key)
        if not pos:
            continue
        utils.append({
            "x": round(pos[0], 1), "y": round(pos[1], 1),
            "type": up["type"],
            "player": up["player_name"],
            "player_id": up["player_id"],
            "is_own": up["player_id"] == target_id,
            "round": up.get("round", 0),
        })

    return {
        "map": map_key,
        "dots": dots,
        "utils": utils,
        "total_rounds": total_rounds,
    }


def _build_kill_map_data_from_export(data: dict) -> dict | None:
    """Build kill map JSON from a stored export (compact kill_positions format).

    Mirrors _build_kill_map_data() but reads the compacted export schema so the
    export detail view can render the same 2D map as the fresh-analysis view.
    Utility positions are not part of the export schema, so "utils" stays empty.
    """
    match_info = data.get("match", {})
    map_key = (match_info.get("map") or "").lower()
    if not map_key or map_key not in MAP_RADAR_DATA:
        return None

    positions = data.get("kill_positions", [])
    if not positions:
        return None

    dots = []
    for pos in positions:
        px = game_to_radar(pos.get("x", 0), pos.get("y", 0), map_key)
        if not px:
            continue
        is_kill = pos.get("t") == "k"
        enemy = pos.get("e", "")
        dots.append({
            "x": round(px[0], 1),
            "y": round(px[1], 1),
            "type": "kill" if is_kill else "death",
            "weapon": pos.get("w", "").replace("weapon_", ""),
            "headshot": pos.get("hs", False),
            "label": (f"Kill: {enemy}" if is_kill else f"Death by {enemy}"),
            "round": pos.get("r", 0),
        })

    if not dots:
        return None

    total_rounds = match_info.get("total_rounds") or (
        match_info.get("score_own", 0) + match_info.get("score_enemy", 0)
    )

    # Utility-Positionen wurden frueher nicht exportiert; aeltere Exports
    # haben das Feld daher nicht. Dort bleibt die Ebene leer und die
    # zugehoerigen Schalter ausgeblendet.
    long_type = {"f": "flash", "s": "smoke", "h": "he", "m": "molotov"}
    own_name = (data.get("player") or {}).get("name", "")
    utils = []
    for up in data.get("utility_positions", []):
        pos = game_to_radar(up.get("x", 0), up.get("y", 0), map_key)
        if not pos:
            continue
        utils.append({
            "x": round(pos[0], 1),
            "y": round(pos[1], 1),
            "type": long_type.get(up.get("t", ""), "he"),
            "player": own_name,
            "is_own": True,
            "round": up.get("r", 0),
        })

    return {
        "map": map_key,
        "dots": dots,
        "utils": utils,
        "total_rounds": total_rounds,
    }


def _qr_svg(payload: str) -> str:
    """QR-Code als eingebettetes SVG.

    SVG statt PNG, weil der SVG-Weg von qrcode ohne Pillow auskommt - eine
    Bildbibliothek nur fuer einen QR-Code waere unverhaeltnismaessig.
    """
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        return ""

    import io as _io

    qr = qrcode.QRCode(box_size=10, border=2,
                       error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(payload)
    qr.make(fit=True)
    buf = _io.BytesIO()
    qr.make_image(image_factory=qrcode.image.svg.SvgPathImage).save(buf)
    return buf.getvalue().decode("utf-8")


def _build_utility_map_data(cfg: dict) -> dict:
    """Eigene Granaten-Detonationen je Map ueber alle Matches.

    Beantwortet, WO Utility geworfen wird - nicht nur wie viel. Die
    Aufteilung nach Ergebnis erlaubt die eigentliche Coaching-Frage:
    welche Granaten fehlen in Niederlagen?
    """
    vault_path = cfg.get("obsidian_vault_path", "")
    subfolder = cfg.get("coach_subfolder", "CS2-Coach")
    if not vault_path:
        return {"has_data": False, "maps": []}

    export_dir = Path(vault_path) / subfolder / "exports"
    if not export_dir.exists():
        return {"has_data": False, "maps": []}

    long_type = {"f": "flash", "s": "smoke", "h": "he", "m": "molotov"}
    maps: dict[str, dict] = {}
    matches_without_data = 0

    for f in sorted(export_dir.glob("*_coach.json"), key=export_sort_key):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception:
            continue
        ups = data.get("utility_positions")
        if ups is None:
            matches_without_data += 1
            continue

        info = data.get("match", {})
        map_key = (info.get("map") or "").lower()
        if not map_key or map_key not in MAP_RADAR_DATA:
            continue
        won = info.get("result") == "Sieg"

        entry = maps.setdefault(map_key, {
            "map": map_key, "dots": [], "matches": 0,
            "wins": 0, "losses": 0, "by_type": {},
        })
        entry["matches"] += 1
        entry["wins" if won else "losses"] += 1

        for up in ups:
            pos = game_to_radar(up.get("x", 0), up.get("y", 0), map_key)
            if not pos:
                continue
            t = long_type.get(up.get("t", ""), "he")
            entry["dots"].append({
                "x": round(pos[0], 1), "y": round(pos[1], 1),
                "type": t, "won": won, "round": up.get("r", 0),
            })
            entry["by_type"][t] = entry["by_type"].get(t, 0) + 1

    ordered = sorted(maps.values(), key=lambda m: -len(m["dots"]))
    for m in ordered:
        # Wurf-Dichte je Runde getrennt nach Ausgang - der eigentliche
        # Vergleich, weil Siege oft mehr Runden haben.
        wins = sum(1 for d in m["dots"] if d["won"])
        m["per_match_win"] = round(wins / max(m["wins"], 1), 1)
        m["per_match_loss"] = round((len(m["dots"]) - wins) / max(m["losses"], 1), 1)

    return {
        "has_data": bool(ordered),
        "maps": ordered,
        "default_map": ordered[0]["map"] if ordered else "",
        "matches_without_data": matches_without_data,
    }


# ── Goals & Progress ──
