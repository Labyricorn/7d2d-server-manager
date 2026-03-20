import io
import json
import os
import re
import shutil
import socket
import subprocess
import tarfile
import threading
import time
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

from flask import Flask, jsonify, make_response, render_template, request, send_file

app = Flask(__name__)

SERVER_DIR = "/root/.local/share/Steam/steamapps/common/7 Days to Die Dedicated Server"
CONFIG_FILE = os.path.join(SERVER_DIR, "serverconfig.xml")
SAVES_DIR = "/root/.local/share/7DaysToDie/Saves"
WORLDS_DIR = "/root/.local/share/7DaysToDie/GeneratedWorlds"
BACKUPS_DIR = "/root/7d2d/backups"
MOD_STORE_DIR = "/root/7d2d/mod_store"
MODS_DIR = os.path.join(SERVER_DIR, "Mods")
SERVICE_NAME = "7d2d"
APP_MANIFEST = "/root/.local/share/Steam/steamapps/appmanifest_294420.acf"
STEAMCMD_PATH = "/usr/games/steamcmd"
STEAM_APP_ID = "294420"
APP_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "activity.log")

_branches_cache = {"data": None, "ts": 0}
_update_job = {"running": False, "log": [], "exit_code": None, "done": True, "branch": ""}
_update_lock = threading.Lock()
_trouble_job = {"running": False, "log": [], "exit_code": None, "done": True, "action": ""}
_trouble_lock = threading.Lock()

EXPOSED_SETTINGS = [
    ("ServerName", "Server Name", "text"),
    ("ServerDescription", "Description", "text"),
    ("ServerWebsiteURL", "Website URL", "text"),
    ("ServerPassword", "Server Password", "text"),
    ("ServerLoginConfirmationText", "Login Message", "text"),
    ("Region", "Region", "select:NorthAmericaEast,NorthAmericaWest,CentralAmerica,SouthAmerica,Europe,Russia,Asia,MiddleEast,Africa,Oceania"),
    ("ServerPort", "Server Port", "number"),
    ("ServerVisibility", "Visibility", "select:0=Hidden,1=Friends Only,2=Public"),
    ("ServerMaxPlayerCount", "Max Players", "number"),
    ("GameWorld", "World", "text"),
    ("WorldGenSeed", "World Gen Seed", "text"),
    ("WorldGenSize", "World Gen Size", "select:6144,8192,10240"),
    ("GameName", "Save Game Name", "text"),
    ("GameDifficulty", "Difficulty", "select:0=Easiest,1=Easy,2=Normal,3=Hard,4=Harder,5=Hardest"),
    ("XPMultiplier", "XP Multiplier %", "number"),
    ("DayNightLength", "Day Length (real minutes)", "number"),
    ("DayLightLength", "Daylight Hours (in-game)", "number"),
    ("BloodMoonFrequency", "Blood Moon Every N Days", "number"),
    ("BloodMoonRange", "Blood Moon Random Range", "number"),
    ("BloodMoonEnemyCount", "Blood Moon Zombie Count", "number"),
    ("BlockDamageAI", "AI Block Damage %", "number"),
    ("BlockDamageAIBM", "Blood Moon AI Block Damage %", "number"),
    ("ZombieMove", "Zombie Speed (Day)", "select:0=Walk,1=Jog,2=Run,3=Sprint,4=Nightmare"),
    ("ZombieMoveNight", "Zombie Speed (Night)", "select:0=Walk,1=Jog,2=Run,3=Sprint,4=Nightmare"),
    ("ZombieFeralMove", "Feral Zombie Speed", "select:0=Walk,1=Jog,2=Run,3=Sprint,4=Nightmare"),
    ("ZombieBMMove", "Blood Moon Zombie Speed", "select:0=Walk,1=Jog,2=Run,3=Sprint,4=Nightmare"),
    ("EnemySpawnMode", "Enemy Spawning", "bool"),
    ("LootAbundance", "Loot Abundance %", "number"),
    ("LootRespawnDays", "Loot Respawn Days", "number"),
    ("AirDropFrequency", "Air Drop Frequency (hours, 0=off)", "number"),
    ("BuildCreate", "Creative/Cheat Mode", "bool"),
    ("DeathPenalty", "Death Penalty", "select:0=None,1=XP Penalty,2=Injured,3=Permadeath"),
    ("DropOnDeath", "Drop On Death", "select:0=Nothing,1=Everything,2=Toolbelt,3=Backpack,4=Delete All"),
    ("PlayerKillingMode", "PvP Mode", "select:0=No Killing,1=Allies Only,2=Strangers Only,3=Everyone"),
    ("EACEnabled", "EAC Anti-Cheat", "bool"),
    ("MaxSpawnedZombies", "Max Spawned Zombies", "number"),
    ("MaxSpawnedAnimals", "Max Spawned Animals", "number"),
    ("ServerAllowCrossplay", "Allow Crossplay", "bool"),
    ("LandClaimCount", "Land Claim Count", "number"),
    ("LandClaimSize", "Land Claim Size (blocks)", "number"),
    ("LandClaimExpiryTime", "Land Claim Expiry (days)", "number"),
    ("WebDashboardEnabled", "Web Dashboard Enabled", "bool"),
    ("WebDashboardPort", "Web Dashboard Port", "number"),
    ("TelnetEnabled", "Telnet Enabled", "bool"),
    ("TelnetPort", "Telnet Port", "number"),
]


def run_cmd(cmd, timeout=15):
    try:
        result = subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        return result.stdout.strip(), result.stderr.strip(), result.returncode
    except subprocess.TimeoutExpired:
        return "", "Command timed out", 1


def read_config():
    tree = ET.parse(CONFIG_FILE)
    root = tree.getroot()
    config = {}
    for prop in root.findall("property"):
        name = prop.get("name")
        value = prop.get("value")
        if name:
            config[name] = value
    return config


def write_config(updates: dict):
    tree = ET.parse(CONFIG_FILE)
    root = tree.getroot()
    for prop in root.findall("property"):
        name = prop.get("name")
        if name in updates:
            prop.set("value", updates[name])
    tree.write(CONFIG_FILE, xml_declaration=True, encoding="unicode")


def log_action(action, detail="", status="ok"):
    entry = {"ts": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), "action": action, "detail": detail, "status": status}
    try:
        with open(APP_LOG_FILE, "a") as f:
            f.write(json.dumps(entry) + "\n")
    except Exception:
        pass


@app.route("/")
def index():
    resp = make_response(render_template("index.html"))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    return resp


@app.route("/api/status")
def api_status():
    stdout, _, rc = run_cmd(f"systemctl is-active {SERVICE_NAME}")
    is_active = stdout == "active"
    stdout2, _, _ = run_cmd(f"systemctl is-enabled {SERVICE_NAME}")
    autostart = stdout2 == "enabled"
    pid_out, _, _ = run_cmd(f"systemctl show -p MainPID --value {SERVICE_NAME}")
    pid = pid_out.strip() if pid_out and pid_out.strip() != "0" else None
    uptime = None
    if is_active:
        uptime_out, _, _ = run_cmd(f"systemctl show -p ActiveEnterTimestamp --value {SERVICE_NAME}")
        uptime = uptime_out.strip() if uptime_out else None
    return jsonify({"running": is_active, "autostart": autostart, "pid": pid, "uptime": uptime})


@app.route("/api/server/start", methods=["POST"])
def api_start():
    _, err, rc = run_cmd(f"systemctl start {SERVICE_NAME}")
    log_action("Server Started", status="ok" if rc == 0 else "error")
    return jsonify({"ok": rc == 0, "error": err})


@app.route("/api/server/stop", methods=["POST"])
def api_stop():
    _, err, rc = run_cmd(f"systemctl stop {SERVICE_NAME}", timeout=30)
    log_action("Server Stopped", status="ok" if rc == 0 else "error")
    return jsonify({"ok": rc == 0, "error": err})


@app.route("/api/server/restart", methods=["POST"])
def api_restart():
    _, err, rc = run_cmd(f"systemctl restart {SERVICE_NAME}", timeout=45)
    log_action("Server Restarted", status="ok" if rc == 0 else "error")
    return jsonify({"ok": rc == 0, "error": err})


@app.route("/api/server/autostart", methods=["POST"])
def api_autostart():
    data = request.json
    enable = data.get("enable", True)
    cmd = "enable" if enable else "disable"
    _, err, rc = run_cmd(f"systemctl {cmd} {SERVICE_NAME}")
    log_action("Autostart Enabled" if enable else "Autostart Disabled", status="ok" if rc == 0 else "error")
    return jsonify({"ok": rc == 0, "error": err})


@app.route("/api/config", methods=["GET"])
def api_get_config():
    config = read_config()
    settings = []
    for key, label, ctrl_type in EXPOSED_SETTINGS:
        settings.append({
            "key": key,
            "label": label,
            "type": ctrl_type,
            "value": config.get(key, "")
        })
    return jsonify({"settings": settings})


@app.route("/api/config", methods=["POST"])
def api_save_config():
    updates = request.json.get("settings", {})
    try:
        write_config(updates)
        log_action("Settings Saved")
        return jsonify({"ok": True})
    except Exception as e:
        log_action("Settings Saved", detail=str(e), status="error")
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/saves")
def api_saves():
    saves_path = Path(SAVES_DIR)
    saves = []
    for world_dir in sorted(saves_path.iterdir()):
        if world_dir.is_dir():
            for save_dir in sorted(world_dir.iterdir()):
                if save_dir.is_dir():
                    size = sum(f.stat().st_size for f in save_dir.rglob("*") if f.is_file())
                    saves.append({
                        "world": world_dir.name,
                        "save": save_dir.name,
                        "size_mb": round(size / (1024 * 1024), 1),
                    })
    config = read_config()
    active_save = config.get("GameName", "")
    active_world = config.get("GameWorld", "")
    # If the config world doesn't match any actual folder, find it by save name
    actual_folders = {s["world"] for s in saves}
    if active_world not in actual_folders and active_save:
        for s in saves:
            if s["save"] == active_save:
                active_world = s["world"]
                break
    return jsonify({"saves": saves, "active_world": active_world, "active_save": active_save})


@app.route("/api/worlds")
def api_worlds():
    worlds = []
    pregen_names = [
        "Navezgane",
        "Pregen06k01", "Pregen06k02", "Pregen06k03",
        "Pregen08k01", "Pregen08k02", "Pregen08k03",
        "Pregen10k01", "Pregen10k02", "Pregen10k03",
    ]
    for name in pregen_names:
        worlds.append({"name": name, "type": "Pregen/Builtin"})
    worlds_path = Path(WORLDS_DIR)
    if worlds_path.exists():
        for w in sorted(worlds_path.iterdir()):
            if w.is_dir() and w.name not in pregen_names:
                worlds.append({"name": w.name, "type": "RWG Generated"})
    worlds.append({"name": "RWG", "type": "Random (use seed)"})
    return jsonify({"worlds": worlds})


@app.route("/api/saves/activate", methods=["POST"])
def api_activate_save():
    data = request.json
    world = data.get("world")
    save = data.get("save")
    if not world or not save:
        return jsonify({"ok": False, "error": "world and save required"})
    try:
        write_config({"GameWorld": world, "GameName": save})
        log_action("Save Activated", f"{world} / {save}")
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/saves/backup", methods=["POST"])
def api_backup():
    data = request.json
    world = data.get("world")
    save = data.get("save")
    save_path = Path(SAVES_DIR) / world / save
    if not save_path.exists():
        return jsonify({"ok": False, "error": "Save not found"})
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    safe_world = re.sub(r"[^A-Za-z0-9_\-]", "_", world)
    safe_save = re.sub(r"[^A-Za-z0-9_\-]", "_", save)
    backup_name = f"{safe_world}__{safe_save}__{timestamp}.tar.xz"
    backup_path = os.path.join(BACKUPS_DIR, backup_name)
    try:
        with tarfile.open(backup_path, "w:xz", preset=9) as tar:
            tar.add(str(save_path), arcname=f"{world}/{save}")
        size = os.path.getsize(backup_path)
        log_action("Save Backed Up", f"{world} / {save}")
        return jsonify({"ok": True, "filename": backup_name, "size_mb": round(size / (1024 * 1024), 1)})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/backups")
def api_list_backups():
    backups_path = Path(BACKUPS_DIR)
    backups = []
    if backups_path.exists():
        all_files = sorted(
            [f for f in backups_path.iterdir() if f.name.endswith(".tar.xz") or f.name.endswith(".tar.gz")],
            key=lambda x: x.stat().st_mtime, reverse=True
        )
        for f in all_files:
            size = f.stat().st_size
            stem = f.name[:-7] if f.name.endswith(".tar.gz") else f.name[:-7]
            parts = stem.split("__")
            world = parts[0].replace("_", " ") if len(parts) > 0 else "?"
            save = parts[1].replace("_", " ") if len(parts) > 1 else "?"
            ts = parts[2] if len(parts) > 2 else "?"
            backups.append({
                "filename": f.name,
                "world": world,
                "save": save,
                "timestamp": ts,
                "size_mb": round(size / (1024 * 1024), 1)
            })
    return jsonify({"backups": backups})


@app.route("/api/saves/restore", methods=["POST"])
def api_restore():
    data = request.json
    filename = data.get("filename")
    if not filename or "/" in filename or ".." in filename:
        return jsonify({"ok": False, "error": "Invalid filename"})
    backup_path = os.path.join(BACKUPS_DIR, filename)
    if not os.path.exists(backup_path):
        return jsonify({"ok": False, "error": "Backup not found"})
    try:
        with tarfile.open(backup_path, "r:*") as tar:
            members = tar.getmembers()
            if not members:
                return jsonify({"ok": False, "error": "Empty backup"})
            tar.extractall(path=str(Path(SAVES_DIR)))
        log_action("Save Restored", filename)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/backups/export/<filename>")
def api_export_backup(filename):
    if "/" in filename or ".." in filename:
        return jsonify({"ok": False, "error": "Invalid filename"}), 400
    backup_path = os.path.join(BACKUPS_DIR, filename)
    if not os.path.exists(backup_path):
        return jsonify({"ok": False, "error": "Backup not found"}), 404
    return send_file(backup_path, as_attachment=True, download_name=filename)


@app.route("/api/backups/import", methods=["POST"])
def api_import_backup():
    if "file" not in request.files:
        return jsonify({"ok": False, "error": "No file provided"})
    f = request.files["file"]
    filename = f.filename
    if not filename or "/" in filename or ".." in filename or not (filename.endswith(".tar.xz") or filename.endswith(".tar.gz")):
        return jsonify({"ok": False, "error": "Invalid file. Must be a .tar.xz or .tar.gz backup."})
    os.makedirs(BACKUPS_DIR, exist_ok=True)
    dest = os.path.join(BACKUPS_DIR, filename)
    f.save(dest)
    size = os.path.getsize(dest)
    log_action("Backup Imported", filename)
    return jsonify({"ok": True, "filename": filename, "size_mb": round(size / (1024 * 1024), 1)})


@app.route("/api/backups/delete", methods=["POST"])
def api_delete_backup():
    data = request.get_json(force=True, silent=True) or {}
    filename = data.get("filename")
    if not filename or "/" in filename or ".." in filename:
        return jsonify({"ok": False, "error": "Invalid filename"})
    backup_path = os.path.join(BACKUPS_DIR, filename)
    if not os.path.exists(backup_path):
        return jsonify({"ok": False, "error": "Backup not found"})
    try:
        os.remove(backup_path)
        log_action("Backup Deleted", filename)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/saves/delete", methods=["POST"])
def api_delete_save():
    data = request.get_json(force=True, silent=True) or {}
    world = data.get("world")
    save = data.get("save")
    if not world or not save:
        return jsonify({"ok": False, "error": "world and save required"})
    save_path = Path(SAVES_DIR) / world / save
    if not save_path.exists():
        return jsonify({"ok": False, "error": "Save not found"})
    try:
        shutil.rmtree(str(save_path))
        world_path = Path(SAVES_DIR) / world
        if world_path.exists() and not any(world_path.iterdir()):
            world_path.rmdir()
        log_action("Save Deleted", f"{world} / {save}")
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/logs")
def api_logs():
    lines = int(request.args.get("lines", 100))
    stdout, _, _ = run_cmd(f"journalctl -u {SERVICE_NAME} -n {lines} --no-pager --output=short-iso 2>/dev/null || echo 'No journal logs available'")
    return jsonify({"log": stdout})


@app.route("/api/app-log")
def api_app_log():
    lines = int(request.args.get("lines", 100))
    if not os.path.isfile(APP_LOG_FILE):
        return jsonify({"entries": []})
    with open(APP_LOG_FILE) as f:
        raw = f.readlines()
    entries = []
    for line in raw[-lines:]:
        try:
            entries.append(json.loads(line))
        except Exception:
            pass
    entries.reverse()
    return jsonify({"entries": entries})


@app.route("/api/app-log/clear", methods=["POST"])
def api_app_log_clear():
    try:
        open(APP_LOG_FILE, "w").close()
    except Exception:
        pass
    return jsonify({"ok": True})


def query_telnet_players(host="127.0.0.1", port=8081, timeout=3):
    """Query 7D2D telnet for currently online players. Returns (players_list, available_bool)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        s.connect((host, port))
        try:
            s.recv(2048)  # consume banner
        except socket.timeout:
            pass
        s.send(b"lp\n")
        time.sleep(0.5)
        try:
            response = s.recv(8192).decode("utf-8", errors="replace")
        except socket.timeout:
            response = ""
        s.close()
    except Exception:
        return [], False

    players = []
    line_re = re.compile(
        r'^\s*\d+\.\s+id=\d+,\s+(.+?),\s+pos=.*?steamid=(\d+).*?ping=(\d+)',
        re.IGNORECASE
    )
    for line in response.splitlines():
        m = line_re.match(line)
        if m:
            players.append({
                "playername": m.group(1).strip(),
                "nativeuserid": m.group(2),
                "ping": int(m.group(3)),
            })
    return players, True


@app.route("/api/players")
def api_players():
    saves_path = Path(SAVES_DIR)
    players_by_id = {}
    if saves_path.exists():
        for world_dir in sorted(saves_path.iterdir()):
            if not world_dir.is_dir():
                continue
            for save_dir in sorted(world_dir.iterdir()):
                if not save_dir.is_dir():
                    continue
                xml_path = save_dir / "players.xml"
                if not xml_path.exists():
                    continue
                try:
                    tree = ET.parse(str(xml_path))
                    for player_el in tree.getroot().findall("player"):
                        uid = player_el.get("userid", "")
                        if not uid:
                            continue
                        lastlogin = player_el.get("lastlogin", "")
                        existing = players_by_id.get(uid)
                        if existing is None or lastlogin > existing["lastlogin"]:
                            players_by_id[uid] = {
                                "userid": uid,
                                "nativeuserid": player_el.get("nativeuserid", ""),
                                "playername": player_el.get("playername", ""),
                                "platform": player_el.get("platform", ""),
                                "nativeplatform": player_el.get("nativeplatform", ""),
                                "lastlogin": lastlogin,
                                "position": player_el.get("position", ""),
                                "world": world_dir.name,
                                "save": save_dir.name,
                                "online": False,
                                "ping": None,
                            }
                except Exception:
                    continue

    online_list, telnet_available = query_telnet_players()
    online_by_steamid = {p["nativeuserid"]: p for p in online_list}
    for player in players_by_id.values():
        steam_id = player["nativeuserid"]
        if steam_id in online_by_steamid:
            player["online"] = True
            player["ping"] = online_by_steamid[steam_id]["ping"]

    players = sorted(players_by_id.values(), key=lambda p: p["lastlogin"], reverse=True)
    online_count = sum(1 for p in players if p["online"])
    return jsonify({"players": players, "online_count": online_count, "telnet_available": telnet_available})


def upsert_player_xml(xml_path, player_info):
    """Insert or update a <player> entry in players.xml, stripping world-specific children."""
    xml_path = Path(xml_path)
    if xml_path.exists():
        tree = ET.parse(str(xml_path))
        root = tree.getroot()
    else:
        root = ET.Element("persistentplayerdata")
        tree = ET.ElementTree(root)
    # Find existing entry for this userid
    existing = None
    for el in root.findall("player"):
        if el.get("userid") == player_info["userid"]:
            existing = el
            break
    if existing is not None:
        root.remove(existing)
    player_el = ET.SubElement(root, "player")
    player_el.set("platform", player_info.get("platform", "EOS"))
    player_el.set("userid", player_info["userid"])
    player_el.set("nativeplatform", player_info.get("nativeplatform", ""))
    player_el.set("nativeuserid", player_info.get("nativeuserid", ""))
    player_el.set("playername", player_info.get("playername", ""))
    player_el.set("playgroup", player_info.get("playgroup", "Standalone"))
    player_el.set("lastlogin", player_info.get("lastlogin", ""))
    player_el.set("position", "0,64,0")
    # No children: land claims, bedroll, quest positions are all world-specific
    xml_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(str(xml_path), xml_declaration=True, encoding="unicode")
    return existing is not None  # True if we replaced an existing entry


@app.route("/api/players/export")
def api_export_player():
    world = request.args.get("world", "")
    save = request.args.get("save", "")
    userid = request.args.get("userid", "")
    # Validate inputs
    for val in (world, save, userid):
        if not val or "/" in val or ".." in val:
            return jsonify({"ok": False, "error": "Invalid parameters"}), 400
    if not re.match(r'^[a-f0-9]+$', userid):
        return jsonify({"ok": False, "error": "Invalid userid format"}), 400
    player_dir = Path(SAVES_DIR) / world / save / "Player"
    ttp_file = player_dir / f"EOS_{userid}.ttp"
    if not ttp_file.exists():
        return jsonify({"ok": False, "error": "Player file not found. Player must have logged in at least once."}), 404

    # Read player identity from players.xml
    player_info = {"userid": userid, "source_world": world, "source_save": save}
    xml_path = Path(SAVES_DIR) / world / save / "players.xml"
    if xml_path.exists():
        try:
            for el in ET.parse(str(xml_path)).getroot().findall("player"):
                if el.get("userid") == userid:
                    for attr in ("platform", "nativeplatform", "nativeuserid", "playername", "playgroup", "lastlogin"):
                        player_info[attr] = el.get(attr, "")
                    break
        except Exception:
            pass

    # Count chunk files
    chunk_dir = player_dir / f"EOS_{userid}"
    chunk_files = sorted(chunk_dir.glob("r.*.7rm")) if chunk_dir.exists() else []

    # Build tar.gz in memory
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        # player_export.json sidecar
        meta = {
            "format": "7d2d-player-export",
            "version": 1,
            "exported_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "player": player_info,
            "chunk_count": len(chunk_files),
        }
        meta_bytes = json.dumps(meta, indent=2).encode("utf-8")
        ti = tarfile.TarInfo(name="player_export.json")
        ti.size = len(meta_bytes)
        tar.addfile(ti, io.BytesIO(meta_bytes))
        # .ttp files
        for fname in (f"EOS_{userid}.ttp", f"EOS_{userid}.ttp.bak", f"EOS_{userid}.ttp.meta"):
            fpath = player_dir / fname
            if fpath.exists():
                tar.add(str(fpath), arcname=f"Player/{fname}")
        # chunk files
        for cf in chunk_files:
            tar.add(str(cf), arcname=f"Player/EOS_{userid}/{cf.name}")

    buf.seek(0)
    playername = player_info.get("playername", userid)
    safe_name = re.sub(r"[^A-Za-z0-9_\-]", "_", playername)
    safe_world = re.sub(r"[^A-Za-z0-9_\-]", "_", world)
    safe_save = re.sub(r"[^A-Za-z0-9_\-]", "_", save)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    download_name = f"{safe_name}__{safe_world}__{safe_save}__{ts}.tar.gz"
    return send_file(buf, mimetype="application/gzip", as_attachment=True, download_name=download_name)


@app.route("/api/players/import/preview", methods=["POST"])
def api_import_player_preview():
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "No file provided"})
    if not f.filename.endswith(".tar.gz"):
        return jsonify({"ok": False, "error": "File must be a .tar.gz player export"})
    try:
        with tarfile.open(fileobj=f.stream, mode="r:gz") as tar:
            try:
                meta_member = tar.getmember("player_export.json")
            except KeyError:
                return jsonify({"ok": False, "error": "Not a valid player export (missing player_export.json)"})
            meta = json.loads(tar.extractfile(meta_member).read().decode("utf-8"))
            if meta.get("format") != "7d2d-player-export":
                return jsonify({"ok": False, "error": "Not a valid player export"})
        return jsonify({"ok": True, "meta": meta})
    except Exception as e:
        return jsonify({"ok": False, "error": f"Failed to read archive: {e}"})


@app.route("/api/players/import", methods=["POST"])
def api_import_player():
    f = request.files.get("file")
    target_world = request.form.get("targetWorld", "").strip()
    target_save = request.form.get("targetSave", "").strip()
    include_chunks = request.form.get("includeChunks", "false").lower() == "true"
    if not f or not target_world or not target_save:
        return jsonify({"ok": False, "error": "Missing file or target save"})
    for val in (target_world, target_save):
        if "/" in val or ".." in val:
            return jsonify({"ok": False, "error": "Invalid target path"})
    target_save_dir = Path(SAVES_DIR) / target_world / target_save
    target_player_dir = target_save_dir / "Player"
    try:
        with tarfile.open(fileobj=f.stream, mode="r:gz") as tar:
            # Read metadata
            try:
                meta_member = tar.getmember("player_export.json")
                meta = json.loads(tar.extractfile(meta_member).read().decode("utf-8"))
            except (KeyError, Exception) as e:
                return jsonify({"ok": False, "error": f"Invalid export archive: {e}"})
            if meta.get("format") != "7d2d-player-export":
                return jsonify({"ok": False, "error": "Not a valid player export"})
            player_info = meta.get("player", {})
            userid = player_info.get("userid", "")
            if not userid or not re.match(r'^[a-f0-9]+$', userid):
                return jsonify({"ok": False, "error": "Invalid userid in export"})

            target_player_dir.mkdir(parents=True, exist_ok=True)

            # Extract player files selectively
            for member in tar.getmembers():
                name = member.name
                if name == "player_export.json":
                    continue
                # Only allow Player/EOS_{userid}.ttp*, Player/EOS_{userid}/r.*.7rm
                if not name.startswith("Player/"):
                    continue
                rel = name[len("Player/"):]
                # .ttp / .ttp.bak / .ttp.meta
                if re.match(rf'^EOS_{re.escape(userid)}\.ttp(\.bak|\.meta)?$', rel):
                    dest = target_player_dir / rel
                    with tar.extractfile(member) as src, open(str(dest), "wb") as dst:
                        dst.write(src.read())
                # chunk files (only if requested)
                elif include_chunks and re.match(rf'^EOS_{re.escape(userid)}/r\.-?\d+\.-?\d+\.7rm$', rel):
                    chunk_dest = target_player_dir / f"EOS_{userid}"
                    chunk_dest.mkdir(exist_ok=True)
                    fname = Path(rel).name
                    with tar.extractfile(member) as src, open(str(chunk_dest / fname), "wb") as dst:
                        dst.write(src.read())

        # Upsert players.xml
        xml_path = target_save_dir / "players.xml"
        already_existed = upsert_player_xml(xml_path, player_info)
        pname = player_info.get("playername", userid)
        log_action("Player Imported", f"{pname} \u2192 {target_world}/{target_save}")
        return jsonify({
            "ok": True,
            "playername": pname,
            "already_existed": already_existed,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/players/delete", methods=["POST"])
def api_delete_player():
    data = request.get_json(force=True, silent=True) or {}
    world = data.get("world", "")
    save = data.get("save", "")
    userid = data.get("userid", "")
    for val in (world, save, userid):
        if not val or "/" in val or ".." in val:
            return jsonify({"ok": False, "error": "Invalid parameters"})
    if not re.match(r'^[a-f0-9]+$', userid):
        return jsonify({"ok": False, "error": "Invalid userid format"})
    player_dir = Path(SAVES_DIR) / world / save / "Player"
    # Remove .ttp files
    for fname in (f"EOS_{userid}.ttp", f"EOS_{userid}.ttp.bak", f"EOS_{userid}.ttp.meta"):
        fpath = player_dir / fname
        if fpath.exists():
            fpath.unlink()
    # Remove chunk subdir
    chunk_dir = player_dir / f"EOS_{userid}"
    if chunk_dir.exists():
        shutil.rmtree(str(chunk_dir))
    # Remove from players.xml
    xml_path = Path(SAVES_DIR) / world / save / "players.xml"
    if xml_path.exists():
        try:
            tree = ET.parse(str(xml_path))
            root = tree.getroot()
            for el in root.findall("player"):
                if el.get("userid") == userid:
                    root.remove(el)
                    break
            tree.write(str(xml_path), xml_declaration=True, encoding="unicode")
        except Exception as e:
            return jsonify({"ok": False, "error": f"Removed files but failed to update players.xml: {e}"})
    log_action("Player Deleted", f"{userid} from {world}/{save}")
    return jsonify({"ok": True})


@app.route("/api/worlds/generated")
def api_worlds_generated():
    worlds = []
    worlds_path = Path(WORLDS_DIR)
    if worlds_path.exists():
        for w in sorted(worlds_path.iterdir()):
            if not w.is_dir():
                continue
            size = sum(f.stat().st_size for f in w.rglob("*") if f.is_file())
            seed = None
            map_size = None
            is_rwg = False
            map_info_path = w / "map_info.xml"
            if map_info_path.exists():
                try:
                    props = {
                        p.get("name"): p.get("value")
                        for p in ET.parse(str(map_info_path)).getroot().findall("property")
                    }
                    seed = props.get("Generation.Seed")
                    hm = props.get("HeightMapSize", "")
                    map_size = hm.split(",")[0] if hm else None
                    is_rwg = props.get("RandomGeneratedWorld") == "true"
                except Exception:
                    pass
            worlds.append({
                "name": w.name,
                "size_mb": round(size / (1024 * 1024), 1),
                "seed": seed,
                "map_size": map_size,
                "is_rwg": is_rwg,
            })
    return jsonify({"worlds": worlds})


@app.route("/api/worlds/generated/delete", methods=["POST"])
def api_delete_generated_world():
    data = request.get_json(force=True, silent=True) or {}
    name = data.get("name")
    if not name or "/" in name or ".." in name or name.startswith("."):
        return jsonify({"ok": False, "error": "Invalid world name"})
    world_path = Path(WORLDS_DIR) / name
    if not world_path.exists() or not world_path.is_dir():
        return jsonify({"ok": False, "error": "World not found"})
    if not str(world_path.resolve()).startswith(str(Path(WORLDS_DIR).resolve())):
        return jsonify({"ok": False, "error": "Path traversal denied"})
    try:
        config = read_config()
        if config.get("GameWorld") == name:
            return jsonify({"ok": False, "error": "Cannot delete the currently active world. Change the active world first."})
    except Exception:
        pass
    try:
        shutil.rmtree(str(world_path))
        log_action("Generated World Deleted", name)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/worldgen/setup", methods=["POST"])
def api_worldgen_setup():
    data = request.get_json(force=True, silent=True) or {}
    # world_name is used as the seed — in 7D2D the seed becomes the GeneratedWorlds folder name
    world_name = data.get("worldName", "").strip()
    size = data.get("size", "8192").strip()
    save_name = data.get("saveName", "").strip()
    if not world_name:
        return jsonify({"ok": False, "error": "World name is required"})
    if not save_name:
        return jsonify({"ok": False, "error": "Save name is required"})
    if size not in ("6144", "8192", "10240"):
        return jsonify({"ok": False, "error": "Invalid world size"})
    for val in (world_name, save_name):
        if "/" in val or ".." in val or val.startswith("."):
            return jsonify({"ok": False, "error": "Invalid characters in name"})
    already_exists = (Path(WORLDS_DIR) / world_name).exists()
    try:
        # GameWorld must be "RWG" to trigger generation; WorldGenSeed becomes the folder name
        write_config({"GameWorld": "RWG", "WorldGenSeed": world_name, "WorldGenSize": size, "GameName": save_name})
        log_action("World Gen Configured", f"{world_name} ({size})")
        return jsonify({
            "ok": True,
            "already_exists": already_exists,
            "warning": "World already exists in GeneratedWorlds — it will be reused, not regenerated." if already_exists else None,
        })
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


def read_installed_version():
    version_str = None
    try:
        with open("/root/7d2d/server.log", "r", errors="replace") as f:
            for line in f:
                if "INF Version: V" in line:
                    m = re.search(r'Version: (V\s*[\d.]+\s*\(b\d+\))', line)
                    if m:
                        version_str = m.group(1)
    except Exception:
        pass
    buildid = None
    branch = "public"
    try:
        with open(APP_MANIFEST, "r") as f:
            content = f.read()
        m = re.search(r'"buildid"\s+"(\d+)"', content)
        if m:
            buildid = m.group(1)
        m = re.search(r'"MountedConfig"\s*\{[^}]*"BetaKey"\s+"([^"]+)"', content, re.DOTALL)
        if m:
            branch = m.group(1)
    except Exception:
        pass
    return {"version": version_str, "buildid": buildid, "branch": branch}


def parse_branches_vdf(text):
    branches = []
    lines = text.splitlines()
    try:
        start = next(i for i, l in enumerate(lines) if l.strip() == '"branches"')
    except StopIteration:
        return branches
    i = start + 1
    if i < len(lines) and lines[i].strip() == '{':
        i += 1
    while i < len(lines):
        stripped = lines[i].strip()
        if stripped == '}':
            break
        if re.match(r'^"[^"]+"$', stripped):
            name = stripped.strip('"')
            i += 1
            if i < len(lines) and lines[i].strip() == '{':
                i += 1
                branch = {'name': name}
                while i < len(lines) and lines[i].strip() != '}':
                    m = re.match(r'\s*"(\w+)"\s+"([^"]*)"', lines[i])
                    if m:
                        branch[m.group(1)] = m.group(2)
                    i += 1
                branches.append(branch)
        i += 1
    return branches


def _run_update_thread(branch):
    global _update_job
    try:
        if branch == "public":
            cmd = f'{STEAMCMD_PATH} +login anonymous +app_update {STEAM_APP_ID} +quit'
        else:
            cmd = f'{STEAMCMD_PATH} +login anonymous +app_update {STEAM_APP_ID} -beta {branch} +quit'
        proc = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, errors="replace")
        ansi_escape = re.compile(r'\x1b\[[0-9;]*m')
        for line in iter(proc.stdout.readline, ''):
            clean = ansi_escape.sub('', line).rstrip()
            with _update_lock:
                _update_job["log"].append(clean)
        proc.wait()
        with _update_lock:
            _update_job["exit_code"] = proc.returncode
            _update_job["running"] = False
            _update_job["done"] = True
            suffix = "=== Update complete ===" if proc.returncode == 0 else f"=== Update failed (exit {proc.returncode}) ==="
            _update_job["log"].append(suffix)
        _branches_cache["data"] = None  # invalidate cache
    except Exception as e:
        with _update_lock:
            _update_job["log"].append(f"Error: {e}")
            _update_job["running"] = False
            _update_job["done"] = True
            _update_job["exit_code"] = 1


@app.route("/api/version")
def api_version():
    return jsonify(read_installed_version())


@app.route("/api/version/branches")
def api_version_branches():
    global _branches_cache
    now = time.time()
    if _branches_cache["data"] is not None and now - _branches_cache["ts"] < 300:
        return jsonify({"branches": _branches_cache["data"], "cached": True})
    # Clear stale local app cache so steamcmd fetches fresh data from Steam
    appinfo = os.path.expanduser("~/.steam/steam/appcache/appinfo.vdf")
    if os.path.exists(appinfo):
        os.remove(appinfo)
    stdout, _, _ = run_cmd(
        f'{STEAMCMD_PATH} +login anonymous +app_info_update 1 +app_info_print {STEAM_APP_ID} +quit',
        timeout=120
    )
    branches = parse_branches_vdf(stdout)
    _branches_cache["data"] = branches
    _branches_cache["ts"] = now
    return jsonify({"branches": branches, "cached": False})


@app.route("/api/version/update", methods=["POST"])
def api_version_update():
    global _update_job
    data = request.get_json(force=True, silent=True) or {}
    branch = data.get("branch", "public").strip()
    if not re.match(r'^[a-zA-Z0-9._-]+$', branch):
        return jsonify({"ok": False, "error": "Invalid branch name"})
    stdout, _, _ = run_cmd(f"systemctl is-active {SERVICE_NAME}")
    if stdout == "active":
        return jsonify({"ok": False, "error": "Server must be stopped before updating"})
    with _update_lock:
        if _update_job["running"]:
            return jsonify({"ok": False, "error": "An update is already in progress"})
        _update_job = {"running": True, "log": [], "exit_code": None, "done": False, "branch": branch}
    threading.Thread(target=_run_update_thread, args=(branch,), daemon=True).start()
    log_action("Game Update Started", f"branch: {branch}")
    return jsonify({"ok": True, "branch": branch})


@app.route("/api/version/update/status")
def api_version_update_status():
    with _update_lock:
        return jsonify({
            "running": _update_job["running"],
            "done": _update_job["done"],
            "exit_code": _update_job["exit_code"],
            "branch": _update_job["branch"],
            "log": list(_update_job["log"]),
        })


@app.route("/api/troubleshoot/diagnose")
def api_troubleshoot_diagnose():
    checks = []

    # SteamCMD installed
    steamcmd_ok = os.path.isfile(STEAMCMD_PATH)
    checks.append({
        "id": "steamcmd",
        "label": "SteamCMD installed",
        "status": "ok" if steamcmd_ok else "fail",
        "detail": STEAMCMD_PATH if steamcmd_ok else "Not found — install via 'apt-get install steamcmd'",
    })

    # 7D2D server binary present
    server_bin = os.path.join(SERVER_DIR, "7DaysToDieServer.x86_64")
    server_ok = os.path.isfile(server_bin)
    checks.append({
        "id": "server_files",
        "label": "7D2D server files present",
        "status": "ok" if server_ok else "fail",
        "detail": SERVER_DIR if server_ok else "Binary not found — use Install / Repair below",
    })

    # serverconfig.xml present
    config_ok = os.path.isfile(CONFIG_FILE)
    checks.append({
        "id": "serverconfig",
        "label": "serverconfig.xml present",
        "status": "ok" if config_ok else "fail",
        "detail": CONFIG_FILE if config_ok else "Missing — generated on first server start",
    })

    # systemd service installed
    _, _, svc_rc = run_cmd(f"systemctl cat {SERVICE_NAME}")
    svc_ok = svc_rc == 0
    checks.append({
        "id": "service",
        "label": f"{SERVICE_NAME}.service installed",
        "status": "ok" if svc_ok else "fail",
        "detail": f"/etc/systemd/system/{SERVICE_NAME}.service" if svc_ok else "Service unit not found",
    })

    # Disk space
    try:
        path = SERVER_DIR if os.path.isdir(SERVER_DIR) else "/"
        usage = shutil.disk_usage(path)
        free_gb = usage.free / (1024 ** 3)
        disk_ok = free_gb >= 5.0
        checks.append({
            "id": "disk",
            "label": "Disk space \u2265 5 GB free",
            "status": "ok" if disk_ok else "warn",
            "detail": f"{free_gb:.1f} GB free on {path}",
        })
    except Exception as e:
        checks.append({"id": "disk", "label": "Disk space \u2265 5 GB free", "status": "warn", "detail": str(e)})

    # Server running (info only)
    stdout, _, _ = run_cmd(f"systemctl is-active {SERVICE_NAME}")
    running = stdout == "active"
    if running:
        pid_out, _, _ = run_cmd(f"systemctl show -p MainPID --value {SERVICE_NAME}")
        pid = pid_out.strip() if pid_out and pid_out.strip() != "0" else None
        detail = f"Running (PID {pid})" if pid else "Running"
    else:
        detail = "Stopped"
    checks.append({"id": "server_running", "label": "Game server", "status": "info", "detail": detail})

    return jsonify({"checks": checks})


def _run_trouble_thread(action):
    global _trouble_job
    action_commands = {
        "install_steamcmd": "apt-get install -y steamcmd",
        "reinstall_steamcmd": "apt-get install --reinstall -y steamcmd",
        "install_game": (
            f'{STEAMCMD_PATH} +login anonymous'
            f' +force_install_dir "{SERVER_DIR}"'
            f' +app_update {STEAM_APP_ID} validate +quit'
        ),
    }
    cmd = action_commands.get(action)
    if not cmd:
        with _trouble_lock:
            _trouble_job["log"].append(f"Unknown action: {action}")
            _trouble_job["exit_code"] = 1
            _trouble_job["running"] = False
            _trouble_job["done"] = True
        return
    env = dict(os.environ)
    if action in ("install_steamcmd", "reinstall_steamcmd"):
        env["DEBIAN_FRONTEND"] = "noninteractive"
    try:
        proc = subprocess.Popen(
            cmd, shell=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, errors="replace", env=env
        )
        ansi_escape = re.compile(r'\x1b\[[0-9;]*m')
        for line in iter(proc.stdout.readline, ''):
            clean = ansi_escape.sub('', line).rstrip()
            with _trouble_lock:
                _trouble_job["log"].append(clean)
        proc.wait()
        suffix = "=== Complete ===" if proc.returncode == 0 else f"=== Failed (exit {proc.returncode}) ==="
        with _trouble_lock:
            _trouble_job["log"].append(suffix)
            _trouble_job["exit_code"] = proc.returncode
            _trouble_job["running"] = False
            _trouble_job["done"] = True
    except Exception as e:
        with _trouble_lock:
            _trouble_job["log"].append(f"Error: {e}")
            _trouble_job["exit_code"] = 1
            _trouble_job["running"] = False
            _trouble_job["done"] = True


@app.route("/api/troubleshoot/action", methods=["POST"])
def api_troubleshoot_action():
    global _trouble_job
    data = request.get_json(force=True, silent=True) or {}
    action = data.get("action", "").strip()
    valid_actions = ("install_steamcmd", "reinstall_steamcmd", "install_game")
    if action not in valid_actions:
        return jsonify({"ok": False, "error": "Unknown action"})
    with _trouble_lock:
        if _trouble_job["running"]:
            return jsonify({"ok": False, "error": "A troubleshoot action is already running"})
    with _update_lock:
        if _update_job["running"]:
            return jsonify({"ok": False, "error": "A game update is already running"})
    if action == "install_game":
        stdout, _, _ = run_cmd(f"systemctl is-active {SERVICE_NAME}")
        if stdout == "active":
            return jsonify({"ok": False, "error": "Stop the server before installing/repairing game files"})
    with _trouble_lock:
        _trouble_job = {"running": True, "log": [], "exit_code": None, "done": False, "action": action}
    threading.Thread(target=_run_trouble_thread, args=(action,), daemon=True).start()
    log_action(f"Troubleshoot: {action}")
    return jsonify({"ok": True, "action": action})


@app.route("/api/troubleshoot/status")
def api_troubleshoot_status():
    with _trouble_lock:
        return jsonify({
            "running": _trouble_job["running"],
            "done": _trouble_job["done"],
            "exit_code": _trouble_job["exit_code"],
            "action": _trouble_job["action"],
            "log": list(_trouble_job["log"]),
        })


@app.route("/api/troubleshoot/diskspace")
def api_troubleshoot_diskspace():
    def dir_size(path):
        total = 0
        try:
            for dirpath, _, filenames in os.walk(path):
                for f in filenames:
                    try:
                        total += os.path.getsize(os.path.join(dirpath, f))
                    except Exception:
                        pass
        except Exception:
            pass
        return total

    # Find all Unity output_log files (current session and old ones)
    output_logs = []
    for search_dir in [SERVER_DIR, os.path.join(SERVER_DIR, "7DaysToDieServer_Data")]:
        try:
            for entry in os.listdir(search_dir):
                if entry.startswith("output_log") and entry.endswith(".txt"):
                    p = os.path.join(search_dir, entry)
                    try:
                        output_logs.append({
                            "path": p,
                            "name": entry,
                            "size": os.path.getsize(p),
                            "mtime": os.path.getmtime(p),
                        })
                    except Exception:
                        pass
        except Exception:
            pass
    output_logs.sort(key=lambda x: x["mtime"], reverse=True)
    output_log_total = sum(f["size"] for f in output_logs)

    # Disk usage for key directories
    usage = shutil.disk_usage(SERVER_DIR if os.path.isdir(SERVER_DIR) else "/")

    sections = [
        {"label": "Saves", "path": SAVES_DIR, "size": dir_size(SAVES_DIR)},
        {"label": "Generated Worlds", "path": WORLDS_DIR, "size": dir_size(WORLDS_DIR)},
        {"label": "Backups", "path": BACKUPS_DIR, "size": dir_size(BACKUPS_DIR)},
        {"label": "Mod Store", "path": MOD_STORE_DIR, "size": dir_size(MOD_STORE_DIR)},
        {"label": "Unity Output Logs", "path": SERVER_DIR, "size": output_log_total},
    ]

    return jsonify({
        "disk_total": usage.total,
        "disk_used": usage.used,
        "disk_free": usage.free,
        "sections": sections,
        "output_logs": [{"name": f["name"], "size": f["size"]} for f in output_logs],
    })


@app.route("/api/troubleshoot/cleanlogs", methods=["POST"])
def api_troubleshoot_cleanlogs():
    # Find the PID of the running server so we can skip files it has open
    open_files = set()
    pid_out, _, _ = run_cmd(f"systemctl show -p MainPID --value {SERVICE_NAME}")
    pid = pid_out.strip() if pid_out and pid_out.strip() not in ("0", "") else None
    if pid:
        try:
            fd_dir = f"/proc/{pid}/fd"
            for fd in os.listdir(fd_dir):
                try:
                    target = os.readlink(os.path.join(fd_dir, fd))
                    open_files.add(target)
                except Exception:
                    pass
        except Exception:
            pass

    deleted = 0
    freed = 0
    skipped = 0
    for search_dir in [SERVER_DIR, os.path.join(SERVER_DIR, "7DaysToDieServer_Data")]:
        try:
            for entry in os.listdir(search_dir):
                if entry.startswith("output_log") and entry.endswith(".txt"):
                    p = os.path.join(search_dir, entry)
                    if p in open_files:
                        skipped += 1
                        continue
                    try:
                        freed += os.path.getsize(p)
                        os.remove(p)
                        deleted += 1
                    except Exception:
                        skipped += 1
        except Exception:
            pass

    log_action("Log Cleanup", f"{freed} bytes freed ({deleted} files deleted)")
    return jsonify({"ok": True, "deleted": deleted, "freed": freed, "skipped": skipped})


def get_mod_info(mod_path):
    folder_name = os.path.basename(mod_path)
    result = {
        "folder_name": folder_name,
        "display_name": folder_name,
        "version": None,
        "author": None,
        "description": None,
        "size": 0,
    }
    info_file = os.path.join(mod_path, "ModInfo.xml")
    if os.path.exists(info_file):
        try:
            tree = ET.parse(info_file)
            root = tree.getroot()
            mod_info = root.find("ModInfo") or root
            for child in mod_info:
                tag = child.tag.lower()
                val = child.get("value", "")
                if tag == "name" and val:
                    result["display_name"] = val
                elif tag == "version" and val:
                    result["version"] = val
                elif tag == "author" and val:
                    result["author"] = val
                elif tag == "description" and val:
                    result["description"] = val
        except Exception:
            pass
    try:
        for dirpath, _, filenames in os.walk(mod_path):
            for f in filenames:
                try:
                    result["size"] += os.path.getsize(os.path.join(dirpath, f))
                except Exception:
                    pass
    except Exception:
        pass
    return result


@app.route("/api/mods")
def api_mods():
    store = []
    if os.path.isdir(MOD_STORE_DIR):
        for entry in sorted(os.listdir(MOD_STORE_DIR)):
            p = os.path.join(MOD_STORE_DIR, entry)
            if os.path.isdir(p):
                store.append(get_mod_info(p))

    installed = []
    if os.path.isdir(MODS_DIR):
        for entry in sorted(os.listdir(MODS_DIR)):
            p = os.path.join(MODS_DIR, entry)
            if os.path.isdir(p):
                installed.append(get_mod_info(p))

    stdout, _, _ = run_cmd(f"systemctl is-active {SERVICE_NAME}")
    return jsonify({"store": store, "installed": installed, "server_running": stdout == "active"})


@app.route("/api/mods/upload", methods=["POST"])
def api_mods_upload():
    f = request.files.get("file")
    if not f:
        return jsonify({"ok": False, "error": "No file provided"})
    if not f.filename.lower().endswith(".zip"):
        return jsonify({"ok": False, "error": "Only .zip files are accepted"})
    try:
        with zipfile.ZipFile(f) as z:
            names = z.namelist()
            for name in names:
                if name.startswith("/") or ".." in name:
                    return jsonify({"ok": False, "error": "Invalid zip content (path traversal detected)"})
            # Determine top-level folder name(s)
            top_levels = set(n.split("/")[0] for n in names if n.split("/")[0])
            if not top_levels:
                return jsonify({"ok": False, "error": "Zip appears to be empty"})
            os.makedirs(MOD_STORE_DIR, exist_ok=True)
            z.extractall(MOD_STORE_DIR)
    except zipfile.BadZipFile:
        return jsonify({"ok": False, "error": "File is not a valid zip archive"})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})
    mod_name = sorted(top_levels)[0]
    log_action("Mod Uploaded", mod_name)
    return jsonify({"ok": True, "mod_name": mod_name})


def _validate_mod_name(name):
    if not name or "/" in name or ".." in name or name.startswith("."):
        return False
    return True


@app.route("/api/mods/install", methods=["POST"])
def api_mods_install():
    data = request.get_json(force=True, silent=True) or {}
    mod = data.get("mod", "")
    if not _validate_mod_name(mod):
        return jsonify({"ok": False, "error": "Invalid mod name"})
    src = os.path.join(MOD_STORE_DIR, mod)
    dst = os.path.join(MODS_DIR, mod)
    if not os.path.isdir(src):
        return jsonify({"ok": False, "error": "Mod not found in store"})
    if os.path.exists(dst):
        return jsonify({"ok": False, "error": "Mod is already installed"})
    try:
        shutil.copytree(src, dst)
        log_action("Mod Installed", mod)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/mods/uninstall", methods=["POST"])
def api_mods_uninstall():
    data = request.get_json(force=True, silent=True) or {}
    mod = data.get("mod", "")
    if not _validate_mod_name(mod):
        return jsonify({"ok": False, "error": "Invalid mod name"})
    src = os.path.join(MODS_DIR, mod)
    if not os.path.isdir(src):
        return jsonify({"ok": False, "error": "Mod is not installed"})
    os.makedirs(MOD_STORE_DIR, exist_ok=True)
    dst = os.path.join(MOD_STORE_DIR, mod)
    # If already in store (e.g. from a previous partial uninstall), remove it first
    if os.path.exists(dst):
        shutil.rmtree(dst)
    try:
        shutil.move(src, dst)
        log_action("Mod Uninstalled", mod)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/mods/delete", methods=["POST"])
def api_mods_delete():
    data = request.get_json(force=True, silent=True) or {}
    mod = data.get("mod", "")
    if not _validate_mod_name(mod):
        return jsonify({"ok": False, "error": "Invalid mod name"})
    mod_path = os.path.join(MOD_STORE_DIR, mod)
    if not os.path.isdir(mod_path):
        return jsonify({"ok": False, "error": "Mod not found in store"})
    # Safety: ensure we're still inside MOD_STORE_DIR
    if not os.path.realpath(mod_path).startswith(os.path.realpath(MOD_STORE_DIR) + os.sep):
        return jsonify({"ok": False, "error": "Path traversal denied"})
    try:
        shutil.rmtree(mod_path)
        log_action("Mod Deleted", mod)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)
