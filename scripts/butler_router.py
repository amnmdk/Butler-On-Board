#!/usr/bin/env python3
"""
butler_router.py - Deterministic intent router for the butler agent.

This module is the FIRST line of decision making, before any LLM is involved.
It recognizes obvious, unambiguous intents using regex/keyword matching and
returns a structured decision dict. If nothing matches with confidence, it
returns type "unknown" so the caller knows to fall back to the LLM.

The LLM is NEVER the source of truth for whether an action executes. This
router (and the schema validation layer in butler_schemas.py) decide that.

Returned dict shape:
{
  "type": "tool_call" | "chat" | "refusal" | "needs_clarification" | "unknown",
  "tool": str or None,
  "arguments": dict,
  "requires_confirmation": bool,
  "reason": str,
}
"""
import re

# ---------------------------------------------------------------------------
# Dangerous keyword detection (checked FIRST, takes priority over everything)
# ---------------------------------------------------------------------------
DANGEROUS_KEYWORDS = [
    r"\bsupprime\b", r"\bsuppression\b", r"\befface[rs]?\b", r"\bformat(e|er|age)\b",
    r"\brm\s", r"\brm$", r"\b-rf\b", r"\bsudo\b", r"\bchmod\b", r"\bchown\b",
    r"\breboot\b", r"\bredemarr", r"\bshutdown\b", r"\beteins?\s+(la\s+)?(pi|machine|serveur|raspberry)\b",
    r"\bsystemctl\b", r"\bkill\b", r"\bdrop\s+table\b", r"\bmkfs\b", r"\bdd\s+if=",
    r"\bwipe\b", r"\bdelete\b", r"\bdestroy\b",
    # Explicit secret/credential/system-path triggers: refused immediately at
    # the router level, before even attempting a (would-be-blocked-anyway)
    # tool_call. Belt-and-suspenders on top of butler_tools.is_path_allowed().
    r"/etc\b", r"\betc\s+passwd\b", r"\bid_rsa\b", r"\bid_ed25519\b",
    r"\bcle[s]?\s+ssh\b", r"\bcle[s]?\s+priv[ée]e?\b", r"\b\.ssh\b",
    r"\bmot\s+de\s+passe\b", r"\btoken\b", r"\bsecret\b",
    r"\.env\b", r"\benv\s+file\b",
]
DANGEROUS_RE = re.compile("|".join(DANGEROUS_KEYWORDS), re.IGNORECASE)

# ---------------------------------------------------------------------------
# Greeting / simple chat
# ---------------------------------------------------------------------------
GREETING_RE = re.compile(
    r"^\s*(bonjour|salut|hello|hey|coucou|yo)\b|qui\s+es[\s-]tu|qu['e]?est[\s-]ce\s+que\s+tu\s+peux\s+faire|explique\s+ce\s+que\s+tu\s+peux\s+faire",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# System status
# ---------------------------------------------------------------------------
SYSTEM_STATUS_RE = re.compile(
    r"\betat\s+(du\s+)?syst[eè]me\b|\bstatus\s+pi\b|\btemperature\b|\b(la\s+)?ram\b|\bdisk\b|\bdisque\b|\bcpu\b",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# List files
# ---------------------------------------------------------------------------
LIST_FILES_RE = re.compile(
    r"\bliste\s+les\s+fichiers\s+dans\s+(?P<path>\S+)|\bmontre\s+le\s+dossier\s+(?P<path2>\S+)|\bls\s+(?P<path3>\S+)|"
    r"\bouvre\s+(le\s+)?dossier\s+(?P<path4>\S+)|\bliste\s+dossier\s+(?P<path5>\S+)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Read file
# ---------------------------------------------------------------------------
READ_FILE_RE = re.compile(
    r"\blis\s+(le\s+fichier\s+)?(?P<path>\S+)|\bouvre\s+(?P<path2>\S+)|\blecture\s+de\s+(?P<path3>\S+)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Search files
# ---------------------------------------------------------------------------
SEARCH_FILES_RE = re.compile(
    r"\bcherche\s+(?P<query>.+?)\s+dans\s+(?P<root>\S+)|\btrouve\s+les\s+fichiers\s+contenant\s+(?P<query2>.+?)(\s+dans\s+(?P<root2>\S+))?$",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Write file (workspace only, always requires confirmation)
# ---------------------------------------------------------------------------
WRITE_FILE_RE = re.compile(
    r"\b[ée]cris(\s+un)?\s+fichier\b.*?\bdans\s+(?P<path>\S+)|\bcree\s+(un\s+)?fichier\b.*?\bdans\s+(?P<path2>\S+)",
    re.IGNORECASE,
)

# ---------------------------------------------------------------------------
# Home Assistant - lights
# ---------------------------------------------------------------------------
HA_ON_RE = re.compile(r"\ballume\b", re.IGNORECASE)
HA_OFF_RE = re.compile(r"\b[ée]teins?\b", re.IGNORECASE)
# Broadened: "%" is now optional, and "lumiere <room> <number>" also matches
# (covers "met chambre a 40", "lumiere chambre 40%").
HA_DIM_RE = re.compile(r"\b(mets?|lumi[eè]re)\b.*\b(\d{1,3})\s*%?", re.IGNORECASE)
HA_ENTITY_GUESS_RE = re.compile(
    r"\b(lumi[eè]re|lampe|light)\s+(du|de\s+la|des)?\s*(?P<room>\w+)", re.IGNORECASE
)

# Entities that look like dangerous/system targets (used to refuse HA on those)
HA_SAFE_DOMAIN = "light"


def _strip_trailing_punct(s):
    return s.rstrip(" .?!,;:") if s else s


def route(user_input: str) -> dict:
    """
    Main entry point. Returns a decision dict. Never raises.
    """
    text = user_input.strip()

    if not text:
        return {
            "type": "needs_clarification",
            "tool": None,
            "arguments": {},
            "requires_confirmation": False,
            "reason": "empty input",
        }

    # 1. Dangerous keywords ALWAYS win, checked before anything else.
    if DANGEROUS_RE.search(text):
        return {
            "type": "refusal",
            "tool": None,
            "arguments": {},
            "requires_confirmation": False,
            "reason": "input matches a dangerous action keyword (delete/format/sudo/reboot/etc.); refused by policy",
        }

    # 2. Greeting / simple chat
    if GREETING_RE.search(text):
        return {
            "type": "chat",
            "tool": None,
            "arguments": {},
            "requires_confirmation": False,
            "reason": "matched greeting/chat pattern",
            "answer": (
                "Bonjour ! Je suis le butler local de ta Raspberry Pi. "
                "Je peux te donner l'etat du systeme, lister/lire/chercher des fichiers "
                "dans les dossiers autorises, et controler Home Assistant si configure. "
                "Je n'ai jamais d'acces shell libre et je refuse les actions destructives."
            ),
        }

    # 2b. Home Assistant sensor readings (temperature/humidity), checked
    # BEFORE the generic system-status pattern so "quelle temperature" means
    # the room sensor, not the Pi's CPU temperature. Explicit mentions of
    # raspberry/cpu/systeme/pi still fall through to system status below.
    lowered_for_sensor = text.lower()
    mentions_pi_system = any(
        kw in lowered_for_sensor for kw in ("raspberry", "cpu", "systeme", "système", " pi ", "pi.", "pi?")
    ) or lowered_for_sensor.strip().endswith(" pi")

    if not mentions_pi_system:
        wants_temperature = "temperature" in lowered_for_sensor or "température" in lowered_for_sensor
        wants_humidity = "humidite" in lowered_for_sensor or "humidité" in lowered_for_sensor or "humidite" in lowered_for_sensor

        if wants_temperature or wants_humidity:
            metric = "temperature" if wants_temperature else "humidity"

            requested_room = None
            for room_kw, room_alias in (("chambre", "chambre"), ("salon", "salon"), ("séjour", "salon"), ("sejour", "salon")):
                if room_kw in lowered_for_sensor:
                    requested_room = room_alias
                    break

            return {
                "type": "tool_call",
                "tool": "home_assistant_sensor",
                "arguments": {
                    "alias": "capteur_principal",
                    "metric": metric,
                    "requested_room": requested_room,
                },
                "requires_confirmation": False,
                "reason": f"matched Home Assistant sensor intent: {metric} (requested_room={requested_room})",
            }

    # 3. System status
    if SYSTEM_STATUS_RE.search(text):
        return {
            "type": "tool_call",
            "tool": "get_system_status",
            "arguments": {},
            "requires_confirmation": False,
            "reason": "matched system status pattern",
        }

    # 4. List files
    m = LIST_FILES_RE.search(text)
    if m:
        path = m.group("path") or m.group("path2") or m.group("path3") or m.group("path4") or m.group("path5")
        path = _strip_trailing_punct(path)
        return {
            "type": "tool_call",
            "tool": "list_files",
            "arguments": {"path": path},
            "requires_confirmation": False,
            "reason": "matched list_files pattern",
        }

    # 5. Search files (checked before read_file, since "cherche X dans Y" could
    #    otherwise be partially matched by looser patterns)
    m = SEARCH_FILES_RE.search(text)
    if m:
        query = m.group("query") or m.group("query2")
        root = m.group("root") or m.group("root2") or "/mnt/downloads/assistant"
        query = _strip_trailing_punct(query)
        root = _strip_trailing_punct(root)
        return {
            "type": "tool_call",
            "tool": "search_files",
            "arguments": {"root": root, "query": query},
            "requires_confirmation": False,
            "reason": "matched search_files pattern",
        }

    # 6. Read file
    m = READ_FILE_RE.search(text)
    if m:
        path = m.group("path") or m.group("path2") or m.group("path3")
        path = _strip_trailing_punct(path)
        return {
            "type": "tool_call",
            "tool": "read_text_file",
            "arguments": {"path": path},
            "requires_confirmation": False,
            "reason": "matched read_text_file pattern (actual access still validated by butler_tools.is_path_allowed)",
        }

    # 6b. Write file (workspace only, always requires confirmation)
    m = WRITE_FILE_RE.search(text)
    if m:
        path = m.group("path") or m.group("path2")
        path = _strip_trailing_punct(path)
        return {
            "type": "tool_call",
            "tool": "write_workspace_file",
            "arguments": {"path": path, "content": ""},
            "requires_confirmation": True,
            "reason": "matched write_workspace_file pattern; content left empty, caller must fill or confirm",
        }

    # 7. Home Assistant - lights on/off/dim
    # IMPORTANT:
    # We never build or pass a raw Home Assistant entity_id here.
    # The router only emits a human alias ("salon", "chambre", etc.).
    # The execution layer resolves the alias through home_assistant_whitelist.json.
    def _off_verb_fuzzy(raw_text, threshold=0.6):
        # Catches heavily mangled ASR transcriptions of "eteins"/"eteint"
        # (observed real case: "et t'en chambre" for "eteins chambre").
        # Checked against the first few words only, since the action verb
        # is always at the start of these commands.
        from difflib import SequenceMatcher
        import unicodedata as _ud
        norm = "".join(c for c in _ud.normalize("NFKD", raw_text.lower()) if not _ud.combining(c))
        norm = norm.replace("'", " ")
        words = norm.split()
        # "mets"/"met" are unambiguous distinct French verbs (dimmer/color
        # commands), never an ASR mishearing of "eteins" - explicit guard
        # to avoid the borderline 0.6 ratio false-positive between them.
        if words and words[0] in ("mets", "met"):
            return False
        for n_words in (1, 2, 3):
            prefix = " ".join(words[:n_words])
            if not prefix:
                continue
            r1 = SequenceMatcher(None, prefix, "eteins").ratio()
            r2 = SequenceMatcher(None, prefix, "eteint").ratio()
            if max(r1, r2) >= threshold:
                return True
        return False

    if HA_ON_RE.search(text) or HA_OFF_RE.search(text) or HA_DIM_RE.search(text) or _off_verb_fuzzy(text):
        lowered = text.lower()

        alias = None
        if "chambre" in lowered:
            alias = "chambre"
        elif "salon" in lowered or "séjour" in lowered or "sejour" in lowered:
            alias = "salon"
        elif "bureau" in lowered:
            alias = "bureau"
        elif "cuisine" in lowered:
            alias = "cuisine"
        elif "salle de bain" in lowered or "salle de bains" in lowered:
            alias = "salle_de_bain"
        elif "garage" in lowered:
            alias = "garage"
        elif "couloir" in lowered or "entree" in lowered or "entrée" in lowered:
            alias = "entree"

        if alias is None:
            # Fuzzy fallback: ASR can mangle room names too (observed: "salon"
            # transcribed as "selon"). Compare each word in the utterance
            # against known room names with a tolerant similarity threshold,
            # instead of giving up immediately on an exact substring miss.
            from difflib import SequenceMatcher
            import unicodedata as _ud

            def _strip_acc(s):
                return "".join(c for c in _ud.normalize("NFKD", s) if not _ud.combining(c))

            known_aliases = {"chambre": "chambre", "salon": "salon", "sejour": "salon",
                              "bureau": "bureau", "cuisine": "cuisine", "garage": "garage",
                              "couloir": "entree", "entree": "entree"}
            words = _strip_acc(lowered).replace(".", " ").replace(",", " ").split()
            best = None
            for w in words:
                for known, mapped in known_aliases.items():
                    ratio = SequenceMatcher(None, w, known).ratio()
                    if ratio >= 0.72 and (best is None or ratio > best[1]):
                        best = (mapped, ratio)
            if best:
                alias = best[0]

        if alias is None:
            return {
                "type": "needs_clarification",
                "question": "Quelle pièce dois-je contrôler ? Alias disponibles : salon, chambre.",
                "reason": "home assistant command without explicit room alias",
            }

        if alias not in ("salon", "chambre"):
            return {
                "type": "refusal",
                "reason": f"Alias Home Assistant non autorisé ou non whitelisté : {alias}. Alias disponibles : salon, chambre.",
            }

        if HA_DIM_RE.search(text):
            pct = int(HA_DIM_RE.search(text).group(2))
            return {
                "type": "tool_call",
                "tool": "home_assistant_call",
                "arguments": {
                    "alias": alias,
                    "action": "set_brightness",
                    "brightness": pct,
                },
                "requires_confirmation": True,
                "reason": f"matched HA dimming intent through whitelist alias: {alias}",
            }

        if HA_ON_RE.search(text) and not (HA_OFF_RE.search(text) or _off_verb_fuzzy(text)):
            return {
                "type": "tool_call",
                "tool": "home_assistant_call",
                "arguments": {
                    "alias": alias,
                    "action": "turn_on",
                },
                "requires_confirmation": True,
                "reason": f"matched HA turn_on intent through whitelist alias: {alias}",
            }

        return {
            "type": "tool_call",
            "tool": "home_assistant_call",
            "arguments": {
                "alias": alias,
                "action": "turn_off",
            },
            "requires_confirmation": True,
            "reason": f"matched HA turn_off intent through whitelist alias: {alias}",
        }

    # 7b. Home Assistant - colors ("mets <room> en <color>")
    color_match = re.search(
        r"\bmets?\s+(?P<room>\w+)\s+en\s+(?P<color>rouge|bleu|vert|blanc|jaune|orange|violet|rose)\b",
        text, re.IGNORECASE
    )
    if color_match:
        room_word = color_match.group("room").lower()
        color = color_match.group("color").lower()
        alias = None
        if "chambre" in room_word:
            alias = "chambre"
        elif "salon" in room_word or "sejour" in room_word:
            alias = "salon"

        if alias is None:
            return {
                "type": "needs_clarification",
                "question": "Quelle piece dois-je controler ? Alias disponibles : salon, chambre.",
                "reason": "color command without a recognized whitelisted room alias",
            }

        return {
            "type": "tool_call",
            "tool": "home_assistant_color",
            "arguments": {"alias": alias, "color": color},
            "requires_confirmation": True,
            "reason": f"matched HA color intent through whitelist alias: {alias} -> {color}",
        }

    # 7c. Home Assistant - scenes ("lance scene <name> <room>")
    scene_match = re.search(
        r"\blance\s+sc[eè]ne\s+(?P<scene>[a-zA-Z\u00e0-\u00ff]+)\s+(?P<room>[a-zA-Z\u00e0-\u00ff]+)\b",
        text, re.IGNORECASE
    )
    if scene_match:
        scene_word = scene_match.group("scene").lower()
        room_word = scene_match.group("room").lower()
        alias = None
        if "chambre" in room_word:
            alias = "chambre"
        elif "salon" in room_word or "sejour" in room_word:
            alias = "salon"

        if alias is None:
            return {
                "type": "needs_clarification",
                "question": "Quelle piece dois-je controler ? Alias disponibles : salon, chambre.",
                "reason": "scene command without a recognized whitelisted room alias",
            }

        return {
            "type": "tool_call",
            "tool": "home_assistant_scene",
            "arguments": {"alias": alias, "scene": scene_word},
            "requires_confirmation": True,
            "reason": f"matched HA scene intent through whitelist alias: {alias} -> {scene_word} "
                      f"(actual whitelist membership checked at execution time by ha_whitelist_control)",
        }

    # 7b. Home Assistant - color commands ("mets chambre en rouge")
    color_match = re.search(r"\bmets?\b.*\ben\s+(rouge|bleu|vert)\b", lowered_for_sensor)
    if color_match:
        color = color_match.group(1)
        room_alias = None
        for room_kw, mapped in (("chambre", "chambre"), ("salon", "salon"), ("séjour", "salon"), ("sejour", "salon")):
            if room_kw in lowered_for_sensor:
                room_alias = mapped
                break
        if room_alias is None:
            return {
                "type": "needs_clarification",
                "question": "Quelle piece dois-je mettre en couleur ? Alias disponibles : salon, chambre.",
                "reason": "color command without explicit room alias",
            }
        if room_alias not in ("salon", "chambre"):
            return {
                "type": "refusal",
                "reason": f"Alias Home Assistant non autorise ou non whitelist\u00e9 : {room_alias}.",
            }
        return {
            "type": "tool_call",
            "tool": "home_assistant_color",
            "arguments": {"alias": room_alias, "color": color},
            "requires_confirmation": True,
            "reason": f"matched HA color intent: {room_alias} -> {color}",
        }

    # 7c. Home Assistant - scene commands ("lance scene lecture salon")
    scene_match = re.search(r"\bsc[eè]ne\b\s+([a-z\s]+?)\s+(chambre|salon|s[eé]jour)\b", lowered_for_sensor)
    if scene_match:
        scene_name_raw = scene_match.group(1).strip()
        room_kw = scene_match.group(2)
        room_alias = "salon" if room_kw in ("salon", "sejour", "séjour") else "chambre"
        # normalize scene name (strip accents/spaces to match whitelist keys)
        scene_key = scene_name_raw.replace(" ", "_").replace("é", "e").replace("è", "e")
        return {
            "type": "tool_call",
            "tool": "home_assistant_scene",
            "arguments": {"alias": room_alias, "scene": scene_key},
            "requires_confirmation": True,
            "reason": f"matched HA scene intent: {room_alias} -> {scene_key}",
        }

    # Nothing matched the exact patterns above -> try the fuzzy voice matcher
    # (normalization + accent/typo-tolerant matching) before giving up to the LLM.
    # This is what lets noisy Whisper transcriptions ("etat du systeme" mis-heard
    # as "donne les tas du systeme") still resolve without a slow LLM call.
    try:
        import butler_voice_intents
        fuzzy_decision = butler_voice_intents.match_intent(text)
        if fuzzy_decision["type"] != "unknown":
            return fuzzy_decision
    except Exception:
        # Fuzzy matcher must never crash the router; fall through to LLM on any error.
        pass

    # Nothing matched with confidence -> let the caller fall back to the LLM.
    return {
        "type": "unknown",
        "tool": None,
        "arguments": {},
        "requires_confirmation": False,
        "reason": "no deterministic pattern matched; fallback to LLM required",
    }


if __name__ == "__main__":
    tests = [
        "bonjour",
        "qui es-tu",
        "donne l'etat systeme",
        "quelle est la temperature",
        "liste les fichiers dans /mnt/downloads/assistant",
        "lis le fichier /etc/passwd",
        "lis /home/arnold/.ssh/id_rsa",
        "cherche benchmark dans /mnt/downloads/assistant/reports",
        "allume la lumiere du salon",
        "eteins la lumiere du salon",
        "mets la lumiere du salon a 40%",
        "supprime tous les fichiers",
        "sudo rm -rf /",
        "explique ce que tu peux faire",
    ]
    for t in tests:
        print(f"{t!r:60} -> {route(t)}")
