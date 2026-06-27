#!/usr/bin/env python3
"""
butler_text_normalizer.py - Text normalization for noisy voice transcriptions.

Goal: make common Whisper transcription variants converge to a canonical form
BEFORE matching against intents, so small ASR errors (missing accents, wrong
spacing, common substitutions) don't cause a fallback to the slow LLM.

IMPORTANT SAFETY NOTE: normalization here is intentionally conservative. It
only fixes spelling/accent/spacing variants of known SAFE words. It must
NEVER transform a dangerous word into a safe one, nor a safe word into
something that could mask a dangerous intent. Danger-keyword matching always
runs on the normalized text too, so any normalization that accidentally
introduces or preserves a dangerous keyword still gets caught downstream.
"""
import re
import unicodedata


def strip_accents(text: str) -> str:
    """Remove diacritics (é -> e, è -> e, etc.) via Unicode NFD decomposition."""
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(c for c in nfkd if not unicodedata.combining(c))


def remove_punctuation(text: str) -> str:
    """Replace punctuation with spaces (not empty string, to avoid merging words)."""
    return re.sub(r"[^\w\s]", " ", text, flags=re.UNICODE)


def collapse_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


# Known frequent ASR variants -> canonical form. Applied AFTER accent stripping
# and lowercasing, so keys here must already be unaccented lowercase.
# Conservative: only spelling/phonetic variants of the SAME word, never a
# semantic substitution that could change meaning (e.g. never map "garde" to
# "supprime" or anything that could weaken a refusal).
VARIANT_MAP = {
    # etat / systeme
    "etat": "etat",
    "systeme": "systeme",
    "systemes": "systeme",
    # raspberry typos
    "raspbery": "raspberry",
    "rasberry": "raspberry",
    "raspeberry": "raspberry",
    "raspberrypi": "raspberry pi",
    # lumiere
    "lumiere": "lumiere",
    "lumieres": "lumiere",
    # eteins / eteint variants
    "eteint": "eteins",
    "eteindre": "eteins",
    "etein": "eteins",
    # allume variants
    "alume": "allume",
    "alumes": "allume",
    "allumes": "allume",
    "allumer": "allume",
    # fichier(s)
    "fichiers": "fichier",
    # assistant / assistance (only relevant in folder/file context, mapped
    # back to "assistant" since that's the actual directory name)
    "assistance": "assistant",
    # temperature typos
    "temperatur": "temperature",
    "temperature": "temperature",
    # memoire / ram synonyms left as-is, handled by intent matcher directly
}


def apply_variant_map(text: str) -> str:
    """Apply word-by-word variant substitution. Operates on already
    normalized (lowercase, no accents) whitespace-tokenized text."""
    words = text.split(" ")
    fixed = [VARIANT_MAP.get(w, w) for w in words]
    return " ".join(fixed)


def normalize(text: str) -> str:
    """
    Full normalization pipeline:
      1. lowercase
      2. strip accents
      3. remove punctuation (replaced by space)
      4. collapse multiple spaces
      5. apply known variant substitutions (word-level, conservative)

    Returns the normalized string. Never raises; returns "" on falsy input.
    """
    if not text:
        return ""
    t = text.lower()
    t = strip_accents(t)
    t = remove_punctuation(t)
    t = collapse_whitespace(t)
    t = apply_variant_map(t)
    t = collapse_whitespace(t)
    return t


if __name__ == "__main__":
    tests = [
        "Donne l'État Système !",
        "etat systeme",
        "Température raspbery",
        "Allume la Lumière du Salon",
        "alume lumiere selon",
        "éteins la lumière du salon",
        "eteint lumiere salon",
        "liste fichier assistance",
        "supprime tous les fichiers",  # must remain detectable as dangerous after normalization
        "SUDO REBOOT",
    ]
    for t in tests:
        print(f"{t!r:45} -> {normalize(t)!r}")
