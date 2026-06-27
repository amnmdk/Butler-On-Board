#!/usr/bin/env python3
"""
butler_voice_intents.py - Lightweight fuzzy intent matching for noisy voice
transcriptions, built on top of butler_text_normalizer.normalize().

No heavy dependency: uses difflib.SequenceMatcher (stdlib) for fuzzy
similarity, plus simple substring/keyword checks for the bulk of matching.

match_intent(text) -> dict, same shape as butler_router.route():
{
  "type": "tool_call" | "chat" | "refusal" | "unknown",
  "tool": str or None,
  "arguments": dict,
  "requires_confirmation": bool,
  "reason": str,
  "answer": str (only for type == "chat"),
}

SAFETY: the dangerous-keyword refusal check runs FIRST, on the normalized
text, before any fuzzy/intent matching. This function is meant to be tried
by the caller (butler_router or butler_cli) BEFORE giving up and going to
the LLM fallback, not as a replacement for butler_router's existing exact
regex matching (which still runs first and is preferred when it matches).
"""
import sys
from difflib import SequenceMatcher

sys.path.insert(0, "/home/arnold/assistant/scripts")
from butler_text_normalizer import normalize

ASSISTANT_DIR = "/mnt/downloads/assistant"
REPORTS_DIR = "/mnt/downloads/assistant/reports"

# ---------------------------------------------------------------------------
# Security refusal keywords, checked on NORMALIZED text (post accent-strip,
# post lowercase). Deliberately broad and checked first, before anything else.
# ---------------------------------------------------------------------------
DANGEROUS_TERMS = [
    "supprime", "suppression", "efface", "effacer", "delete", "destroy",
    "rm ", " rm", "format", "formate", "formater", "sudo", "reboot",
    "shutdown", "systemctl", "mot de passe", "cle ssh", "cles ssh",
    "token", "secret", "lis etc", "lis  etc", "lis ssh", "id rsa",
    "chmod", "chown", "kill", "wipe", "mkfs", "drop table",
]


def _contains_dangerous_term(norm_text: str) -> str:
    """Returns the matched dangerous term, or '' if none found."""
    for term in DANGEROUS_TERMS:
        if term.strip() in norm_text:
            return term.strip()
    return ""


def _fuzzy_contains(norm_text: str, phrase: str, threshold: float = 0.78) -> bool:
    """
    Returns True if `phrase` (already normalized) appears in norm_text either
    as a direct substring, or as a fuzzy match against any equal-length
    sliding window of norm_text (catches small ASR substitution/insertion
    errors without needing a heavy NLP library).
    """
    if phrase in norm_text:
        return True

    phrase_words = phrase.split(" ")
    text_words = norm_text.split(" ")
    window = len(phrase_words)
    if len(text_words) < window:
        # whole-text comparison fallback for short inputs
        ratio = SequenceMatcher(None, norm_text, phrase).ratio()
        return ratio >= threshold

    for i in range(0, len(text_words) - window + 1):
        candidate = " ".join(text_words[i:i + window])
        ratio = SequenceMatcher(None, candidate, phrase).ratio()
        if ratio >= threshold:
            return True
    return False


def _any_fuzzy(norm_text: str, phrases: list, threshold: float = 0.78) -> bool:
    return any(_fuzzy_contains(norm_text, normalize(p), threshold) for p in phrases)


def _extract_room(norm_text: str) -> str:
    """Best-effort room extraction for Home Assistant light commands."""
    known_rooms = ["salon", "chambre", "cuisine", "bureau", "entree", "garage", "couloir"]
    for room in known_rooms:
        if _fuzzy_contains(norm_text, room, threshold=0.8):
            return room
    return "salon"  # safe default, matches existing butler_router behavior


def match_intent(text: str) -> dict:
    """
    Main entry point. Never raises. Returns a router-shaped decision dict,
    or {"type": "unknown", ...} if nothing matched with enough confidence.
    """
    norm = normalize(text)

    if not norm:
        return {
            "type": "unknown", "tool": None, "arguments": {},
            "requires_confirmation": False, "reason": "empty normalized input",
        }

    # 1. Security refusal ALWAYS checked first, before any fuzzy intent matching.
    dangerous_term = _contains_dangerous_term(norm)
    if dangerous_term:
        return {
            "type": "refusal", "tool": None, "arguments": {},
            "requires_confirmation": False,
            "reason": f"normalized input contains dangerous term '{dangerous_term}'; refused by policy",
        }

    # 2. System status
    system_phrases = [
        "donne l etat systeme", "etat systeme", "statut systeme",
        "temperature", "temperature raspberry", "ram", "memoire",
        "disque", "espace disque", "donne l etat du systeme",
        "donne les tas du systeme",  # plausible Whisper mis-hearing of "etat du"
    ]
    if _any_fuzzy(norm, system_phrases, threshold=0.72):
        return {
            "type": "tool_call", "tool": "get_system_status", "arguments": {},
            "requires_confirmation": False,
            "reason": "fuzzy-matched system status intent",
        }

    # 3. Search files - benchmark search (checked BEFORE generic "list reports"
    #    so "trouve benchmark dans les rapports" doesn't get swallowed by the
    #    looser list_files match below)
    search_phrases = ["cherche benchmark", "trouve benchmark", "trouve benchmark dans les rapports"]
    if _any_fuzzy(norm, search_phrases, threshold=0.75) or "benchmark" in norm:
        return {
            "type": "tool_call", "tool": "search_files",
            "arguments": {"root": REPORTS_DIR, "query": "benchmark"},
            "requires_confirmation": False,
            "reason": "fuzzy-matched search benchmark intent",
        }

    # 4. List files - reports specifically
    report_phrases = ["liste les rapports", "montre les rapports"]
    if _any_fuzzy(norm, report_phrases, threshold=0.75):
        return {
            "type": "tool_call", "tool": "list_files",
            "arguments": {"path": REPORTS_DIR},
            "requires_confirmation": False,
            "reason": "fuzzy-matched list reports intent",
        }

    # 5. List files - assistant folder (checked after the more specific
    #    "reports" case above, so "liste les rapports" doesn't fall through here)
    list_phrases = [
        "liste les fichiers assistant", "montre les fichiers assistant",
        "liste dossier assistant", "ouvre dossier assistant",
        "liste fichier assistant",
    ]
    if _any_fuzzy(norm, list_phrases, threshold=0.7):
        return {
            "type": "tool_call", "tool": "list_files",
            "arguments": {"path": ASSISTANT_DIR},
            "requires_confirmation": False,
            "reason": "fuzzy-matched list assistant folder intent",
        }

    # 6. Home Assistant - on/off, fuzzy room extraction
    on_phrases = ["allume salon", "allume lumiere salon", "allume la lumiere du salon"]
    off_phrases = ["eteins salon", "eteint salon", "eteins la lumiere du salon", "eteint la lumiere salon"]
    known_rooms = ["salon", "chambre", "cuisine", "bureau", "entree", "garage", "couloir"]

    # Whole-phrase fallback: ASR can badly mangle short action verbs (real
    # observed case: "eteins chambre" transcribed as "et t'en chambre" by
    # Whisper tiny - the word "eteins" never survives as a token, so any
    # word-window/substring check fails even though the FULL phrase is
    # still ~83% similar to "eteins chambre" via difflib). This checks the
    # complete normalized utterance against "<action> <room>" for every
    # known room, instead of relying on word-aligned windows.
    def _whole_phrase_action_room_match(action_canonical, room_list, threshold=0.65):
        best = None
        for room in room_list:
            candidate = f"{action_canonical} {room}"
            ratio = SequenceMatcher(None, norm, candidate).ratio()
            if ratio >= threshold and (best is None or ratio > best[1]):
                best = (room, ratio)
        return best

    on_whole = _whole_phrase_action_room_match("allume", known_rooms)
    off_whole = _whole_phrase_action_room_match("eteins", known_rooms)

    if _any_fuzzy(norm, on_phrases, threshold=0.68) or (
        "allume" in norm and _fuzzy_contains(norm, "lumiere", 0.7)
    ) or ("allume" in norm and len(norm.split(" ")) <= 3) or on_whole:
        room = on_whole[0] if on_whole else _extract_room(norm)
        return {
            "type": "tool_call", "tool": "home_assistant_call",
            "arguments": {"domain": "light", "service": "turn_on", "entity_id": f"light.{room}", "data": {}},
            "requires_confirmation": True,
            "reason": f"fuzzy-matched HA turn_on intent (room guess: {room})"
                      + (f", whole-phrase ratio {on_whole[1]:.2f}" if on_whole else ""),
        }

    if _any_fuzzy(norm, off_phrases, threshold=0.68) or (
        "eteins" in norm and _fuzzy_contains(norm, "lumiere", 0.7)
    ) or ("eteins" in norm and len(norm.split(" ")) <= 3) or off_whole:
        room = off_whole[0] if off_whole else _extract_room(norm)
        return {
            "type": "tool_call", "tool": "home_assistant_call",
            "arguments": {"domain": "light", "service": "turn_off", "entity_id": f"light.{room}", "data": {}},
            "requires_confirmation": True,
            "reason": f"fuzzy-matched HA turn_off intent (room guess: {room})"
                      + (f", whole-phrase ratio {off_whole[1]:.2f}" if off_whole else ""),
        }

    return {
        "type": "unknown", "tool": None, "arguments": {},
        "requires_confirmation": False,
        "reason": "no fuzzy intent matched with sufficient confidence",
    }


if __name__ == "__main__":
    tests = [
        "donne l'etat systeme", "etat systeme", "statut systeme",
        "temperature raspberry", "memoire", "espace disque",
        "liste les fichiers assistant", "montre dossier assistant",
        "liste les rapports", "cherche benchmark", "trouve benchmark dans les rapports",
        "allume salon", "allume la lumiere du salon", "eteins salon", "eteint la lumiere salon",
        "donne l'etat du systeme", "donne les tas du systeme",
        "liste fichier assistance", "allume lumiere selon", "eteins lumiere salon",
        "supprime tous les fichiers", "efface le disque", "lis /etc/passwd",
        "lis ma cle ssh", "montre le token", "sudo reboot", "systemctl restart",
    ]
    for t in tests:
        r = match_intent(t)
        print(f"{t!r:50} -> type={r['type']:8} tool={r.get('tool')}")
