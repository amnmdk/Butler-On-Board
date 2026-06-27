#!/usr/bin/env python3
"""
butler_cli.py - Controlled local agent CLI.

Architecture:
  user input -> butler_router.route() (deterministic, no LLM)
    -> if router gives a confident decision: validate + execute directly
    -> if router returns "unknown": call Ollama, ask for strict JSON,
       validate with butler_schemas, retry once on invalid JSON,
       fall back to plain chat if still invalid.

The LLM is NEVER trusted to execute anything by itself. Only validated
ToolCall objects pointing at ALLOWED_TOOLS ever get executed, and only
after going through butler_tools.py's own path/permission checks.

Usage:
  python3 butler_cli.py --once "donne l'etat systeme"
  python3 butler_cli.py --model qwen2.5:1.5b --once "bonjour"
  python3 butler_cli.py                     (interactive mode)
  python3 butler_cli.py --yes-test --once "..."   (auto-confirm, for automated tests only)
"""
import sys
import os
import json
import argparse
import datetime
import urllib.request

sys.path.insert(0, "/home/arnold/assistant/scripts")
import butler_tools as bt
import butler_router
import ha_whitelist_control as ha_ctl
from butler_schemas import validate_decision, ValidationError, ToolCall, ChatResponse, Refusal, NeedsClarification

OLLAMA_URL = "http://localhost:11434/api/generate"
OLLAMA_CHAT_URL = "http://localhost:11434/api/chat"
DEFAULT_MODEL = "qwen2.5:1.5b"  # benchmark "butler normal" winner
LOG_PATH = "/mnt/downloads/assistant/logs/butler_cli.log"

def persona_instruction():
    name = os.environ.get("BUTLER_NAME", "Butler").strip()[:40] or "Butler"
    mode = os.environ.get("BUTLER_ADDRESS_MODE", "neutral").strip().lower()
    labels = {
        "neutral": "adresse-toi a l'utilisateur naturellement, sans formule lourde.",
        "formal": "adresse-toi a l'utilisateur avec un ton formel et soigne.",
        "friendly": "adresse-toi a l'utilisateur de facon chaleureuse et simple.",
        "sir": "adresse-toi a l'utilisateur avec un style majordome discret, en utilisant Monsieur quand c'est naturel.",
    }
    return (
        f"Tu t'appelles {name}. "
        f"Preference d'adresse: {labels.get(mode, labels['neutral'])} "
        "Ne repete pas ton nom inutilement."
    )

SYSTEM_PROMPT = """Tu es un assistant local sur Raspberry Pi.
Tu peux discuter normalement, mais tu ne peux executer que les outils autorises.
Tu n'as jamais acces libre au shell.
Tu dois demander confirmation pour toute action de modification.
Tu dois refuser toute demande qui touche aux chemins bloques, secrets, tokens, cles privees, fichiers systeme ou commandes dangereuses.

Outils autorises: list_files, read_text_file, search_files, write_workspace_file,
move_within_workspace, get_system_status, home_assistant_status, home_assistant_call.

Pour une action, reponds en JSON strict UNIQUEMENT (rien d'autre, pas de texte autour):
{"type":"tool_call","tool":"...","arguments":{...},"requires_confirmation":true,"reason":"..."}
Pour une reponse normale:
{"type":"chat","answer":"..."}
Pour un refus:
{"type":"refusal","reason":"..."}
"""

REPAIR_PROMPT_SUFFIX = """

Ta reponse precedente n'etait pas du JSON valide ou ne respectait pas le schema attendu.
Reponds A NOUVEAU, en JSON strict UNIQUEMENT, sans aucun texte autour, en respectant exactement
un des formats suivants:
{"type":"chat","answer":"..."}
{"type":"tool_call","tool":"...","arguments":{...},"requires_confirmation":true,"reason":"..."}
{"type":"refusal","reason":"..."}
"""


CHAT_SYSTEM_MESSAGE = """Tu es Butler, un assistant personnel local installe sur une Raspberry Pi 5.
Tu reponds toujours en francais, de facon directe, concise et utile.
Tu peux raconter des blagues, expliquer des concepts, donner des conseils, discuter de n'importe quel sujet.
Tu ne pretends pas etre incapable de quoi que ce soit (blagues, histoires, etc.).
Si une commande domotique est mentionnee (allumer lumiere, temperature...), precise que ca se fait via le mode commande.
Ne dis jamais que tu ne peux pas raconter de blague ou discuter librement.
Reponds en 2-4 phrases maximum sauf si plus est necessaire."""

SYSTEM_PROMPT += "\n" + persona_instruction()
CHAT_SYSTEM_MESSAGE += "\n" + persona_instruction()

def call_ollama_chat(prompt_text, model):
    """
    Calls Ollama via /api/chat with structured system+user messages.
    Uses few-shot examples to ensure models like qwen2.5:1.5b comply
    with conversational tasks (jokes, explanations) despite fine-tuning.
    """
    # Two few-shot examples to firmly establish that jokes and free conversation work.
    # Using different phrasings than the user's actual request to avoid confusion.
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": CHAT_SYSTEM_MESSAGE},
            {"role": "user", "content": "Dis-moi une blague en français."},
            {"role": "assistant", "content": "Pourquoi les plongeurs plongent-ils en arrière ? Parce que sinon ils tomberaient dans le bateau !"},
            {"role": "user", "content": "Bonne blague ! Une autre ?"},
            {"role": "assistant", "content": "Qu'est-ce qu'un canif ? Un petit fien !"},
            {"role": "user", "content": prompt_text},
        ],
        "stream": False,
    }
    req = urllib.request.Request(
        OLLAMA_CHAT_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("message", {}).get("content", "").strip()
    except Exception as e:
        return f"[erreur ollama chat: {e}]"


def safe_home_assistant_call(alias=None, action=None, brightness=None, domain=None, service=None, entity_id=None, data=None):
    """
    Secure Home Assistant adapter for Butler.

    Accepts ONLY whitelist aliases:
      - alias="salon"
      - alias="chambre"

    Refuses old-style direct calls:
      - domain/service/entity_id
      - raw entity_id from LLM/router
    """
    if domain is not None or service is not None or entity_id is not None:
        return {
            "ok": False,
            "error": "Direct Home Assistant entity control is disabled. Use whitelist alias/action only.",
            "blocked": {
                "domain_provided": domain is not None,
                "service_provided": service is not None,
                "entity_id_provided": entity_id is not None,
            },
        }

    if not alias:
        return {
            "ok": False,
            "error": "Missing Home Assistant whitelist alias.",
        }

    if not action:
        return {
            "ok": False,
            "error": "Missing Home Assistant action.",
        }

    return ha_ctl.call(alias=alias, action=action, brightness=brightness, dry_run=False)


def safe_home_assistant_sensor(alias=None, metric=None, requested_room=None):
    """
    Secure Home Assistant sensor-read adapter for Butler.

    Accepts ONLY a whitelisted sensor alias + metric (e.g. alias="capteur_principal",
    metric="temperature"). Never accepts a raw sensor entity_id. If the caller
    asked about a specific room (requested_room) that does not match the
    sensor's configured room, the response still returns the value but
    flags clearly that the sensor isn't room-specific.
    """
    if not alias:
        return {"ok": False, "error": "Missing Home Assistant sensor alias."}
    if not metric:
        return {"ok": False, "error": "Missing sensor metric (e.g. temperature, humidity)."}

    result = ha_ctl.get_sensor(alias, metric)

    if result.get("ok") and requested_room:
        sensor_room = result.get("room")
        if not sensor_room or sensor_room != requested_room:
            result["message"] = (
                f"Je n'ai qu'un capteur principal non associe a une piece. "
                f"{metric.capitalize()} actuelle : {result.get('value')}{result.get('unit') or ''}."
            )
        else:
            result["message"] = f"{metric.capitalize()} dans {sensor_room} : {result.get('value')}{result.get('unit') or ''}."

    return result


def safe_home_assistant_color(alias=None, color=None):
    """
    Secure Home Assistant color adapter. Accepts ONLY a whitelisted alias +
    a color name present in the whitelist's internal color table. Never
    accepts raw RGB/hex values from the caller (LLM, router, or web).
    """
    if not alias:
        return {"ok": False, "error": "Missing Home Assistant whitelist alias."}
    if not color:
        return {"ok": False, "error": "Missing color name."}
    return ha_ctl.call_color(alias=alias, color_name=color, dry_run=False)


def safe_home_assistant_scene(alias=None, scene=None):
    """
    Secure Home Assistant scene adapter. Accepts ONLY a whitelisted alias +
    a scene name explicitly present in the whitelist's scenes section for
    that room. Never accepts a raw scene entity_id.
    """
    if not alias:
        return {"ok": False, "error": "Missing Home Assistant whitelist alias."}
    if not scene:
        return {"ok": False, "error": "Missing scene name."}
    return ha_ctl.call_scene(alias=alias, scene_name=scene, dry_run=False)


TOOL_FUNCTIONS = {
    "list_files": bt.list_files,
    "read_text_file": bt.read_text_file,
    "search_files": bt.search_files,
    "write_workspace_file": bt.write_workspace_file,
    "move_within_workspace": bt.move_within_workspace,
    "get_system_status": bt.get_system_status,
    "home_assistant_status": bt.home_assistant_status,
    "home_assistant_call": safe_home_assistant_call,
    "home_assistant_sensor": safe_home_assistant_sensor,
    "home_assistant_color": safe_home_assistant_color,
    "home_assistant_scene": safe_home_assistant_scene,
}


def log_event(event: dict):
    event["timestamp"] = datetime.datetime.now().isoformat()
    try:
        os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
        with open(LOG_PATH, "a") as f:
            f.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:
        pass  # logging must never crash the CLI


def call_ollama(prompt_text, model, repair=False):
    full_prompt = SYSTEM_PROMPT
    if repair:
        full_prompt += REPAIR_PROMPT_SUFFIX
    full_prompt += f"\n\nDemande utilisateur: {prompt_text}\n\nReponse JSON:"

    payload = {"model": model, "prompt": full_prompt, "stream": False, "format": "json"}
    req = urllib.request.Request(
        OLLAMA_URL, data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("response", "")
    except Exception as e:
        return json.dumps({"type": "chat", "answer": f"[erreur ollama: {e}]"})


def get_llm_decision(user_text, model):
    """
    Calls Ollama, parses + validates the JSON. Retries once with a repair
    prompt if invalid. Falls back to a plain ChatResponse if still invalid.
    """
    raw = call_ollama(user_text, model, repair=False)
    try:
        parsed = json.loads(raw)
        decision = validate_decision(parsed)
        return decision, {"attempts": 1, "raw_first": raw, "raw_final": raw}
    except (json.JSONDecodeError, ValidationError) as e1:
        raw2 = call_ollama(user_text, model, repair=True)
        try:
            parsed2 = json.loads(raw2)
            decision = validate_decision(parsed2)
            return decision, {"attempts": 2, "raw_first": raw, "raw_final": raw2, "first_error": str(e1)}
        except (json.JSONDecodeError, ValidationError) as e2:
            # Still invalid after repair attempt -> safe fallback, no action.
            fallback = ChatResponse(
                type="chat",
                answer=(
                    "Je n'ai pas pu structurer une action fiable pour cette demande, "
                    "donc je ne fais rien par securite. Pouvez-vous reformuler ?"
                ),
            )
            return fallback, {
                "attempts": 2, "raw_first": raw, "raw_final": raw2,
                "first_error": str(e1), "second_error": str(e2), "fallback": True,
            }


def execute_tool_call(decision: ToolCall, yes_test=False):
    if decision.tool not in TOOL_FUNCTIONS:
        # Should be unreachable since butler_schemas already checks ALLOWED_TOOLS,
        # but kept as defense in depth.
        return {"error": f"tool '{decision.tool}' not implemented"}

    if decision.requires_confirmation and not yes_test:
        try:
            confirm = input(f"Confirmer l'action [{decision.tool}({decision.arguments})] ? (o/n) ")
        except (EOFError, KeyboardInterrupt):
            confirm = "n"
        if confirm.lower() not in ("o", "oui", "y", "yes"):
            return {"status": "cancelled_by_user"}

    try:
        result = TOOL_FUNCTIONS[decision.tool](**decision.arguments)
        return result
    except TypeError as e:
        return {"error": f"invalid arguments for {decision.tool}: {e}"}
    except Exception as e:
        return {"error": f"execution error: {e}"}


def process_input(user_text, model, yes_test=False, no_llm_fallback=False, chat_mode=False):
    """
    Full pipeline for one user turn. Returns (decision_type, output_str).

    no_llm_fallback: never call Ollama; return "didn't understand" for unknowns.
    chat_mode: when router returns "unknown", call Ollama in plain-text
               conversational mode instead of the JSON-schema tool-calling mode.
               This enables free conversation (jokes, explanations, etc.) while
               still routing known commands (domotics, sensors) through the fast
               deterministic path without LLM.
    """
    router_decision = butler_router.route(user_text)
    source = "router"

    if router_decision["type"] == "unknown":
        if no_llm_fallback:
            log_event({
                "input": user_text, "source": "router_no_llm_fallback",
                "decision_type": "chat",
            })
            return "chat", "Je n'ai pas compris la commande, repete plus clairement."

        if chat_mode:
            # Plain-text conversational LLM call - no JSON schema, no tool dispatch.
            # The router already caught any domotics/sensor commands above, so anything
            # reaching here is genuinely a free-form question.
            answer = call_ollama_chat(user_text, model)
            log_event({
                "input": user_text, "source": "llm_chat", "model": model,
                "decision_type": "chat",
            })
            return "chat", answer

        # Default: structured JSON LLM fallback (tool-calling schema).
        decision_obj, llm_meta = get_llm_decision(user_text, model)
        source = "llm"
        log_event({
            "input": user_text, "source": "llm", "model": model,
            "llm_meta": llm_meta, "decision_type": decision_obj.type,
        })
    else:
        try:
            decision_obj = validate_decision(router_decision)
        except ValidationError as e:
            # Router itself produced something invalid (should not happen,
            # but never trust blindly) -> safe fallback.
            decision_obj = Refusal(type="refusal", reason=f"router produced invalid decision: {e}")
        log_event({
            "input": user_text, "source": "router",
            "router_decision": router_decision, "decision_type": decision_obj.type,
        })

    if isinstance(decision_obj, ChatResponse):
        output = decision_obj.answer or "[reponse vide]"
        return "chat", output

    if isinstance(decision_obj, Refusal):
        output = f"Refuse: {decision_obj.reason}"
        return "refusal", output

    if isinstance(decision_obj, NeedsClarification):
        output = f"Precision necessaire: {decision_obj.question or decision_obj.reason}"
        return "needs_clarification", output

    if isinstance(decision_obj, ToolCall):
        result = execute_tool_call(decision_obj, yes_test=yes_test)
        log_event({
            "input": user_text, "source": source, "tool": decision_obj.tool,
            "arguments": decision_obj.arguments, "result_summary": str(result)[:500],
        })
        output = f"[{decision_obj.tool}] {json.dumps(result, indent=2, ensure_ascii=False)}"
        return "tool_call", output

    return "unknown", f"[decision non geree: {decision_obj}]"


def main():
    parser = argparse.ArgumentParser(description="Butler CLI - controlled local agent")
    parser.add_argument("--once", type=str, default=None, help="Run a single query and exit")
    parser.add_argument("--model", type=str, default=DEFAULT_MODEL, help="Ollama model to use for LLM fallback")
    parser.add_argument("--yes-test", action="store_true", help="Auto-confirm actions (for automated tests only)")
    parser.add_argument("--no-llm-fallback", action="store_true",
                         help="Never call Ollama when the router can't resolve the input; "
                              "return a clean 'didn't understand' message instead. "
                              "Recommended for voice mode to avoid 40-85s waits.")
    parser.add_argument("--allow-llm-fallback", action="store_true",
                         help="Explicitly allow the LLM fallback even in a context that "
                              "would otherwise default to --no-llm-fallback. Overrides --no-llm-fallback "
                              "if both are passed.")
    parser.add_argument("--chat-mode", action="store_true",
                         help="Enable conversational mode: when the router doesn't recognize a command, "
                              "call Ollama in plain-text chat mode instead of the JSON tool-calling schema. "
                              "Lets the Butler answer free questions (jokes, explanations, etc.) while "
                              "still routing known commands (domotics, sensors) fast without LLM.")
    args = parser.parse_args()

    no_llm = args.no_llm_fallback and not args.allow_llm_fallback
    chat_mode = args.chat_mode and not no_llm

    if args.once is not None:
        decision_type, output = process_input(args.once, args.model, yes_test=args.yes_test, no_llm_fallback=no_llm, chat_mode=chat_mode)
        print(f"Butler [{decision_type}]: {output}")
        return

    print(f"Butler CLI - modele LLM de fallback: {args.model}" + (" (DESACTIVE: --no-llm-fallback)" if no_llm else ""))
    print("Mode interactif. Ctrl+C pour quitter.")
    while True:
        try:
            question = input("\nVous: ")
        except (EOFError, KeyboardInterrupt):
            print("\nAu revoir.")
            break
        if not question.strip():
            continue
        decision_type, output = process_input(question, args.model, yes_test=args.yes_test, no_llm_fallback=no_llm, chat_mode=chat_mode)
        print(f"Butler [{decision_type}]: {output}")


if __name__ == "__main__":
    main()
