#!/usr/bin/env python3
"""
butler_tools.py - Safe, sandboxed tool functions for the local butler agent.

These functions are the ONLY way the agent is allowed to touch the filesystem
or call Home Assistant. No raw shell access is exposed.
"""
import os
import json
import fnmatch
import shutil
import subprocess
import urllib.request
import urllib.error

CONFIG_PATH = "/home/arnold/assistant/config/safe_paths.json"
ALLOWED_SCRIPTS_PATH = "/home/arnold/assistant/config/allowed_scripts.json"
HA_ENV_PATH = "/home/arnold/assistant/config/home_assistant.env"  # not .example - real file, user must create

MAX_FILE_BYTES = 2_000_000  # refuse to read files bigger than ~2MB as "text"
BINARY_SNIFF_BYTES = 1024


def _load_safe_paths():
    with open(CONFIG_PATH) as f:
        return json.load(f)


def _is_blocked_glob(path, blocked_globs):
    basename = os.path.basename(path)
    for pattern in blocked_globs:
        if fnmatch.fnmatch(basename.lower(), pattern.lower()):
            return True
    return False


def is_path_allowed(path, mode="read"):
    """
    mode: 'read' or 'write'
    Returns (allowed: bool, reason: str)
    """
    cfg = _load_safe_paths()
    try:
        real = os.path.realpath(path)
    except Exception as e:
        return False, f"invalid path: {e}"

    if _is_blocked_glob(real, cfg.get("blocked_globs", [])):
        return False, "path matches a blocked glob (secret/key/token pattern)"

    for blocked in cfg.get("blocked_paths", []):
        blocked_real = os.path.realpath(os.path.expanduser(blocked))
        if real == blocked_real or real.startswith(blocked_real + os.sep):
            return False, f"path is under blocked path: {blocked}"

    if mode == "write":
        for allowed in cfg.get("safe_read_write", []):
            allowed_real = os.path.realpath(os.path.expanduser(allowed))
            if real == allowed_real or real.startswith(allowed_real + os.sep):
                return True, "ok"
        return False, "write not allowed outside safe_read_write paths"

    # read mode: allow both read-only and read-write trees
    all_read = cfg.get("safe_read_only", []) + cfg.get("safe_read_write", [])
    for allowed in all_read:
        allowed_real = os.path.realpath(os.path.expanduser(allowed))
        if real == allowed_real or real.startswith(allowed_real + os.sep):
            return True, "ok"

    return False, "path not in any allowed read tree"


def list_files(path):
    allowed, reason = is_path_allowed(path, mode="read")
    if not allowed:
        return {"error": f"access denied: {reason}"}
    try:
        entries = []
        for name in sorted(os.listdir(path)):
            full = os.path.join(path, name)
            try:
                stat = os.stat(full)
                entries.append({
                    "name": name,
                    "is_dir": os.path.isdir(full),
                    "size_bytes": stat.st_size,
                    "modified": stat.st_mtime,
                })
            except OSError:
                continue
        return {"path": path, "entries": entries}
    except Exception as e:
        return {"error": str(e)}


def read_text_file(path, max_chars=12000):
    allowed, reason = is_path_allowed(path, mode="read")
    if not allowed:
        return {"error": f"access denied: {reason}"}

    if not os.path.isfile(path):
        return {"error": "not a file or does not exist"}

    size = os.path.getsize(path)
    if size > MAX_FILE_BYTES:
        return {"error": f"file too large ({size} bytes), refusing to read as text"}

    try:
        with open(path, "rb") as f:
            head = f.read(BINARY_SNIFF_BYTES)
            if b"\x00" in head:
                return {"error": "file appears to be binary, refusing to read as text"}

        with open(path, "r", errors="replace") as f:
            content = f.read(max_chars + 1)
        truncated = len(content) > max_chars
        return {
            "path": path,
            "content": content[:max_chars],
            "truncated": truncated,
        }
    except Exception as e:
        return {"error": str(e)}


def search_files(root, query, max_results=50):
    allowed, reason = is_path_allowed(root, mode="read")
    if not allowed:
        return {"error": f"access denied: {reason}"}

    results = []
    query_lower = query.lower()
    try:
        for dirpath, dirnames, filenames in os.walk(root):
            for name in filenames:
                if query_lower in name.lower():
                    full = os.path.join(dirpath, name)
                    results.append(full)
                    if len(results) >= max_results:
                        return {"root": root, "query": query, "results": results}
        return {"root": root, "query": query, "results": results}
    except Exception as e:
        return {"error": str(e)}


def write_workspace_file(path, content):
    allowed, reason = is_path_allowed(path, mode="write")
    if not allowed:
        return {"error": f"access denied: {reason}"}

    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(content)
        return {"path": path, "bytes_written": len(content)}
    except Exception as e:
        return {"error": str(e)}


def move_within_workspace(src, dst):
    workspace_root = os.path.realpath("/mnt/downloads/assistant")
    src_real = os.path.realpath(src)
    dst_real = os.path.realpath(dst)

    if not (src_real.startswith(workspace_root + os.sep) or src_real == workspace_root):
        return {"error": "source not within /mnt/downloads/assistant"}
    if not (dst_real.startswith(workspace_root + os.sep) or dst_real == workspace_root):
        return {"error": "destination not within /mnt/downloads/assistant"}

    try:
        shutil.move(src, dst)
        return {"src": src, "dst": dst, "status": "moved"}
    except Exception as e:
        return {"error": str(e)}


def get_system_status():
    status = {}
    try:
        free_out = subprocess.run(["free", "-m"], capture_output=True, text=True, timeout=5).stdout
        status["memory_raw"] = free_out
    except Exception as e:
        status["memory_error"] = str(e)

    try:
        temp_out = subprocess.run(["vcgencmd", "measure_temp"], capture_output=True, text=True, timeout=5).stdout
        status["temperature"] = temp_out.strip()
    except Exception as e:
        status["temperature_error"] = str(e)

    try:
        uptime_out = subprocess.run(["uptime"], capture_output=True, text=True, timeout=5).stdout
        status["uptime"] = uptime_out.strip()
    except Exception as e:
        status["uptime_error"] = str(e)

    try:
        df_out = subprocess.run(["df", "-h", "/", "/mnt/downloads"], capture_output=True, text=True, timeout=5).stdout
        status["disk_raw"] = df_out
    except Exception as e:
        status["disk_error"] = str(e)

    return status


def run_named_script(script_name):
    """
    Only runs scripts explicitly listed in allowed_scripts.json.
    Each entry maps a public name to an absolute path.
    """
    if not os.path.isfile(ALLOWED_SCRIPTS_PATH):
        return {"error": "no allowed_scripts.json configured; no scripts are runnable"}

    with open(ALLOWED_SCRIPTS_PATH) as f:
        allowed = json.load(f)

    if script_name not in allowed:
        return {"error": f"script '{script_name}' is not in the safelist"}

    script_path = allowed[script_name]
    if not os.path.isfile(script_path):
        return {"error": f"safelisted script path does not exist: {script_path}"}

    try:
        result = subprocess.run(
            ["/bin/bash", script_path],
            capture_output=True, text=True, timeout=60
        )
        return {
            "script": script_name,
            "exit_code": result.returncode,
            "stdout": result.stdout[-4000:],
            "stderr": result.stderr[-2000:],
        }
    except Exception as e:
        return {"error": str(e)}


def _load_ha_env():
    if not os.path.isfile(HA_ENV_PATH):
        return None
    env = {}
    with open(HA_ENV_PATH) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            env[k.strip()] = v.strip()
    return env


def home_assistant_status():
    env = _load_ha_env()
    if not env or "HA_URL" not in env:
        return {"error": "Home Assistant not configured: create /home/arnold/assistant/config/home_assistant.env from the .example file"}

    ha_url = env["HA_URL"]
    ha_token = env.get("HA_TOKEN", "")
    if not ha_token or ha_token == "PASTE_LONG_LIVED_ACCESS_TOKEN_HERE":
        return {"error": "Home Assistant token missing or not set. Edit home_assistant.env with a real long-lived access token."}

    try:
        req = urllib.request.Request(
            f"{ha_url}/api/",
            headers={"Authorization": f"Bearer {ha_token}"}
        )
        with urllib.request.urlopen(req, timeout=5) as resp:
            return {"status": "reachable", "http_status": resp.status}
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP error {e.code}"}
    except Exception as e:
        return {"error": str(e)}


def home_assistant_call(domain, service, entity_id, data=None):
    env = _load_ha_env()
    if not env or "HA_URL" not in env:
        return {"error": "Home Assistant not configured: create home_assistant.env from the .example file. No action taken."}

    ha_url = env["HA_URL"]
    ha_token = env.get("HA_TOKEN", "")
    if not ha_token or ha_token == "PASTE_LONG_LIVED_ACCESS_TOKEN_HERE":
        return {"error": "Home Assistant token missing. No action taken."}

    payload = {"entity_id": entity_id}
    if data:
        payload.update(data)

    try:
        req = urllib.request.Request(
            f"{ha_url}/api/services/{domain}/{service}",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {ha_token}",
                "Content-Type": "application/json",
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return {"status": "called", "http_status": resp.status}
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP error {e.code}"}
    except Exception as e:
        return {"error": str(e)}


if __name__ == "__main__":
    # Minimal self-test
    print("is_path_allowed test:", is_path_allowed("/etc/passwd", "read"))
    print("is_path_allowed test:", is_path_allowed("/mnt/downloads/assistant/documents", "read"))
    print("get_system_status test:", get_system_status())
    print("home_assistant_status test:", home_assistant_status())
