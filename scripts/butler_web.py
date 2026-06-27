#!/usr/bin/env python3
"""
butler_web.py  — Butler Pi web server
Bind: 0.0.0.0:8765 — accessible depuis le LAN local.
URLs: http://192.168.1.50:8765/ et http://192.168.1.50:8765/face
"""
import array, base64, datetime, hashlib, hmac, http.cookies, http.server, json, math, os, queue, re, secrets, sqlite3, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request, uuid, wave

HOST, PORT = "0.0.0.0", 8765
_DIR          = os.path.dirname(os.path.abspath(__file__))
BUTLER_CLI    = os.path.join(_DIR, "butler_cli.py")
BUTLER_TTS    = os.path.join(_DIR, "butler_tts.py")
WHISPER_CLI   = "/home/arnold/assistant/whisper.cpp/build/bin/whisper-cli"
WHISPER_TINY  = "/mnt/downloads/assistant/whisper-models/ggml-tiny.bin"
WHISPER_BASE  = "/mnt/downloads/assistant/whisper-models/ggml-base.bin"
VOICE_TMP     = "/mnt/downloads/assistant/tmp/web_voice"
TTS_TMP       = "/mnt/downloads/assistant/tmp/tts"
HISTORY_FILE  = "/mnt/downloads/assistant/logs/butler_history.jsonl"
DB_PATH       = "/mnt/downloads/assistant/data/butler_platform.sqlite3"
HA_LAST_CALL_FILE = "/mnt/downloads/assistant/logs/butler_ha_last.json"
HA_ENV_PATH   = "/home/arnold/assistant/config/home_assistant.env"
TTS_CONFIG_PATH = "/home/arnold/assistant/config/tts_config.json"
UI_HTML_PATH   = os.path.join(_DIR, "butler_ui.html")
FACE_HTML_PATH = os.path.join(_DIR, "butler_face.html")
ADMIN_USERNAME = os.environ.get("BUTLER_ADMIN_USER", "Alfred")
ADMIN_PASSWORD = os.environ.get("BUTLER_ADMIN_PASSWORD", "CHANGE_ME_BEFORE_DEPLOY")
SESSION_COOKIE = "butler_session"
SESSION_TTL_SECONDS = 60 * 60 * 24 * 30

# Injecter set_face_state dans ha_whitelist_control (après sa définition)
def _inject_ha_hook():
    try:
        import sys as _sys
        _scripts = os.path.dirname(os.path.abspath(__file__))
        if _scripts not in _sys.path:
            _sys.path.insert(0, _scripts)
        import ha_whitelist_control as _hac
        _hac._face_hook = None  # sera mis à jour après définition de set_face_state
    except Exception:
        pass
_inject_ha_hook()

DB_LOCK = threading.RLock()
_db_ready = False

BACKGROUND_PALETTES = [
    {"id": "butler-violet", "name": "Butler violet", "colors": ["#080313", "#211044", "#6d28d9", "#d946ef", "#22d3ee"]},
    {"id": "aurora-calm", "name": "Aurora calme", "colors": ["#06121f", "#123b46", "#1d7a7a", "#78ffd6", "#f7d794"]},
    {"id": "midnight-lux", "name": "Midnight luxe", "colors": ["#030712", "#111827", "#312e81", "#7c3aed", "#f8fafc"]},
    {"id": "ember-room", "name": "Ember room", "colors": ["#09090b", "#3f1d38", "#9d174d", "#f97316", "#fde68a"]},
    {"id": "mural-souls", "name": "Mural of Souls", "colors": ["#070014", "#1b063b", "#45136b", "#6d28d9", "#e879f9"]},
    {"id": "glass-ocean", "name": "Glass ocean", "colors": ["#020617", "#082f49", "#0e7490", "#22d3ee", "#ccfbf1"]},
]

BACKGROUND_STYLES = [
    {"id": "mural", "name": "Mural vivant", "description": "Colonnes lumineuses lentes, style Fondation."},
    {"id": "psp", "name": "PSP waves", "description": "Ondes fluides et profondes."},
    {"id": "aurora", "name": "Aurora", "description": "Nappes modernes, douces et texturées."},
    {"id": "mesh", "name": "Mesh premium", "description": "Dégradé animé en couches."},
    {"id": "studio", "name": "Studio noir", "description": "Fond sobre, lisible, léger mouvement."},
]

VOICE_PRESETS = [
    {"id": "fr-classic", "name": "Francais classique", "engine": "auto", "voice": "fr", "espeak_voice": "fr-fr", "speed": 145, "pitch": 50, "amplitude": 120},
    {"id": "fr-soft", "name": "Francais doux", "engine": "auto", "voice": "fr", "espeak_voice": "fr-fr", "speed": 132, "pitch": 58, "amplitude": 112},
    {"id": "fr-deep", "name": "Majordome grave", "engine": "auto", "voice": "fr", "espeak_voice": "fr-fr", "speed": 128, "pitch": 32, "amplitude": 126},
    {"id": "fr-fast", "name": "Francais vif", "engine": "auto", "voice": "fr", "espeak_voice": "fr-fr", "speed": 162, "pitch": 54, "amplitude": 118},
    {"id": "jarvis", "name": "Jarvis net", "engine": "auto", "voice": "fr", "espeak_voice": "fr-fr", "speed": 154, "pitch": 42, "amplitude": 130},
    {"id": "en-classic", "name": "English classic", "engine": "auto", "voice": "en", "espeak_voice": "en-gb", "speed": 145, "pitch": 48, "amplitude": 120},
]

ADDRESS_MODES = [
    {"id": "neutral", "name": "Neutre"},
    {"id": "formal", "name": "Formel"},
    {"id": "friendly", "name": "Chaleureux"},
    {"id": "sir", "name": "Monsieur"},
]

DEFAULT_PREFERENCES = {
    "background": {
        "palette": "butler-violet",
        "style": "mural",
        "motion": 0.65,
        "texture": 0.75,
    },
    "butler": {
        "name": "Butler",
        "address_mode": "neutral",
        "voice": "jarvis",
        "voice_engine": "auto",
        "voice_language": "fr",
        "espeak_voice": "fr-fr",
        "voice_speed": 154,
        "voice_pitch": 42,
        "voice_amplitude": 130,
        "wake_word": "butler",
        "wake_word_enabled": False,
        "tts_enabled": False,
    },
    "privacy": {
        "camera_enabled": False,
        "face_recognition_enabled": False,
        "remember_history": True,
    },
}

def _now_iso():
    return datetime.datetime.now().isoformat(timespec="seconds")


def _json_dumps(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def _json_loads(text, default=None):
    try:
        return json.loads(text) if text else (default if default is not None else {})
    except Exception:
        return default if default is not None else {}


def _deep_merge(base, updates):
    out = json.loads(json.dumps(base))
    if not isinstance(updates, dict):
        return out
    for key, value in updates.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def platform_library():
    return {
        "background_palettes": BACKGROUND_PALETTES,
        "background_styles": BACKGROUND_STYLES,
        "voice_presets": VOICE_PRESETS,
        "address_modes": ADDRESS_MODES,
        "device_types": ["microphone", "camera", "speaker", "display", "sensor"],
        "integration_kinds": ["home_assistant", "sonarr", "radarr", "apple_music", "media_player"],
        "schedule_types": ["once", "daily", "interval_minutes"],
    }


def _connect_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    db = sqlite3.connect(DB_PATH, timeout=10)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def _password_hash(password, salt=None):
    if salt is None:
        salt = secrets.token_urlsafe(18)
    iterations = 200_000
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"pbkdf2_sha256${iterations}${salt}${base64.urlsafe_b64encode(digest).decode('ascii')}"


def _verify_password(password, stored):
    try:
        algo, iterations, salt, encoded = str(stored).split("$", 3)
        if algo != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), int(iterations))
        expected = base64.urlsafe_b64encode(digest).decode("ascii")
        return hmac.compare_digest(expected, encoded)
    except Exception:
        return False


def ensure_db():
    global _db_ready
    if _db_ready:
        return
    with DB_LOCK:
        if _db_ready:
            return
        with _connect_db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                role TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                approved_at TEXT
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at REAL NOT NULL,
                expires_at REAL NOT NULL,
                last_seen REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS preferences (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
                timestamp TEXT NOT NULL,
                source TEXT,
                input_text TEXT,
                resolved_mode TEXT,
                butler_output TEXT,
                meta TEXT
            );
            CREATE TABLE IF NOT EXISTS devices (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                name TEXT NOT NULL,
                location TEXT,
                url TEXT,
                status TEXT NOT NULL DEFAULT 'configured',
                config TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS routines (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                command TEXT NOT NULL,
                schedule_type TEXT NOT NULL,
                schedule_value TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                next_run REAL,
                last_run REAL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS integrations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                name TEXT NOT NULL,
                base_url TEXT,
                api_key TEXT,
                enabled INTEGER NOT NULL DEFAULT 1,
                config TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """)
            row = db.execute("SELECT id,status,role FROM users WHERE username=?", (ADMIN_USERNAME,)).fetchone()
            if row is None:
                now = _now_iso()
                db.execute(
                    "INSERT INTO users(username,display_name,password_hash,status,role,created_at,approved_at) VALUES(?,?,?,?,?,?,?)",
                    (ADMIN_USERNAME, ADMIN_USERNAME, _password_hash(ADMIN_PASSWORD), "approved", "admin", now, now),
                )
            else:
                db.execute(
                    "UPDATE users SET status='approved', role='admin', approved_at=COALESCE(approved_at, ?) WHERE username=?",
                    (_now_iso(), ADMIN_USERNAME),
                )
            db.commit()
        _db_ready = True


def _row_to_user(row):
    if not row:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "status": row["status"],
        "role": row["role"],
        "created_at": row["created_at"],
        "approved_at": row["approved_at"],
    }


def create_user(username, password, display_name=""):
    ensure_db()
    username = re.sub(r"\s+", "", str(username or "")).strip()
    display_name = str(display_name or username).strip()[:80] or username
    if not re.match(r"^[A-Za-z0-9_.-]{3,40}$", username):
        return False, "Identifiant invalide: 3 a 40 caracteres, lettres/chiffres/._-."
    if len(str(password or "")) < 6:
        return False, "Mot de passe trop court."
    try:
        now = _now_iso()
        with DB_LOCK, _connect_db() as db:
            db.execute(
                "INSERT INTO users(username,display_name,password_hash,status,role,created_at) VALUES(?,?,?,?,?,?)",
                (username, display_name, _password_hash(password), "pending", "user", now),
            )
            db.commit()
        return True, "Compte cree. En attente de validation admin."
    except sqlite3.IntegrityError:
        return False, "Cet identifiant existe deja."


def authenticate_user(username, password):
    ensure_db()
    with _connect_db() as db:
        row = db.execute("SELECT * FROM users WHERE username=?", (str(username or "").strip(),)).fetchone()
    if not row or not _verify_password(str(password or ""), row["password_hash"]):
        return None, "Identifiant ou mot de passe incorrect."
    if row["status"] != "approved":
        return None, f"Compte {row['status']}. Validation admin requise."
    return _row_to_user(row), None


def create_session(user_id):
    ensure_db()
    token = secrets.token_urlsafe(32)
    now = time.time()
    expires = now + SESSION_TTL_SECONDS
    with DB_LOCK, _connect_db() as db:
        db.execute(
            "INSERT INTO sessions(token,user_id,created_at,expires_at,last_seen) VALUES(?,?,?,?,?)",
            (token, user_id, now, expires, now),
        )
        db.commit()
    return token, expires


def delete_session(token):
    if not token:
        return
    ensure_db()
    with DB_LOCK, _connect_db() as db:
        db.execute("DELETE FROM sessions WHERE token=?", (token,))
        db.commit()


def _cookie_token(headers):
    raw = headers.get("Cookie", "")
    if not raw:
        return ""
    try:
        cookie = http.cookies.SimpleCookie()
        cookie.load(raw)
        morsel = cookie.get(SESSION_COOKIE)
        return morsel.value if morsel else ""
    except Exception:
        return ""


def get_session_user(headers):
    ensure_db()
    token = _cookie_token(headers)
    auth = headers.get("Authorization", "")
    if not token and auth.startswith("Bearer "):
        token = auth[7:].strip()
    if not token:
        return None, ""
    now = time.time()
    with DB_LOCK, _connect_db() as db:
        row = db.execute(
            "SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=? AND s.expires_at>?",
            (token, now),
        ).fetchone()
        if not row:
            db.execute("DELETE FROM sessions WHERE token=? OR expires_at<=?", (token, now))
            db.commit()
            return None, token
        db.execute("UPDATE sessions SET last_seen=? WHERE token=?", (now, token))
        db.commit()
    return _row_to_user(row), token


def get_preferences(user_id):
    prefs = json.loads(json.dumps(DEFAULT_PREFERENCES))
    if not user_id:
        return prefs
    ensure_db()
    with _connect_db() as db:
        row = db.execute("SELECT data FROM preferences WHERE user_id=?", (user_id,)).fetchone()
    if row:
        prefs = _deep_merge(prefs, _json_loads(row["data"], {}))
    return prefs


def save_preferences(user_id, updates):
    ensure_db()
    prefs = _deep_merge(get_preferences(user_id), updates)
    now = _now_iso()
    with DB_LOCK, _connect_db() as db:
        db.execute(
            "INSERT INTO preferences(user_id,data,updated_at) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET data=excluded.data, updated_at=excluded.updated_at",
            (user_id, _json_dumps(prefs), now),
        )
        db.commit()
    return prefs


def log_history_db(entry):
    ensure_db()
    user_id = entry.get("user_id")
    meta = {k: v for k, v in entry.items() if k not in ("user_id", "timestamp", "source", "input_text", "transcript", "resolved_mode", "butler_output")}
    input_text = entry.get("input_text") or entry.get("transcript") or ""
    try:
        with DB_LOCK, _connect_db() as db:
            db.execute(
                "INSERT INTO history(user_id,timestamp,source,input_text,resolved_mode,butler_output,meta) VALUES(?,?,?,?,?,?,?)",
                (user_id, entry.get("timestamp") or _now_iso(), entry.get("source"), input_text,
                 entry.get("resolved_mode"), entry.get("butler_output"), _json_dumps(meta)),
            )
            db.commit()
    except Exception:
        pass


def read_history_db(limit=20, user_id=None):
    ensure_db()
    limit = max(1, min(int(limit or 20), 200))
    with _connect_db() as db:
        if user_id:
            rows = db.execute(
                "SELECT * FROM history WHERE user_id=? ORDER BY id DESC LIMIT ?",
                (user_id, limit),
            ).fetchall()
        else:
            rows = db.execute("SELECT * FROM history ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    out = []
    for row in rows:
        item = dict(row)
        item["meta"] = _json_loads(item.get("meta"), {})
        out.append(item)
    return out


def admin_list_users():
    ensure_db()
    with _connect_db() as db:
        rows = db.execute(
            "SELECT id,username,display_name,status,role,created_at,approved_at FROM users ORDER BY status='pending' DESC, id DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def admin_set_user_status(user_id, status):
    if status not in ("approved", "pending", "rejected"):
        raise ValueError("status invalide")
    ensure_db()
    with DB_LOCK, _connect_db() as db:
        row = db.execute("SELECT username,role FROM users WHERE id=?", (int(user_id),)).fetchone()
        if row and row["role"] == "admin" and row["username"] == ADMIN_USERNAME and status != "approved":
            raise ValueError("Le compte admin integre doit rester approuve.")
        db.execute(
            "UPDATE users SET status=?, approved_at=CASE WHEN ?='approved' THEN ? ELSE approved_at END WHERE id=?",
            (status, status, _now_iso(), int(user_id)),
        )
        db.commit()


def list_devices():
    ensure_db()
    with _connect_db() as db:
        rows = db.execute("SELECT * FROM devices ORDER BY type,name").fetchall()
    return [{**dict(r), "config": _json_loads(r["config"], {})} for r in rows]


def save_device(data):
    ensure_db()
    now = _now_iso()
    dtype = str(data.get("type") or "microphone")[:40]
    name = str(data.get("name") or dtype).strip()[:80]
    location = str(data.get("location") or "").strip()[:80]
    url = str(data.get("url") or "").strip()[:300]
    status = str(data.get("status") or "configured")[:40]
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    with DB_LOCK, _connect_db() as db:
        if data.get("id"):
            db.execute(
                "UPDATE devices SET type=?,name=?,location=?,url=?,status=?,config=?,updated_at=? WHERE id=?",
                (dtype, name, location, url, status, _json_dumps(config), now, int(data["id"])),
            )
            did = int(data["id"])
        else:
            cur = db.execute(
                "INSERT INTO devices(type,name,location,url,status,config,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (dtype, name, location, url, status, _json_dumps(config), now, now),
            )
            did = cur.lastrowid
        db.commit()
    return did


def delete_device(device_id):
    ensure_db()
    with DB_LOCK, _connect_db() as db:
        db.execute("DELETE FROM devices WHERE id=?", (int(device_id),))
        db.commit()


def list_integrations(include_secrets=False):
    ensure_db()
    with _connect_db() as db:
        rows = db.execute("SELECT * FROM integrations ORDER BY kind,name").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["config"] = _json_loads(item.get("config"), {})
        if item.get("api_key") and not include_secrets:
            item["api_key"] = "********"
        out.append(item)
    return out


def get_integration(kind):
    ensure_db()
    with _connect_db() as db:
        row = db.execute(
            "SELECT * FROM integrations WHERE kind=? AND enabled=1 ORDER BY id DESC LIMIT 1",
            (kind,),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["config"] = _json_loads(item.get("config"), {})
    return item


def save_integration(data):
    ensure_db()
    now = _now_iso()
    kind = str(data.get("kind") or "home_assistant").strip()[:40]
    name = str(data.get("name") or kind).strip()[:80]
    base_url = str(data.get("base_url") or "").strip().rstrip("/")[:300]
    api_key = str(data.get("api_key") or "").strip()
    enabled = 1 if data.get("enabled", True) else 0
    config = data.get("config") if isinstance(data.get("config"), dict) else {}
    with DB_LOCK, _connect_db() as db:
        if data.get("id"):
            old = db.execute("SELECT api_key FROM integrations WHERE id=?", (int(data["id"]),)).fetchone()
            if api_key == "********" and old:
                api_key = old["api_key"] or ""
            db.execute(
                "UPDATE integrations SET kind=?,name=?,base_url=?,api_key=?,enabled=?,config=?,updated_at=? WHERE id=?",
                (kind, name, base_url, api_key, enabled, _json_dumps(config), now, int(data["id"])),
            )
            iid = int(data["id"])
        else:
            cur = db.execute(
                "INSERT INTO integrations(kind,name,base_url,api_key,enabled,config,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (kind, name, base_url, api_key, enabled, _json_dumps(config), now, now),
            )
            iid = cur.lastrowid
        db.commit()
    return iid


def delete_integration(integration_id):
    ensure_db()
    with DB_LOCK, _connect_db() as db:
        db.execute("DELETE FROM integrations WHERE id=?", (int(integration_id),))
        db.commit()


def _next_run_for(schedule_type, schedule_value, after=None):
    after = after or time.time()
    if schedule_type == "interval_minutes":
        try:
            return after + max(1, float(schedule_value)) * 60
        except Exception:
            return after + 3600
    if schedule_type == "daily":
        try:
            hh, mm = str(schedule_value).split(":", 1)
            now = datetime.datetime.now()
            target = now.replace(hour=int(hh), minute=int(mm), second=0, microsecond=0)
            if target.timestamp() <= after:
                target += datetime.timedelta(days=1)
            return target.timestamp()
        except Exception:
            return after + 86400
    if schedule_type == "once":
        try:
            return datetime.datetime.fromisoformat(str(schedule_value)).timestamp()
        except Exception:
            return after
    return after + 3600


def list_routines():
    ensure_db()
    with _connect_db() as db:
        rows = db.execute("SELECT * FROM routines ORDER BY enabled DESC,next_run,name").fetchall()
    return [dict(r) for r in rows]


def save_routine(data):
    ensure_db()
    now = _now_iso()
    name = str(data.get("name") or "Routine").strip()[:80]
    command = str(data.get("command") or "").strip()[:800]
    schedule_type = str(data.get("schedule_type") or "daily").strip()
    if schedule_type not in ("once", "daily", "interval_minutes"):
        schedule_type = "daily"
    schedule_value = str(data.get("schedule_value") or ("08:00" if schedule_type == "daily" else "60")).strip()[:80]
    enabled = 1 if data.get("enabled", True) else 0
    next_run = _next_run_for(schedule_type, schedule_value)
    with DB_LOCK, _connect_db() as db:
        if data.get("id"):
            db.execute(
                "UPDATE routines SET name=?,command=?,schedule_type=?,schedule_value=?,enabled=?,next_run=?,updated_at=? WHERE id=?",
                (name, command, schedule_type, schedule_value, enabled, next_run, now, int(data["id"])),
            )
            rid = int(data["id"])
        else:
            cur = db.execute(
                "INSERT INTO routines(name,command,schedule_type,schedule_value,enabled,next_run,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?)",
                (name, command, schedule_type, schedule_value, enabled, next_run, now, now),
            )
            rid = cur.lastrowid
        db.commit()
    return rid


def delete_routine(routine_id):
    ensure_db()
    with DB_LOCK, _connect_db() as db:
        db.execute("DELETE FROM routines WHERE id=?", (int(routine_id),))
        db.commit()


def load_tts_config():
    return _read_json_file(TTS_CONFIG_PATH, {}) or {}


def save_tts_config(data):
    current = load_tts_config()
    allowed = {"enabled_by_default", "default_engine", "default_voice", "max_chars", "output_dir", "espeak_voice", "espeak_speed", "espeak_amplitude", "espeak_pitch"}
    for key in allowed:
        if key in data:
            current[key] = data[key]
    os.makedirs(os.path.dirname(TTS_CONFIG_PATH), exist_ok=True)
    with open(TTS_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(current, f, ensure_ascii=False, indent=2)
        f.write("\n")
    return current


def _http_json(url, method="GET", headers=None, payload=None, timeout=8):
    body = None
    hdrs = dict(headers or {})
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if not raw:
            return {"status": resp.status}
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {"status": resp.status, "text": raw.decode("utf-8", errors="replace")[:1000]}


def test_integration(kind, data=None):
    data = data or {}
    if data.get("id") and not data.get("base_url"):
        current = next((x for x in list_integrations(include_secrets=True) if x["id"] == data.get("id")), None)
        if current:
            data = current
    kind = str(kind or data.get("kind") or "").strip()
    if kind in ("sonarr", "radarr"):
        base = str(data.get("base_url") or "").strip().rstrip("/")
        key = str(data.get("api_key") or "").strip()
        if key == "********":
            saved = get_integration(kind)
            key = (saved or {}).get("api_key", "")
        if not base or not key:
            return {"ok": False, "message": "base_url et api_key requis"}
        try:
            info = _http_json(f"{base}/api/v3/system/status", headers={"X-Api-Key": key})
            return {"ok": True, "message": f"{kind} joignable", "version": info.get("version")}
        except Exception as e:
            return {"ok": False, "message": str(e)}
    if kind == "home_assistant":
        st = get_status().get("home_assistant", {})
        return {"ok": bool(st.get("reachable")), "message": "Home Assistant joignable" if st.get("reachable") else "Home Assistant non joignable"}
    if kind in ("apple_music", "media_player"):
        return {"ok": True, "message": "Configuration enregistree. Execution via media_player/Home Assistant recommandee."}
    return {"ok": False, "message": "integration inconnue"}


def arr_request(kind, endpoint, query=None, method="GET", payload=None):
    integ = get_integration(kind)
    if not integ:
        return {"ok": False, "error": f"{kind} non configure dans le backend"}
    base = str(integ.get("base_url") or "").rstrip("/")
    api_key = integ.get("api_key") or ""
    if not base or not api_key:
        return {"ok": False, "error": f"{kind}: base_url/api_key manquants"}
    url = f"{base}/api/v3/{endpoint.lstrip('/')}"
    if query:
        url += "?" + urllib.parse.urlencode(query)
    try:
        data = _http_json(url, method=method, headers={"X-Api-Key": api_key}, payload=payload, timeout=15)
        return {"ok": True, "data": data}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:800]
        return {"ok": False, "error": f"HTTP {e.code}: {detail}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def arr_lookup(kind, term):
    endpoint = "movie/lookup" if kind == "radarr" else "series/lookup"
    return arr_request(kind, endpoint, query={"term": term})


def arr_add(kind, title):
    lookup = arr_lookup(kind, title)
    if not lookup.get("ok"):
        return lookup
    results = lookup.get("data") or []
    if not isinstance(results, list) or not results:
        return {"ok": False, "error": f"Aucun resultat {kind} pour {title}"}
    integ = get_integration(kind) or {}
    cfg = integ.get("config") or {}
    root = cfg.get("rootFolderPath")
    quality = cfg.get("qualityProfileId")
    if not root or not quality:
        return {"ok": False, "error": f"{kind}: configure rootFolderPath et qualityProfileId dans Backend > Integrations"}
    item = results[0]
    if kind == "radarr":
        payload = {
            **item,
            "rootFolderPath": root,
            "qualityProfileId": int(quality),
            "monitored": bool(cfg.get("monitored", True)),
            "minimumAvailability": cfg.get("minimumAvailability", "announced"),
            "addOptions": {"searchForMovie": bool(cfg.get("search", True))},
        }
        added = arr_request("radarr", "movie", method="POST", payload=payload)
    else:
        payload = {
            **item,
            "rootFolderPath": root,
            "qualityProfileId": int(quality),
            "languageProfileId": int(cfg.get("languageProfileId", 1)),
            "monitored": bool(cfg.get("monitored", True)),
            "seasonFolder": bool(cfg.get("seasonFolder", True)),
            "addOptions": {"searchForMissingEpisodes": bool(cfg.get("search", True))},
        }
        added = arr_request("sonarr", "series", method="POST", payload=payload)
    if not added.get("ok"):
        return added
    name = item.get("title") or item.get("name") or title
    return {"ok": True, "message": f"{name} ajoute dans {kind}", "data": added.get("data")}


def _load_ha_env():
    env = {}
    try:
        with open(HA_ENV_PATH, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if "=" in line and not line.startswith("#"):
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    except Exception:
        pass
    return env


def ha_service(domain, service, payload):
    env = _load_ha_env()
    token = env.get("HA_TOKEN", "")
    ha_url = env.get("HA_URL", "http://localhost:8123").rstrip("/")
    if not token or token == "PASTE_LONG_LIVED_ACCESS_TOKEN_HERE":
        return {"ok": False, "error": "Home Assistant token manquant"}
    try:
        data = _http_json(
            f"{ha_url}/api/services/{domain}/{service}",
            method="POST",
            headers={"Authorization": f"Bearer {token}"},
            payload=payload,
            timeout=10,
        )
        return {"ok": True, "data": data}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def play_media_on_speaker(text, entity_id=None):
    integ = get_integration("media_player") or get_integration("apple_music")
    cfg = (integ or {}).get("config") or {}
    entity = entity_id or cfg.get("default_entity_id") or cfg.get("entity_id")
    if not entity:
        return {"ok": False, "error": "Configure default_entity_id pour media_player/apple_music"}
    payload = {
        "entity_id": entity,
        "media_content_id": text,
        "media_content_type": cfg.get("media_content_type", "music"),
    }
    return ha_service("media_player", "play_media", payload)


def maybe_handle_service_intent(text):
    raw = str(text or "").strip()
    t = raw.lower()
    m = re.search(r"ajoute(?:r)?\s+(?:le\s+film\s+|film\s+)?(.+?)\s+(?:sur|via|dans)\s+radarr", t)
    if m:
        result = arr_add("radarr", m.group(1).strip(" .?!"))
        return result.get("message") if result.get("ok") else f"Radarr: {result.get('error')}"
    m = re.search(r"ajoute(?:r)?\s+(?:la\s+serie\s+|la\s+série\s+|serie\s+|série\s+)?(.+?)\s+(?:sur|via|dans)\s+sonarr", t)
    if m:
        result = arr_add("sonarr", m.group(1).strip(" .?!"))
        return result.get("message") if result.get("ok") else f"Sonarr: {result.get('error')}"
    m = re.search(r"lance\s+(.+?)\s+sur\s+(?:l[' ]?enceinte\s+)?(.+)$", t)
    if m and ("sejour" in m.group(2) or "séjour" in m.group(2) or "salon" in m.group(2)):
        result = play_media_on_speaker(m.group(1).strip(" .?!"))
        return "Lecture envoyee au media player" if result.get("ok") else f"Media: {result.get('error')}"
    return None


_routine_thread_started = False


def routine_scheduler_loop():
    while True:
        try:
            ensure_db()
            now = time.time()
            with DB_LOCK, _connect_db() as db:
                rows = db.execute(
                    "SELECT * FROM routines WHERE enabled=1 AND next_run IS NOT NULL AND next_run<=? ORDER BY next_run LIMIT 5",
                    (now,),
                ).fetchall()
                for row in rows:
                    rid = row["id"]
                    cmd = row["command"]
                    schedule_type = row["schedule_type"]
                    schedule_value = row["schedule_value"]
                    db.execute("UPDATE routines SET last_run=?, next_run=? WHERE id=?", (now, _next_run_for(schedule_type, schedule_value, now), rid))
                    threading.Thread(target=run_butler, args=(cmd,), kwargs={"no_llm": True, "chat": False}, daemon=True).start()
                db.commit()
        except Exception as exc:
            sys.stderr.write(f"[butler_web] routine scheduler: {exc}\n")
        time.sleep(30)


def start_routine_scheduler():
    global _routine_thread_started
    if _routine_thread_started:
        return
    _routine_thread_started = True
    th = threading.Thread(target=routine_scheduler_loop, daemon=True)
    th.start()

# Load UI HTML at startup (separate file avoids Python escaping headaches)
try:
    with open(UI_HTML_PATH, encoding="utf-8") as f:
        PAGE_HTML = f.read()
except FileNotFoundError:
    PAGE_HTML = "<h1>butler_ui.html not found</h1>"
try:
    with open(FACE_HTML_PATH, encoding="utf-8") as _f:
        FACE_HTML = _f.read()
except FileNotFoundError:
    FACE_HTML = "<h1>butler_face.html not found</h1>"
# ─── Face state + SSE broadcast ──────────────────────────────────────────────
_face_state    = {"state": "idle", "tone": "neutral", "intensity": 0.5, "message": "", "timestamp": int(time.time())}
_sse_clients   = set()          # Queue objects, one per connected SSE client
_sse_lock      = threading.Lock()
_pending_face_timer = None
_pending_face_lock  = threading.Lock()
_face_started  = time.time()    # pour uptime admin

# Voice config constants (modifiables sans redémarrer)
VOICE_SAMPLE_RATE        = 16000
VOICE_START_THRESHOLD    = 0.015   # RMS seuil début parole
VOICE_STOP_THRESHOLD     = 0.008   # RMS seuil silence
VOICE_START_FRAMES       = 6       # frames consécutives pour déclencher
VOICE_SILENCE_TIMEOUT_MS = 1100    # silence avant stop (ms)
VOICE_MAX_RECORD_SECONDS = 18      # durée max absolue
VOICE_MIN_RECORD_SECONDS = 0.4     # durée min pour éviter faux départs
VOICE_PRE_ROLL_MS        = 180     # buffer avant début parole (ms)

def _cancel_face_timer():
    global _pending_face_timer
    with _pending_face_lock:
        if _pending_face_timer:
            try:
                _pending_face_timer.cancel()
            except Exception:
                pass
            _pending_face_timer = None


def _sanitize_extra(extra):
    clean = {}
    for key, value in extra.items():
        if not key or key.startswith("_"):
            continue
        if key == "envelope" and isinstance(value, list):
            vals = []
            for item in value[:4000]:
                try:
                    vals.append(round(max(0.0, min(1.0, float(item))), 3))
                except Exception:
                    pass
            clean[key] = vals
        elif key in ("voiceLevel", "voice_level"):
            try:
                clean["voiceLevel"] = round(max(0.0, min(1.0, float(value))), 3)
            except Exception:
                pass
        elif key in ("envelopeStepMs", "chunk_ms", "envelope_step_ms"):
            try:
                clean["envelopeStepMs"] = max(20, min(250, int(value)))
            except Exception:
                pass
        elif key in ("durationMs", "duration_ms"):
            try:
                clean["durationMs"] = max(0, int(value))
            except Exception:
                pass
        elif key in ("audioUrl", "audio_url") and isinstance(value, str):
            clean["audioUrl"] = value[:300]
        elif isinstance(value, (str, int, float, bool)) or value is None:
            clean[key] = value[:500] if isinstance(value, str) else value
    return clean


def _sse_broadcast(payload: dict):
    """Pousse un message JSON à tous les clients SSE connectés."""
    event_payload = dict(payload)
    event_payload.setdefault("timestamp", int(time.time()))
    msg = "event: face\n" + "data: " + json.dumps(event_payload, ensure_ascii=False) + "\n\n"
    dead = set()
    with _sse_lock:
        for q in list(_sse_clients):
            try:
                q.put_nowait(msg)
            except Exception:
                dead.add(q)
        for q in dead:
            _sse_clients.discard(q)


def set_face_state(state, tone="neutral", intensity=0.5, message="", **extra):
    """Fonction centrale : valide, met à jour l'état du visage et diffuse via SSE."""
    global _face_state
    cancel_pending = bool(extra.pop("_cancel_pending", True))
    if cancel_pending:
        _cancel_face_timer()

    valid = {"sleeping","waking","idle","listening","understanding",
             "thinking","speaking","acting","success","failed",
             "confused","concerned","serious","warning","apologetic"}
    state = str(state or "idle").strip().lower()
    if state not in valid:
        return False
    tone = str(tone or "neutral").strip().lower()[:40]
    try:
        intensity = max(0.0, min(1.0, float(intensity)))
    except Exception:
        intensity = 0.5
    message = str(message or "")[:180]

    payload = {
        "state": state,
        "tone": tone,
        "intensity": round(intensity, 3),
        "message": message,
        "timestamp": int(time.time()),
    }
    payload.update(_sanitize_extra(extra))
    _face_state = payload
    _sse_broadcast(payload)

    # Maintenir le hook HA synchronisé (lazy — set_face_state est défini ici)
    try:
        import ha_whitelist_control as _hac
        if getattr(_hac, "_face_hook", None) is None:
            _hac._face_hook = set_face_state
    except Exception:
        pass
    return dict(_face_state)


def schedule_face_state(delay_seconds, state, tone="neutral", intensity=0.5, message="", **extra):
    """Programme un état futur sans bloquer la requête HTTP courante."""
    global _pending_face_timer
    try:
        delay_seconds = max(0.0, float(delay_seconds))
    except Exception:
        delay_seconds = 0.0

    def _fire():
        set_face_state(state, tone=tone, intensity=intensity, message=message, _cancel_pending=False, **extra)

    with _pending_face_lock:
        if _pending_face_timer:
            try:
                _pending_face_timer.cancel()
            except Exception:
                pass
        _pending_face_timer = threading.Timer(delay_seconds, _fire)
        _pending_face_timer.daemon = True
        _pending_face_timer.start()

# ─── Mode classification ───────────────────────────────────────────────────
ASSISTANT_STARTS = (
    "pourquoi","comment","qu'est","qu est","explique","explique-moi","raconte",
    "raconte-moi","aide","aide-moi","donne-moi","donnes-moi","peux-tu","peux tu",
    "est-ce","est ce","resume","resumes","resumé","organise","idée","idee",
    "conseil","dis-moi","dis moi","c'est quoi","qu'est-ce","kesako","blague",
    "différence","difference","parle","parle-moi","décris","decris","donne",
    "what","why","how","tell me",
)

def classify_mode(text):
    t = text.strip().lower()
    if "?" in text:
        return "assistant"
    for kw in ASSISTANT_STARTS:
        if t.startswith(kw):
            return "assistant"
    if any(w in t for w in ("blague","explique","raconte","résume","resume",
                             "organise","conseil","différence","difference","qu'est-ce")):
        return "assistant"
    return "command"

def resolve_mode(mode, text):
    if mode == "command":   return "command",   True,  False
    if mode == "assistant": return "assistant",  False, True
    r = classify_mode(text)
    return ("assistant", False, True) if r == "assistant" else ("command", True, False)

# ─── Transcript cleaning ───────────────────────────────────────────────────
_OFF_PATS = [
    (re.compile(r"^et\s+t['\u2019]?en\s+", re.I), "\u00e9teins "),
    (re.compile(r"^et\s+teint?\s+",         re.I), "\u00e9teins "),
    (re.compile(r"^\u00e9tain\s+",           re.I), "\u00e9teins "),
    (re.compile(r"^\u00e9teint\s+",          re.I), "\u00e9teins "),
]
_SALON_RE = re.compile(r"\bselon\b", re.I)

def clean_transcript(r):
    if not r: return ""
    t = re.sub(r"\[\d{2}:\d{2}:\d{2}[.,]\d{3}\s*-->\s*\d{2}:\d{2}:\d{2}[.,]\d{3}\]", "", r)
    t = re.sub(r"\[BLANK_AUDIO\]", "", t, flags=re.I)
    t = re.sub(r"\[INAUDIBLE\]",   "", t, flags=re.I)
    t = re.sub(r"\[[A-Z_\s]{2,20}\]", "", t)
    lines = [l.strip() for l in t.splitlines()
             if l.strip() and not l.strip().startswith(
                 ("whisper_", "main:", "system_info:", "read_audio_data:"))]
    return re.sub(r"\s+", " ", " ".join(lines)).strip()

def postprocess(text):
    if not text: return text
    r = text
    for pat, rep in _OFF_PATS:
        r = pat.sub(rep, r)
    if _SALON_RE.search(r):
        if any(w in r.lower() for w in ("allume", "\u00e9teins", "eteins", "lumi\u00e8re", "lumiere", "mets")):
            r = _SALON_RE.sub("salon", r)
    return r

# ─── Butler CLI ────────────────────────────────────────────────────────────
# Compatibilité avec les tests et anciens noms internes
def postprocess_transcript(text):
    return postprocess(text)

def classify_request_mode(text):
    return classify_mode(text)

def run_butler(text, no_llm=True, chat=False, preferences=None):
    args = ["python3", BUTLER_CLI, "--yes-test", "--once", text]
    if no_llm: args.append("--no-llm-fallback")
    elif chat:  args.append("--chat-mode")
    env = os.environ.copy()
    if isinstance(preferences, dict):
        butler = preferences.get("butler") or {}
        if butler.get("name"):
            env["BUTLER_NAME"] = str(butler.get("name"))[:40]
        if butler.get("address_mode"):
            env["BUTLER_ADDRESS_MODE"] = str(butler.get("address_mode"))[:40]
    t0 = time.monotonic()
    try:
        res = subprocess.run(args, capture_output=True, text=True, timeout=120, env=env)
        return round(time.monotonic() - t0, 4), res.stdout.strip() or res.stderr.strip()
    except subprocess.TimeoutExpired:
        return round(time.monotonic() - t0, 4), "[timeout]"
    except Exception as e:
        return round(time.monotonic() - t0, 4), f"[erreur: {e}]"

# ─── TTS + amplitude envelope ────────────────────────────────────────────────
def compute_tts_envelope(wav_path, chunk_ms=60):
    """Lit un fichier WAV et retourne une enveloppe RMS normalisée (liste 0..1).
    Utilisée par le frontend pour animer la bouche en suivant l'amplitude réelle.
    """
    try:
        with wave.open(wav_path, 'rb') as w:
            sr, nch, sw = w.getframerate(), w.getnchannels(), w.getsampwidth()
            chunk_frames = max(1, int(sr * chunk_ms / 1000))
            envelope = []
            while True:
                raw = w.readframes(chunk_frames)
                if not raw: break
                if sw == 2:
                    samples = array.array('h', raw)
                elif sw == 1:
                    samples = array.array('b', raw)
                else:
                    break
                if nch > 1:
                    samples = samples[::nch]
                if not samples: continue
                rms = math.sqrt(sum(s * s for s in samples) / len(samples))
                envelope.append(round(min(rms / 32768.0, 1.0), 3))
        # Normalise au pic
        peak = max(envelope) if envelope else 1.0
        if peak > 0:
            envelope = [round(v / peak, 3) for v in envelope]
        return envelope
    except Exception:
        return []

def run_tts(text, preferences=None):
    sid = uuid.uuid4().hex[:12]
    out = os.path.join(TTS_TMP, f"tts_{sid}.wav")
    os.makedirs(TTS_TMP, exist_ok=True)
    try:
        butler_prefs = ((preferences or {}).get("butler") or {}) if isinstance(preferences, dict) else {}
        voice_id = butler_prefs.get("voice")
        preset = next((v for v in VOICE_PRESETS if v["id"] == voice_id), VOICE_PRESETS[0])
        engine = butler_prefs.get("voice_engine") or preset.get("engine", "auto")
        voice = butler_prefs.get("voice_language") or preset.get("voice", "fr")
        espeak_voice = butler_prefs.get("espeak_voice") or preset.get("espeak_voice", "fr-fr")
        speed = int(butler_prefs.get("voice_speed") or preset.get("speed", 145))
        pitch = int(butler_prefs.get("voice_pitch") or preset.get("pitch", 50))
        amplitude = int(butler_prefs.get("voice_amplitude") or preset.get("amplitude", 120))
        args = ["python3", BUTLER_TTS, "--text", text, "--out", out,
                "--engine", engine, "--voice", voice,
                "--espeak-voice", espeak_voice,
                "--speed", str(max(80, min(260, speed))),
                "--pitch", str(max(0, min(99, pitch))),
                "--amplitude", str(max(20, min(200, amplitude)))]
        res = subprocess.run(args,
                             capture_output=True, text=True, timeout=30)
        if res.returncode == 0:
            d = json.loads(res.stdout.strip())
            if d.get("ok") and os.path.isfile(out):
                d["audio_url"] = f"/audio/tts/{os.path.basename(out)}"
                d["envelope"] = compute_tts_envelope(out)
                d["envelopeStepMs"] = 60
                d["chunk_ms"] = 60
                try:
                    with wave.open(out, "rb") as _w:
                        d["durationMs"] = int((_w.getnframes() / float(_w.getframerate())) * 1000)
                except Exception:
                    d["durationMs"] = max(600, len(d.get("envelope", [])) * 60)
                return d
        return {"ok": False, "error": res.stderr[:200]}
    except Exception as e:
        return {"ok": False, "error": str(e)}

# ─── History ───────────────────────────────────────────────────────────────
def log_history(entry):
    os.makedirs(os.path.dirname(HISTORY_FILE), exist_ok=True)
    safe = {k: v for k, v in entry.items() if k not in ("token", "secret", "password", "env")}
    log_history_db(safe)
    try:
        with open(HISTORY_FILE, "a") as f:
            f.write(json.dumps(safe, ensure_ascii=False) + "\n")
    except Exception:
        pass

def read_history(limit=20):
    try:
        with open(HISTORY_FILE) as f:
            lines = f.readlines()
        entries = []
        for line in reversed(lines[-limit * 2:]):
            line = line.strip()
            if not line: continue
            try: entries.append(json.loads(line))
            except Exception: pass
            if len(entries) >= limit: break
        return entries
    except Exception:
        return []

# ─── Status ────────────────────────────────────────────────────────────────
def get_status():
    st = {
        "ok": True,
        "server":         {"bind": HOST, "port": PORT},
        "home_assistant": {"configured": False, "reachable": False},
        "ollama":         {"reachable": False, "models": []},
        "whisper":        {"tiny": os.path.isfile(WHISPER_TINY), "base": os.path.isfile(WHISPER_BASE), "cli": os.path.isfile(WHISPER_CLI)},
        "tts":            {"available": False, "engine": None},
        "system":         {"temperature": None, "ram": None, "disk": None},
    }
    ha_exists = os.path.isfile(HA_ENV_PATH)
    st["home_assistant"]["configured"] = ha_exists
    if ha_exists:
        try:
            import urllib.request
            env = {}
            with open(HA_ENV_PATH) as f:
                for line in f:
                    line = line.strip()
                    if "=" in line and not line.startswith("#"):
                        k, v = line.split("=", 1); env[k.strip()] = v.strip()
            token = env.get("HA_TOKEN", "")
            ha_url = env.get("HA_URL", "http://localhost:8123")
            if token and token != "PASTE_LONG_LIVED_ACCESS_TOKEN_HERE":
                req = urllib.request.Request(f"{ha_url}/api/", headers={"Authorization": f"Bearer {token}"})
                with urllib.request.urlopen(req, timeout=3) as resp:
                    st["home_assistant"]["reachable"] = resp.status == 200
        except Exception:
            pass
    try:
        import urllib.request
        with urllib.request.urlopen("http://localhost:11434/api/tags", timeout=3) as resp:
            d = json.load(resp)
            st["ollama"]["reachable"] = True
            st["ollama"]["models"] = [m["name"] for m in d.get("models", [])]
    except Exception:
        pass
    try:
        r = subprocess.run(["espeak-ng", "--version"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0: st["tts"] = {"available": True, "engine": "espeak-ng"}
    except Exception:
        pass
    try:
        r = subprocess.run(["vcgencmd", "measure_temp"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0: st["system"]["temperature"] = r.stdout.strip()
    except Exception:
        pass
    try:
        r = subprocess.run(["free", "-h"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            parts = r.stdout.splitlines()[1].split()
            st["system"]["ram"] = f"{parts[2]} / {parts[1]}" if len(parts) > 1 else ""
    except Exception:
        pass
    try:
        r = subprocess.run(["df", "-h", "/mnt/downloads"], capture_output=True, text=True, timeout=3)
        if r.returncode == 0:
            parts = r.stdout.splitlines()[1].split()
            st["system"]["disk"] = f"{parts[2]} used, {parts[3]} free" if len(parts) > 3 else ""
    except Exception:
        pass
    return st


def _read_json_file(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _ha_admin_summary():
    wl = _read_json_file("/home/arnold/assistant/config/home_assistant_whitelist.json", {}) or {}
    entities = wl.get("entities", {}) if isinstance(wl, dict) else {}
    sensors = wl.get("sensors", {}) if isinstance(wl, dict) else {}
    last = _read_json_file(HA_LAST_CALL_FILE, None)
    return {
        "entities": sorted(entities.keys()),
        "sensors": sorted(sensors.keys()),
        "last_call": last,
    }


def get_admin_info():
    status = get_status()
    service = {"name": "butler-web.service", "active": None, "enabled": None}
    for key, cmd in (("active", ["systemctl", "is-active", "butler-web.service"]),
                     ("enabled", ["systemctl", "is-enabled", "butler-web.service"])):
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
            service[key] = r.stdout.strip() or r.stderr.strip() or str(r.returncode)
        except Exception as exc:
            service[key] = f"non disponible: {exc}"
    users = admin_list_users()
    routines = list_routines()
    integrations = list_integrations(include_secrets=False)
    return {
        "ok": True,
        "butler": dict(_face_state),
        "platform": {
            "users_total": len(users),
            "users_pending": len([u for u in users if u.get("status") == "pending"]),
            "devices_total": len(list_devices()),
            "routines_total": len(routines),
            "routines_enabled": len([r for r in routines if r.get("enabled")]),
            "integrations_total": len(integrations),
            "database": DB_PATH,
        },
        "sse": {"clients": len(_sse_clients), "stream": "/api/face/stream"},
        "voice": {
            "sample_rate": VOICE_SAMPLE_RATE,
            "start_threshold": VOICE_START_THRESHOLD,
            "stop_threshold": VOICE_STOP_THRESHOLD,
            "start_frames": VOICE_START_FRAMES,
            "silence_timeout_ms": VOICE_SILENCE_TIMEOUT_MS,
            "max_record_seconds": VOICE_MAX_RECORD_SECONDS,
            "min_record_seconds": VOICE_MIN_RECORD_SECONDS,
            "pre_roll_ms": VOICE_PRE_ROLL_MS,
            "tts": status.get("tts", {}),
            "tts_config": load_tts_config(),
            "whisper": status.get("whisper", {}),
        },
        "home_assistant": {
            "configured": status.get("home_assistant", {}).get("configured"),
            "reachable": status.get("home_assistant", {}).get("reachable"),
            **_ha_admin_summary(),
        },
        "service": {
            **service,
            "bind": HOST,
            "port": PORT,
            "uptime_seconds": round(time.time() - _face_started, 1),
            "lan_notice": "interface exposée sur le réseau local uniquement",
        },
    }

# ─── HTTP Handler ──────────────────────────────────────────────────────────
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        sys.stderr.write(f"[butler_web] {self.address_string()} {fmt % args}\n")

    def _json(self, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self, max_bytes=1_000_000):
        length = int(self.headers.get("Content-Length", 0))
        if length < 0 or length > max_bytes:
            raise ValueError("payload trop grand")
        if not length:
            return {}
        raw = self.rfile.read(length).decode("utf-8")
        return json.loads(raw) if raw.strip() else {}

    def _query(self):
        qs = self.path.split("?", 1)[1] if "?" in self.path else ""
        return {k: v[-1] if v else "" for k, v in urllib.parse.parse_qs(qs).items()}

    def _current_user(self):
        user, token = get_session_user(self.headers)
        return user, token

    def _require_user(self):
        user, _token = self._current_user()
        if not user:
            self._json(401, {"ok": False, "error": "login required"})
            return None
        return user

    def _set_session_cookie(self, token, expires):
        exp = datetime.datetime.fromtimestamp(expires, datetime.timezone.utc)
        cookie = (
            f"{SESSION_COOKIE}={token}; Path=/; HttpOnly; SameSite=Lax; "
            f"Expires={exp.strftime('%a, %d %b %Y %H:%M:%S GMT')}"
        )
        return cookie

    def _clear_session_cookie(self):
        return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"

    def _is_admin_path(self, path):
        return path in ("/admin", "/admin/") or path.startswith("/api/admin")

    def _authorized_admin(self):
        header = self.headers.get("Authorization", "")
        if not header.startswith("Basic "):
            return False
        try:
            raw = base64.b64decode(header[6:].strip()).decode("utf-8")
        except Exception:
            return False
        username, sep, password = raw.partition(":")
        if not sep:
            return False
        return (
            hmac.compare_digest(username, ADMIN_USERNAME)
            and hmac.compare_digest(password, ADMIN_PASSWORD)
        )

    def _require_admin_auth(self):
        body = b"Authentication required"
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="Butler backend", charset="UTF-8"')
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = self.path.split("?")[0]
        qs   = self.path.split("?", 1)[1] if "?" in self.path else ""

        if self._is_admin_path(path) and not self._authorized_admin():
            self._require_admin_auth()
            return

        if path == "/api/platform/library":
            self._json(200, {"ok": True, **platform_library()})
            return

        if path == "/api/auth/me":
            user, _token = self._current_user()
            self._json(200, {
                "ok": True,
                "user": user,
                "preferences": get_preferences(user["id"] if user else None),
                "library": platform_library(),
            })
            return

        if path == "/api/me/preferences":
            user = self._require_user()
            if not user:
                return
            self._json(200, {"ok": True, "preferences": get_preferences(user["id"])})
            return

        if path == "/api/me/history":
            user = self._require_user()
            if not user:
                return
            params = self._query()
            limit = min(int(params.get("limit", "50")), 200)
            entries = read_history_db(limit, user_id=user["id"])
            self._json(200, {"ok": True, "count": len(entries), "entries": entries})
            return

        if path == "/api/me/devices":
            self._json(200, {"ok": True, "devices": list_devices()})
            return

        if path == "/api/me/services":
            user = self._require_user()
            if not user:
                return
            services = [
                {
                    "id": item.get("id"),
                    "kind": item.get("kind"),
                    "name": item.get("name"),
                    "enabled": bool(item.get("enabled")),
                    "configured": bool(item.get("base_url") or item.get("kind") in ("home_assistant", "media_player", "apple_music")),
                }
                for item in list_integrations(include_secrets=False)
            ]
            self._json(200, {
                "ok": True,
                "home_assistant": get_status().get("home_assistant", {}),
                "services": services,
            })
            return

        # SSE — push d'état visage en temps réel
        if path in ("/api/face/stream", "/ws/face"):
            self._sse_face()
            return

        # Assets locaux de la page de lab visage
        if path in ("/vendor/gsap.min.js", "/vendor/MorphSVGPlugin.min.js"):
            vendor_file = os.path.join(_DIR, path.lstrip("/"))
            try:
                with open(vendor_file, "rb") as f:
                    body = f.read()
            except FileNotFoundError:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/javascript; charset=utf-8")
            self.send_header("Cache-Control", "public, max-age=3600")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # Page annexe de propositions visage
        if path in ("/face-lab", "/face-lab/", "/face-examples", "/face-examples/"):
            try:
                body = open(os.path.join(_DIR, "butler_face_lab.html"), encoding="utf-8").read().encode("utf-8")
            except FileNotFoundError:
                body = b"<h1>butler_face_lab.html not found</h1>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # Page admin
        if path in ("/admin", "/admin/"):
            try:
                body = open(os.path.join(_DIR, "butler_admin.html"), encoding="utf-8").read().encode("utf-8")
            except FileNotFoundError:
                body = b"<h1>butler_admin.html not found</h1>"
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        # Config voix (lecture)
        if path == "/api/voice/config":
            self._json(200, {
                "VOICE_SAMPLE_RATE":        VOICE_SAMPLE_RATE,
                "VOICE_START_THRESHOLD":    VOICE_START_THRESHOLD,
                "VOICE_STOP_THRESHOLD":     VOICE_STOP_THRESHOLD,
                "VOICE_START_FRAMES":       VOICE_START_FRAMES,
                "VOICE_SILENCE_TIMEOUT_MS": VOICE_SILENCE_TIMEOUT_MS,
                "VOICE_MAX_RECORD_SECONDS": VOICE_MAX_RECORD_SECONDS,
                "VOICE_MIN_RECORD_SECONDS": VOICE_MIN_RECORD_SECONDS,
                "VOICE_PRE_ROLL_MS":        VOICE_PRE_ROLL_MS,
            })
            return

        if path == "/api/admin/info":
            self._json(200, get_admin_info())
            return

        if path == "/api/admin/users":
            self._json(200, {"ok": True, "users": admin_list_users()})
            return

        if path == "/api/admin/devices":
            self._json(200, {"ok": True, "devices": list_devices()})
            return

        if path == "/api/admin/routines":
            self._json(200, {"ok": True, "routines": list_routines()})
            return

        if path == "/api/admin/integrations":
            self._json(200, {"ok": True, "integrations": list_integrations(include_secrets=False)})
            return

        if path == "/api/admin/tts/config":
            self._json(200, {"ok": True, "config": load_tts_config(), "voices": VOICE_PRESETS})
            return

        if path == "/face":
            try:
                body = open(FACE_HTML_PATH, encoding="utf-8").read().encode("utf-8")
            except Exception:
                body = FACE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/face/state":
            self._json(200, _face_state)
            return

        if path in ("/", "/index.html"):
            try:
                body = open(UI_HTML_PATH, encoding="utf-8").read().encode("utf-8")
            except Exception:
                body = PAGE_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if path.startswith("/audio/tts/"):
            self._serve_audio(path[len("/audio/tts/"):])
            return

        if path == "/api/status":
            self._json(200, get_status())
            return

        if path == "/api/history":
            params = self._query()
            limit = min(int(params.get("limit", "20")), 100)
            user, _token = self._current_user()
            if user:
                entries = read_history_db(limit, user_id=user["id"])
            else:
                entries = read_history(limit)
            self._json(200, {"ok": True, "count": len(entries), "entries": entries})
            return

        self.send_response(404); self.end_headers()

    def _serve_audio(self, filename):
        if ".." in filename or "/" in filename or "\\" in filename:
            self.send_response(400); self.end_headers(); return
        ext = os.path.splitext(filename)[1].lower()
        if ext not in (".wav", ".mp3"):
            self.send_response(400); self.end_headers(); return
        fpath = os.path.join(TTS_TMP, filename)
        if not os.path.isfile(fpath):
            self.send_response(404); self.end_headers(); return
        ctype = "audio/wav" if ext == ".wav" else "audio/mpeg"
        size  = os.path.getsize(fpath)
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        with open(fpath, "rb") as f:
            self.wfile.write(f.read())

    def do_POST(self):
        path = self.path.split("?")[0]
        if self._is_admin_path(path) and not self._authorized_admin():
            self._require_admin_auth()
        elif path == "/api/auth/register": self._auth_register()
        elif path == "/api/auth/login":    self._auth_login()
        elif path == "/api/auth/logout":   self._auth_logout()
        elif path == "/api/me/preferences": self._me_preferences_save()
        elif path == "/api/admin/users":   self._admin_users_update()
        elif path == "/api/admin/devices": self._admin_devices_update()
        elif path == "/api/admin/routines": self._admin_routines_update()
        elif path == "/api/admin/integrations": self._admin_integrations_update()
        elif path == "/api/admin/tts/config": self._admin_tts_save()
        elif path == "/api/voice/test": self._voice_test()
        elif path.startswith("/api/services/"): self._service_action(path)
        elif self.path.startswith("/api/face"):  self._face_update()
        elif self.path.startswith("/api/chat"):   self._chat()
        elif self.path.startswith("/api/voice"):  self._voice()
        else: self._json(404, {"error": "not found"})

    def _auth_register(self):
        try:
            data = self._read_json_body()
            ok, message = create_user(data.get("username"), data.get("password"), data.get("display_name", ""))
            self._json(200 if ok else 400, {"ok": ok, "message": message, "pending": ok})
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})

    def _auth_login(self):
        try:
            data = self._read_json_body()
            user, error = authenticate_user(data.get("username"), data.get("password"))
            if not user:
                self._json(401, {"ok": False, "error": error})
                return
            token, expires = create_session(user["id"])
            self._json(200, {
                "ok": True,
                "user": user,
                "preferences": get_preferences(user["id"]),
                "library": platform_library(),
            }, headers={"Set-Cookie": self._set_session_cookie(token, expires)})
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})

    def _auth_logout(self):
        _user, token = self._current_user()
        delete_session(token)
        self._json(200, {"ok": True}, headers={"Set-Cookie": self._clear_session_cookie()})

    def _me_preferences_save(self):
        user = self._require_user()
        if not user:
            return
        try:
            data = self._read_json_body()
            prefs = save_preferences(user["id"], data.get("preferences", data))
            self._json(200, {"ok": True, "preferences": prefs})
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})

    def _admin_users_update(self):
        try:
            data = self._read_json_body()
            action = data.get("action")
            if action in ("approve", "reject", "pending"):
                status = "approved" if action == "approve" else ("rejected" if action == "reject" else "pending")
                admin_set_user_status(data.get("id"), status)
            else:
                raise ValueError("action admin user inconnue")
            self._json(200, {"ok": True, "users": admin_list_users()})
        except Exception as e:
            self._json(400, {"ok": False, "error": str(e)})

    def _admin_devices_update(self):
        try:
            data = self._read_json_body()
            if data.get("action") == "delete":
                delete_device(data.get("id"))
            else:
                save_device(data)
            self._json(200, {"ok": True, "devices": list_devices()})
        except Exception as e:
            self._json(400, {"ok": False, "error": str(e)})

    def _admin_routines_update(self):
        try:
            data = self._read_json_body()
            action = data.get("action")
            if action == "delete":
                delete_routine(data.get("id"))
                out = None
            elif action == "run":
                _s, out = run_butler(str(data.get("command") or ""), no_llm=True, chat=False)
            else:
                save_routine(data)
                out = None
            self._json(200, {"ok": True, "output": out, "routines": list_routines()})
        except Exception as e:
            self._json(400, {"ok": False, "error": str(e)})

    def _admin_integrations_update(self):
        try:
            data = self._read_json_body()
            if data.get("action") == "delete":
                delete_integration(data.get("id"))
                result = None
            elif data.get("action") == "test":
                result = test_integration(str(data.get("kind") or ""), data)
            else:
                save_integration(data)
                result = None
            self._json(200, {"ok": True, "result": result, "integrations": list_integrations(include_secrets=False)})
        except Exception as e:
            self._json(400, {"ok": False, "error": str(e)})

    def _admin_tts_save(self):
        try:
            data = self._read_json_body()
            self._json(200, {"ok": True, "config": save_tts_config(data)})
        except Exception as e:
            self._json(400, {"ok": False, "error": str(e)})

    def _voice_test(self):
        try:
            user, _token = self._current_user()
            prefs = get_preferences(user["id"] if user else None)
            data = self._read_json_body()
            if isinstance(data.get("preferences"), dict):
                prefs = _deep_merge(prefs, data["preferences"])
            elif isinstance(data.get("butler"), dict):
                prefs = _deep_merge(prefs, {"butler": data["butler"]})
            text = str(data.get("text") or "Bonsoir, je suis pret. Systeme local en ligne.").strip()[:220]
            set_face_state("speaking", tone="helpful", message="Test voix", voiceLevel=0.3)
            result = run_tts(text, preferences=prefs)
            if not result.get("ok"):
                set_face_state("apologetic", message="Synthese vocale indisponible")
                self._json(500, {"ok": False, **result})
                return
            duration_ms = int(result.get("durationMs") or max(600, len(result.get("envelope", [])) * int(result.get("envelopeStepMs", 60))))
            set_face_state("speaking", tone="helpful", message=text[:80],
                           envelope=result.get("envelope", []),
                           envelopeStepMs=result.get("envelopeStepMs", 60),
                           voiceLevel=0.6,
                           audioUrl=result.get("audio_url"),
                           durationMs=duration_ms)
            schedule_face_state(duration_ms / 1000.0 + 0.25, "idle", tone="helpful")
            self._json(200, {"ok": True, **result})
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})

    def _service_action(self, path):
        user = self._require_user()
        if not user:
            return
        try:
            data = self._read_json_body()
            parts = path.strip("/").split("/")
            kind = parts[2] if len(parts) > 2 else ""
            action = parts[3] if len(parts) > 3 else ""
            if kind in ("radarr", "sonarr") and action == "lookup":
                result = arr_lookup(kind, data.get("term") or data.get("title") or "")
            elif kind in ("radarr", "sonarr") and action == "add":
                result = arr_add(kind, data.get("title") or data.get("term") or "")
            elif kind in ("media", "apple_music", "media_player") and action in ("play", "play_media"):
                result = play_media_on_speaker(data.get("text") or data.get("media") or data.get("title") or "", data.get("entity_id"))
            else:
                self._json(404, {"ok": False, "error": "service/action inconnus"})
                return
            self._json(200 if result.get("ok") else 400, result)
        except Exception as e:
            self._json(500, {"ok": False, "error": str(e)})

    def _face_update(self):
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}
            state = data.pop("state", _face_state.get("state", "idle"))
            tone = data.pop("tone", _face_state.get("tone", "neutral"))
            intensity = data.pop("intensity", _face_state.get("intensity", 0.5))
            message = data.pop("message", "")
            payload = set_face_state(state, tone=tone, intensity=intensity, message=message, **data)
            if not payload:
                self._json(400, {"error": f"Unknown state: {state}"})
                return
            self._json(200, {"ok": True, **payload})
        except Exception as e:
            self._json(500, {"error": str(e)})

    def _sse_face(self):
        """GET /api/face/stream — Server-Sent Events pour les états du visage."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        client_q = queue.Queue(maxsize=32)
        with _sse_lock:
            _sse_clients.add(client_q)
        try:
            init = json.dumps(dict(_face_state), ensure_ascii=False)
            self.wfile.write(("event: face\n" + "data: " + init + "\n\n").encode("utf-8"))
            self.wfile.flush()
            while True:
                try:
                    msg = client_q.get(timeout=25)
                    self.wfile.write(msg.encode("utf-8"))
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            with _sse_lock:
                _sse_clients.discard(client_q)

    def _chat(self):
        t0 = time.monotonic()
        try:
            user, _token = self._current_user()
            prefs = get_preferences(user["id"] if user else None)
            length = int(self.headers.get("Content-Length", 0))
            data   = json.loads(self.rfile.read(length).decode("utf-8"))
            text   = data.get("text", "").strip()
            mode   = data.get("mode", "auto")
            tts_on = bool(data.get("tts", prefs.get("butler", {}).get("tts_enabled", False)))
            if mode not in ("auto", "command", "assistant"): mode = "auto"
            if not text: self._json(400, {"error": "empty text"}); return

            resolved, no_llm, chat = resolve_mode(mode, text)
            face_tone = "neutral" if no_llm else "curious"
            set_face_state("thinking", tone=face_tone, message=text[:60])
            service_out = maybe_handle_service_intent(text)
            if service_out is not None:
                butler_s, out = 0.0, f"Butler [service]: {service_out}"
                no_llm, chat, resolved = True, False, "command"
            else:
                butler_s, out = run_butler(text, no_llm=no_llm, chat=chat, preferences=prefs)

            is_refusal = out.startswith("Butler [refusal]")
            is_error   = "[erreur" in out or "[timeout" in out
            if is_refusal:
                if "Alias Home Assistant" in out or "non whitelist" in out:
                    set_face_state("confused", tone="concerned", message="Je n’ai pas trouvé cette lumière")
                else:
                    set_face_state("serious")
            elif is_error:   set_face_state("apologetic")
            elif not no_llm: set_face_state("idle", tone="helpful")
            else:            set_face_state("acting")

            tts_result, tts_s = None, 0.0
            if tts_on:
                t1 = time.monotonic()
                clean_out = out.split("]:")[-1].strip()[:80] if "]:" in out else out[:80]
                set_face_state("speaking", tone="helpful", message=clean_out, voiceLevel=0.2)
                tts_result = run_tts(out, preferences=prefs)
                tts_s = round(time.monotonic() - t1, 4)
                if tts_result and tts_result.get("ok"):
                    duration_ms = int(tts_result.get("durationMs") or max(600, len(tts_result.get("envelope", [])) * int(tts_result.get("envelopeStepMs", 60))))
                    set_face_state("speaking", tone="helpful", message=clean_out,
                                   envelope=tts_result.get("envelope", []),
                                   envelopeStepMs=tts_result.get("envelopeStepMs", 60),
                                   voiceLevel=0.6,
                                   audioUrl=tts_result.get("audio_url"),
                                   durationMs=duration_ms)
                    schedule_face_state(duration_ms / 1000.0 + 0.25,
                                        "success" if no_llm else "idle",
                                        tone="helpful",
                                        message="Action terminée" if no_llm else "")
                else:
                    set_face_state("idle")

            total_s = round(time.monotonic() - t0, 4)
            log_history({
                "user_id": user["id"] if user else None,
                "timestamp": datetime.datetime.now().isoformat(),
                "source": "web_text", "mode": mode,
                "input_text": text, "resolved_mode": resolved,
                "butler_output": out, "tts_enabled": tts_on,
                "tts_file": tts_result.get("output_file") if tts_result and tts_result.get("ok") else None,
                "elapsed_seconds": total_s,
            })
            resp = {
                "ok": True, "mode": mode, "resolved_mode": resolved,
                "butler_input": text, "butler_output": out,
                "butler": {"ok": True, "stdout": out},
                "timings": {"butler_seconds": butler_s, "tts_seconds": tts_s, "total_seconds": total_s},
            }
            if tts_result: resp["tts"] = {"enabled": True, **tts_result}
            self._json(200, resp)
        except Exception as e:
            self._json(500, {"error": str(e)})

    def _voice(self):
        t0 = time.monotonic()
        try:
            user, _token = self._current_user()
            prefs = get_preferences(user["id"] if user else None)
            qs = self.path.split("?", 1)[1] if "?" in self.path else ""
            params = {}
            for p in qs.split("&"):
                if "=" in p:
                    k, v = p.split("=", 1); params[k] = v
            mode   = params.get("mode", "auto")
            model  = params.get("model", "tiny")
            tts_default = "true" if prefs.get("butler", {}).get("tts_enabled", False) else "false"
            tts_on = params.get("tts", tts_default).lower() in ("true", "1", "yes")
            if mode not in ("auto", "command", "assistant"): mode = "auto"
            if model not in ("tiny", "base"): model = "tiny"

            wm = WHISPER_TINY if model == "tiny" else WHISPER_BASE
            if not os.path.exists(wm):
                self._json(400, {"error": f"Whisper model '{model}' not found"}); return

            length = int(self.headers.get("Content-Length", 0))
            if length <= 0 or length > 25_000_000:
                self._json(400, {"error": "invalid audio size"}); return
            raw_audio = self.rfile.read(length)

            os.makedirs(VOICE_TMP, exist_ok=True)
            sid      = uuid.uuid4().hex[:12]
            webm_p   = os.path.join(VOICE_TMP, f"{sid}.webm")
            wav_p    = os.path.join(VOICE_TMP, f"{sid}.wav")
            with open(webm_p, "wb") as f: f.write(raw_audio)

            t1 = time.monotonic()
            ff = subprocess.run(
                ["ffmpeg", "-y", "-i", webm_p, "-ar", "16000", "-ac", "1", wav_p],
                capture_output=True, text=True, timeout=30)
            ffmpeg_s = round(time.monotonic() - t1, 4)
            if ff.returncode != 0 or not os.path.isfile(wav_p):
                self._json(500, {"error": "ffmpeg failed", "details": ff.stderr[-400:]}); return

            t2 = time.monotonic()
            wh = subprocess.run(
                [WHISPER_CLI, "-m", wm, "-f", wav_p, "-l", "fr", "-nt"],
                capture_output=True, text=True, timeout=90)
            whisper_s = round(time.monotonic() - t2, 4)

            try: os.remove(webm_p); os.remove(wav_p)
            except OSError: pass

            raw_t  = wh.stdout.strip() if wh.returncode == 0 else ""
            clean  = clean_transcript(raw_t)
            post   = postprocess(clean)
            bi     = post or clean or raw_t

            if not bi.strip():
                set_face_state("confused", message="Transcription vide")
                self._json(200, {
                    "ok": True, "mode": mode, "resolved_mode": "command",
                    "raw_transcript": raw_t, "clean_transcript": clean,
                    "postprocessed_transcript": post, "butler_input": "",
                    "butler_output": "[transcription vide]",
                    "butler": {"ok": False, "stdout": ""},
                    "timings": {"ffmpeg_seconds": ffmpeg_s, "whisper_seconds": whisper_s,
                                "butler_seconds": 0, "tts_seconds": 0,
                                "total_seconds": round(time.monotonic() - t0, 4)},
                })
                return

            # Face: understanding (transcription ok), puis thinking pendant LLM
            set_face_state("understanding", message=bi[:60])
            resolved, no_llm, chat = resolve_mode(mode, bi)
            voice_tone = "neutral" if no_llm else "curious"
            set_face_state("thinking", tone=voice_tone, message=bi[:60])
            service_out = maybe_handle_service_intent(bi)
            if service_out is not None:
                butler_s, butler_out = 0.0, f"Butler [service]: {service_out}"
                no_llm, chat, resolved = True, False, "command"
            else:
                butler_s, butler_out = run_butler(bi, no_llm=no_llm, chat=chat, preferences=prefs)

            is_refusal = butler_out.startswith("Butler [refusal]")
            is_error   = "[erreur" in butler_out or "[timeout" in butler_out
            if is_refusal:
                if "Alias Home Assistant" in butler_out or "non whitelist" in butler_out:
                    set_face_state("confused", tone="concerned", message="Je n’ai pas trouvé cette lumière")
                else:
                    set_face_state("serious")
            elif is_error:    set_face_state("apologetic")
            elif no_llm:      set_face_state("acting")
            else:             set_face_state("idle", tone="helpful")

            tts_result, tts_s = None, 0.0
            if tts_on:
                t3 = time.monotonic()
                clean_out = butler_out.split("]:")[-1].strip()[:80] if "]:" in butler_out else butler_out[:80]
                set_face_state("speaking", tone="helpful", message=clean_out, voiceLevel=0.2)
                tts_result = run_tts(butler_out, preferences=prefs)
                tts_s = round(time.monotonic() - t3, 4)
                if tts_result and tts_result.get("ok"):
                    duration_ms = int(tts_result.get("durationMs") or max(600, len(tts_result.get("envelope", [])) * int(tts_result.get("envelopeStepMs", 60))))
                    set_face_state("speaking", tone="helpful", message=clean_out,
                                   envelope=tts_result.get("envelope", []),
                                   envelopeStepMs=tts_result.get("envelopeStepMs", 60),
                                   voiceLevel=0.6,
                                   audioUrl=tts_result.get("audio_url"),
                                   durationMs=duration_ms)
                    schedule_face_state(duration_ms / 1000.0 + 0.25,
                                        "success" if no_llm else "idle",
                                        tone="helpful",
                                        message="Action terminée" if no_llm else "")
                else:
                    set_face_state("idle")

            total_s = round(time.monotonic() - t0, 4)
            log_history({
                "user_id": user["id"] if user else None,
                "timestamp": datetime.datetime.now().isoformat(),
                "source": "web_voice", "mode": mode,
                "transcript": bi, "input_text": bi, "resolved_mode": resolved,
                "butler_output": butler_out, "tts_enabled": tts_on,
                "tts_file": tts_result.get("output_file") if tts_result and tts_result.get("ok") else None,
                "elapsed_seconds": total_s,
            })
            resp = {
                "ok": True, "mode": mode, "resolved_mode": resolved,
                "raw_transcript": raw_t, "clean_transcript": clean,
                "postprocessed_transcript": post, "butler_input": bi,
                "butler_output": butler_out,
                "butler": {"ok": True, "stdout": butler_out},
                "timings": {"ffmpeg_seconds": ffmpeg_s, "whisper_seconds": whisper_s,
                            "butler_seconds": butler_s, "tts_seconds": tts_s,
                            "total_seconds": total_s},
            }
            if tts_result: resp["tts"] = {"enabled": True, **tts_result}
            self._json(200, resp)
        except Exception as e:
            self._json(500, {"error": str(e)})


def main():
    os.makedirs(VOICE_TMP, exist_ok=True)
    os.makedirs(TTS_TMP,   exist_ok=True)
    ensure_db()
    start_routine_scheduler()
    server = http.server.ThreadingHTTPServer((HOST, PORT), Handler)
    print(f"Butler web  http://{HOST}:{PORT}")
    print("Tunnel:     ssh -L 8765:127.0.0.1:8765 arnold@192.168.1.50")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDone."); server.shutdown()

if __name__ == "__main__":
    main()
