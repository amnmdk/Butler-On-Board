#!/usr/bin/env python3
import json
import os
import sys
import time
import urllib.request
import urllib.error


HA_ENV_PATH = "/home/arnold/assistant/config/home_assistant.env"
HA_WHITELIST_PATH = "/home/arnold/assistant/config/home_assistant_whitelist.json"


ALLOWED_ACTIONS = {"turn_on", "turn_off", "set_brightness", "set_color"}
HA_LAST_CALL_FILE = "/mnt/downloads/assistant/logs/butler_ha_last.json"
_face_hook = None


def _room_phrase(alias):
    label = str(alias or "").replace("_", " ").strip() or "cette pièce"
    prep = "de la" if label in {"chambre", "cuisine"} else "du"
    return label, prep


def _ha_messages(alias, action):
    label, prep = _room_phrase(alias)
    if action == "turn_on":
        return f"J’allume le {label}…", f"Lumière {prep} {label} allumée"
    if action == "turn_off":
        return f"J’éteins le {label}…", f"Lumière {prep} {label} éteinte"
    if action == "set_brightness":
        return f"Je règle le {label}…", f"Luminosité {prep} {label} réglée"
    if action == "set_color":
        return f"Je change la couleur {prep} {label}…", f"Couleur {prep} {label} changée"
    return f"J’agis sur {label}…", f"{label.capitalize()} mis à jour"


def _write_last_ha(payload):
    try:
        os.makedirs(os.path.dirname(HA_LAST_CALL_FILE), exist_ok=True)
        safe = {k: v for k, v in payload.items() if k not in {"token", "password", "secret"}}
        safe["timestamp"] = int(time.time())
        with open(HA_LAST_CALL_FILE, "w", encoding="utf-8") as f:
            json.dump(safe, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def _set_face(state, tone="neutral", intensity=0.5, message=""):
    payload = {"state": state, "tone": tone, "intensity": intensity, "message": message}
    try:
        with open(HA_LAST_CALL_FILE, encoding="utf-8") as f:
            last = json.load(f)
            if not isinstance(last, dict):
                last = {}
    except Exception:
        last = {}
    last["face"] = payload
    _write_last_ha(last)
    if callable(_face_hook):
        try:
            _face_hook(state, tone=tone, intensity=intensity, message=message)
            return
        except Exception:
            pass
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:8765/api/face",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=1.5).read()
    except Exception:
        pass


def load_env(path):
    env = {}

    if not os.path.exists(path):
        return {
            "ok": False,
            "error": f"Home Assistant env file missing: {path}",
            "env": env,
        }

    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()

            if not line or line.startswith("#"):
                continue

            if "=" not in line:
                continue

            key, value = line.split("=", 1)
            env[key.strip()] = value.strip().strip('"').strip("'")

    ha_url = env.get("HA_URL")
    ha_token = env.get("HA_TOKEN")

    if not ha_url:
        return {
            "ok": False,
            "error": "HA_URL missing in home_assistant.env",
            "env": env,
        }

    if not ha_token:
        return {
            "ok": False,
            "error": "HA_TOKEN missing in home_assistant.env",
            "env": env,
        }

    return {
        "ok": True,
        "error": None,
        "env": env,
    }


def load_whitelist(path):
    if not os.path.exists(path):
        return {
            "ok": False,
            "error": f"Whitelist file missing: {path}",
            "data": None,
        }

    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except Exception as e:
        return {
            "ok": False,
            "error": f"Invalid whitelist JSON: {e}",
            "data": None,
        }

    if not isinstance(data, dict):
        return {
            "ok": False,
            "error": "Whitelist root must be a JSON object",
            "data": None,
        }

    if "entities" not in data or not isinstance(data["entities"], dict):
        return {
            "ok": False,
            "error": "Whitelist must contain an 'entities' object",
            "data": None,
        }

    return {
        "ok": True,
        "error": None,
        "data": data,
    }


def ha_request(method, url, token, payload=None):
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }

    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(
        url=url,
        data=data,
        headers=headers,
        method=method,
    )

    start = time.perf_counter()

    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            raw = response.read().decode("utf-8", errors="replace")
            elapsed = time.perf_counter() - start

            try:
                parsed = json.loads(raw) if raw else None
            except Exception:
                parsed = raw

            return {
                "ok": True,
                "status": response.status,
                "elapsed_seconds": round(elapsed, 4),
                "data": parsed,
                "error": None,
            }

    except urllib.error.HTTPError as e:
        elapsed = time.perf_counter() - start
        raw = e.read().decode("utf-8", errors="replace")

        return {
            "ok": False,
            "status": e.code,
            "elapsed_seconds": round(elapsed, 4),
            "data": raw,
            "error": f"HTTP error {e.code}",
        }

    except Exception as e:
        elapsed = time.perf_counter() - start

        return {
            "ok": False,
            "status": None,
            "elapsed_seconds": round(elapsed, 4),
            "data": None,
            "error": str(e),
        }


def get_alias_config(alias):
    whitelist_result = load_whitelist(HA_WHITELIST_PATH)
    if not whitelist_result["ok"]:
        return {
            "ok": False,
            "error": whitelist_result["error"],
            "config": None,
        }

    whitelist = whitelist_result["data"]
    entities = whitelist.get("entities", {})

    if alias not in entities:
        return {
            "ok": False,
            "error": f"Alias not whitelisted: {alias}",
            "config": None,
        }

    config = entities[alias]

    entity_id = config.get("entity_id")
    domain = config.get("domain")
    allowed_actions = set(config.get("allowed_actions", []))

    if not entity_id or entity_id == "TO_FILL":
        return {
            "ok": False,
            "error": f"Alias '{alias}' has no valid entity_id configured",
            "config": None,
        }

    if not domain:
        return {
            "ok": False,
            "error": f"Alias '{alias}' has no domain configured",
            "config": None,
        }

    if not allowed_actions:
        return {
            "ok": False,
            "error": f"Alias '{alias}' has no allowed actions configured",
            "config": None,
        }

    return {
        "ok": True,
        "error": None,
        "config": {
            "alias": alias,
            "entity_id": entity_id,
            "domain": domain,
            "allowed_actions": allowed_actions,
        },
    }


def status():
    env_result = load_env(HA_ENV_PATH)
    if not env_result["ok"]:
        return {
            "ok": False,
            "error": env_result["error"],
        }

    env = env_result["env"]
    ha_url = env["HA_URL"].rstrip("/")
    token = env["HA_TOKEN"]

    result = ha_request("GET", f"{ha_url}/api/", token)

    if result["ok"]:
        return {
            "ok": True,
            "message": "Home Assistant API reachable",
            "status": result["status"],
            "elapsed_seconds": result["elapsed_seconds"],
            "data": result["data"],
        }

    return {
        "ok": False,
        "message": "Home Assistant API not reachable",
        "status": result["status"],
        "elapsed_seconds": result["elapsed_seconds"],
        "error": result["error"],
        "data": result["data"],
    }


def get_state(alias):
    env_result = load_env(HA_ENV_PATH)
    if not env_result["ok"]:
        return {
            "ok": False,
            "error": env_result["error"],
        }

    alias_result = get_alias_config(alias)
    if not alias_result["ok"]:
        return {
            "ok": False,
            "error": alias_result["error"],
        }

    env = env_result["env"]
    ha_url = env["HA_URL"].rstrip("/")
    token = env["HA_TOKEN"]
    entity_id = alias_result["config"]["entity_id"]

    result = ha_request("GET", f"{ha_url}/api/states/{entity_id}", token)

    if result["ok"]:
        data = result["data"]

        return {
            "ok": True,
            "alias": alias,
            "entity_id": entity_id,
            "state": data.get("state") if isinstance(data, dict) else None,
            "friendly_name": (
                data.get("attributes", {}).get("friendly_name")
                if isinstance(data, dict)
                else None
            ),
            "elapsed_seconds": result["elapsed_seconds"],
        }

    return {
        "ok": False,
        "alias": alias,
        "entity_id": entity_id,
        "status": result["status"],
        "error": result["error"],
        "data": result["data"],
    }


def get_sensor(alias, metric):
    """
    Reads a whitelisted sensor metric (e.g. temperature, humidity) via Home
    Assistant. Refuses any alias/metric not explicitly present in the
    whitelist's "sensors" section. Never accepts a raw sensor entity_id.
    """
    env_result = load_env(HA_ENV_PATH)
    if not env_result["ok"]:
        return {
            "ok": False,
            "error": env_result["error"],
        }

    whitelist_result = load_whitelist(HA_WHITELIST_PATH)
    if not whitelist_result["ok"]:
        return {
            "ok": False,
            "error": whitelist_result["error"],
        }

    sensors = whitelist_result["data"].get("sensors", {})
    if alias not in sensors:
        return {
            "ok": False,
            "error": f"Sensor alias not whitelisted: {alias}",
        }

    sensor_config = sensors[alias]
    metrics = sensor_config.get("metrics", {})

    if metric not in metrics:
        return {
            "ok": False,
            "error": f"Metric \'{metric}\' not available for sensor alias \'{alias}\'. "
                     f"Available metrics: {list(metrics.keys())}",
        }

    entity_id = metrics[metric]
    room = sensor_config.get("room")

    env = env_result["env"]
    ha_url = env["HA_URL"].rstrip("/")
    token = env["HA_TOKEN"]

    result = ha_request("GET", f"{ha_url}/api/states/{entity_id}", token)

    if not result["ok"]:
        return {
            "ok": False,
            "alias": alias,
            "metric": metric,
            "entity_id": entity_id,
            "status": result["status"],
            "error": result["error"],
        }

    data = result["data"]
    value = data.get("state") if isinstance(data, dict) else None
    unit = (
        data.get("attributes", {}).get("unit_of_measurement")
        if isinstance(data, dict)
        else None
    )
    friendly_name = (
        data.get("attributes", {}).get("friendly_name")
        if isinstance(data, dict)
        else None
    )

    return {
        "ok": True,
        "alias": alias,
        "metric": metric,
        "entity_id": entity_id,
        "value": value,
        "unit": unit,
        "friendly_name": friendly_name,
        "room": room,
        "elapsed_seconds": result["elapsed_seconds"],
    }


def call(alias, action, brightness=None, color=None, dry_run=False):
    if action not in ALLOWED_ACTIONS:
        _set_face("serious", tone="serious", message="Action refusée")
        return {
            "ok": False,
            "error": f"Action not supported by Butler: {action}",
        }

    alias_result = get_alias_config(alias)
    if not alias_result["ok"]:
        _set_face("confused", tone="concerned", message="Je n’ai pas trouvé cette lumière")
        return {
            "ok": False,
            "error": alias_result["error"],
        }

    config = alias_result["config"]
    entity_id = config["entity_id"]
    domain = config["domain"]
    allowed_actions = config["allowed_actions"]

    if action not in allowed_actions:
        _set_face("serious", tone="serious", message="Action Home Assistant refusée")
        return {
            "ok": False,
            "error": f"Action '{action}' not allowed for alias '{alias}'",
        }

    payload = {
        "entity_id": entity_id,
    }

    service = action

    if action == "set_brightness":
        if brightness is None:
            return {
                "ok": False,
                "error": "Brightness required for set_brightness",
            }

        try:
            brightness_int = int(brightness)
        except Exception:
            return {
                "ok": False,
                "error": "Brightness must be an integer from 0 to 100",
            }

        if brightness_int < 0 or brightness_int > 100:
            return {
                "ok": False,
                "error": "Brightness must be between 0 and 100",
            }

        service = "turn_on"
        payload["brightness"] = round((brightness_int / 100) * 255)

    if action == "set_color":
        # set_color is handled by the dedicated call_color() function, which
        # already existed and validates against the whitelist's color table.
        # Redirect here rather than duplicating that logic.
        return {
            "ok": False,
            "error": "set_color requires a color name; use call_color(alias, color_name) instead of call()",
        }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "alias": alias,
            "entity_id": entity_id,
            "domain": domain,
            "service": service,
            "payload": payload,
            "message": "Dry-run only. No Home Assistant action executed.",
        }

    env_result = load_env(HA_ENV_PATH)
    if not env_result["ok"]:
        _set_face("failed", tone="concerned", message="Home Assistant ne répond pas")
        return {
            "ok": False,
            "error": env_result["error"],
        }

    env = env_result["env"]
    ha_url = env["HA_URL"].rstrip("/")
    token = env["HA_TOKEN"]

    url = f"{ha_url}/api/services/{domain}/{service}"

    acting_msg, success_msg = _ha_messages(alias, action)
    _write_last_ha({"alias": alias, "entity_id": entity_id, "domain": domain, "service": service, "status": "calling", "message": acting_msg})
    _set_face("acting", tone="focused", message=acting_msg)
    result = ha_request("POST", url, token, payload)

    if result["ok"]:
        _write_last_ha({"alias": alias, "entity_id": entity_id, "domain": domain, "service": service, "status": "ok", "message": success_msg, "elapsed_seconds": result["elapsed_seconds"]})
        _set_face("success", tone="helpful", message=success_msg)
        return {
            "ok": True,
            "alias": alias,
            "entity_id": entity_id,
            "domain": domain,
            "service": service,
            "elapsed_seconds": result["elapsed_seconds"],
            "message": success_msg,
            "data": result["data"],
        }

    # Échec HA — mapper vers l'état visage approprié
    if result.get("status") is None:
        _write_last_ha({"alias": alias, "entity_id": entity_id, "domain": domain, "service": service, "status": "unreachable", "error": result.get("error")})
        _set_face("failed", tone="concerned", message="Home Assistant ne répond pas")
    elif result.get("status", 0) >= 400:
        _write_last_ha({"alias": alias, "entity_id": entity_id, "domain": domain, "service": service, "status": result.get("status"), "error": result.get("error")})
        _set_face("confused", tone="concerned", message=f"HA erreur {result.get('status','')}")
    else:
        _write_last_ha({"alias": alias, "entity_id": entity_id, "domain": domain, "service": service, "status": "failed", "error": result.get("error")})
        _set_face("failed", message=(result.get("error") or "Erreur HA")[:60])
    return {
        "ok": False,
        "alias": alias,
        "entity_id": entity_id,
        "domain": domain,
        "service": service,
        "status": result["status"],
        "elapsed_seconds": result["elapsed_seconds"],
        "error": result["error"],
        "data": result["data"],
    }


def call_color(alias, color_name, dry_run=False):
    """
    Sets a light to a whitelisted color name only. The color name must exist
    in the whitelist's "colors" table (RGB triplet). No raw RGB/hex values
    are ever accepted from the caller - only a name from the fixed internal
    table, preventing arbitrary color injection.
    """
    alias_result = get_alias_config(alias)
    if not alias_result["ok"]:
        return {"ok": False, "error": alias_result["error"]}

    config = alias_result["config"]
    entity_id = config["entity_id"]
    domain = config["domain"]
    allowed_actions = config["allowed_actions"]

    if "set_color" not in allowed_actions:
        return {"ok": False, "error": f"set_color not allowed for alias '{alias}'"}

    whitelist_result = load_whitelist(HA_WHITELIST_PATH)
    if not whitelist_result["ok"]:
        return {"ok": False, "error": whitelist_result["error"]}

    colors = whitelist_result["data"].get("colors", {})
    if color_name not in colors:
        return {
            "ok": False,
            "error": f"Color '{color_name}' not whitelisted. Available colors: {list(colors.keys())}",
        }

    rgb = colors[color_name]
    payload = {"entity_id": entity_id, "rgb_color": rgb}

    if dry_run:
        return {
            "ok": True, "dry_run": True, "alias": alias, "entity_id": entity_id,
            "domain": domain, "service": "turn_on", "payload": payload,
            "message": "Dry-run only. No Home Assistant action executed.",
        }

    env_result = load_env(HA_ENV_PATH)
    if not env_result["ok"]:
        return {"ok": False, "error": env_result["error"]}

    env = env_result["env"]
    ha_url = env["HA_URL"].rstrip("/")
    token = env["HA_TOKEN"]

    url = f"{ha_url}/api/services/{domain}/turn_on"
    result = ha_request("POST", url, token, payload)

    if result["ok"]:
        return {
            "ok": True, "alias": alias, "entity_id": entity_id, "color": color_name,
            "rgb": rgb, "elapsed_seconds": result["elapsed_seconds"],
            "message": f"Home Assistant color set: {alias} -> {color_name}",
            "data": result["data"],
        }

    return {
        "ok": False, "alias": alias, "entity_id": entity_id, "color": color_name,
        "status": result["status"], "error": result["error"],
    }


def call_scene(alias, scene_name, dry_run=False):
    """
    Activates a whitelisted scene. The scene must be explicitly present in
    the whitelist's "scenes" section for the given room alias - never
    accepts a raw scene entity_id from the caller. Note: Hue-synced scenes
    in Home Assistant commonly report state "unavailable" even though they
    remain callable via scene.turn_on; this is expected, not an error.
    """
    whitelist_result = load_whitelist(HA_WHITELIST_PATH)
    if not whitelist_result["ok"]:
        return {"ok": False, "error": whitelist_result["error"]}

    scenes = whitelist_result["data"].get("scenes", {})
    room_scenes = scenes.get(alias, {})

    if scene_name not in room_scenes:
        return {
            "ok": False,
            "error": f"Scene '{scene_name}' not whitelisted for alias '{alias}'. "
                     f"Available scenes: {list(room_scenes.keys())}",
        }

    scene_entity_id = room_scenes[scene_name]
    payload = {"entity_id": scene_entity_id}

    if dry_run:
        return {
            "ok": True, "dry_run": True, "alias": alias, "scene": scene_name,
            "scene_entity_id": scene_entity_id, "service": "scene.turn_on",
            "message": "Dry-run only. No Home Assistant action executed.",
        }

    env_result = load_env(HA_ENV_PATH)
    if not env_result["ok"]:
        return {"ok": False, "error": env_result["error"]}

    env = env_result["env"]
    ha_url = env["HA_URL"].rstrip("/")
    token = env["HA_TOKEN"]

    url = f"{ha_url}/api/services/scene/turn_on"
    result = ha_request("POST", url, token, payload)

    if result["ok"]:
        return {
            "ok": True, "alias": alias, "scene": scene_name,
            "scene_entity_id": scene_entity_id, "elapsed_seconds": result["elapsed_seconds"],
            "message": f"Home Assistant scene activated: {alias} -> {scene_name}",
            "data": result["data"],
        }

    return {
        "ok": False, "alias": alias, "scene": scene_name,
        "scene_entity_id": scene_entity_id, "status": result["status"], "error": result["error"],
    }


def print_json(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def usage():
    print(
        """
Usage:
  ha_whitelist_control.py status
  ha_whitelist_control.py state <alias>
  ha_whitelist_control.py sensor <alias> <metric>
  ha_whitelist_control.py dry-run <alias> <turn_on|turn_off|set_brightness> [brightness_0_100]
  ha_whitelist_control.py call <alias> <turn_on|turn_off|set_brightness> [brightness_0_100]

Examples:
  python3 ha_whitelist_control.py status
  python3 ha_whitelist_control.py state salon
  python3 ha_whitelist_control.py sensor capteur_principal temperature
  python3 ha_whitelist_control.py sensor capteur_principal humidity
  python3 ha_whitelist_control.py dry-run salon turn_on
  python3 ha_whitelist_control.py dry-run salon set_brightness 40
  python3 ha_whitelist_control.py call salon turn_off
"""
    )


def main():
    if len(sys.argv) < 2:
        usage()
        sys.exit(1)

    command = sys.argv[1]

    if command == "status":
        print_json(status())
        return

    if command == "state":
        if len(sys.argv) != 3:
            usage()
            sys.exit(1)

        alias = sys.argv[2]
        print_json(get_state(alias))
        return

    if command == "sensor":
        if len(sys.argv) != 4:
            usage()
            sys.exit(1)

        alias = sys.argv[2]
        metric = sys.argv[3]
        print_json(get_sensor(alias, metric))
        return



    if command == "dry-run":
        if len(sys.argv) not in (4, 5):
            usage()
            sys.exit(1)

        alias = sys.argv[2]
        action = sys.argv[3]
        brightness = sys.argv[4] if len(sys.argv) == 5 else None

        print_json(call(alias, action, brightness=brightness, dry_run=True))
        return

    if command == "call":
        if len(sys.argv) not in (4, 5):
            usage()
            sys.exit(1)

        alias = sys.argv[2]
        action = sys.argv[3]
        brightness = sys.argv[4] if len(sys.argv) == 5 else None

        print_json(call(alias, action, brightness=brightness, dry_run=False))
        return

    usage()
    sys.exit(1)


if __name__ == "__main__":
    main()
