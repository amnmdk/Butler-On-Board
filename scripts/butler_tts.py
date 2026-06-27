#!/usr/bin/env python3
"""
butler_tts.py - Local text-to-speech for Butler Pi.

Tries Piper TTS first (higher quality), falls back to espeak-ng.
Reads engine config from /home/arnold/assistant/config/tts_config.json.

CLI:
  python3 butler_tts.py --text "Bonjour, je suis Butler." --out /tmp/out.wav
  python3 butler_tts.py --text "..." --voice fr --out /tmp/out.wav

Stdout: JSON result (ok/error, engine, elapsed_s, output_file).
"""
import argparse
import json
import os
import subprocess
import sys
import time
import unicodedata
import re

CONFIG_PATH = "/home/arnold/assistant/config/tts_config.json"
PIPER_BIN   = "/home/arnold/assistant/tts/piper"   # if installed manually later
PIPER_MODEL_FR = "/home/arnold/assistant/tts/models/fr_FR-upmc-medium.onnx"

DEFAULT_CONFIG = {
    "enabled_by_default": False,
    "default_engine": "auto",
    "default_voice": "fr",
    "max_chars": 500,
    "output_dir": "/mnt/downloads/assistant/tmp/tts",
    "espeak_voice": "fr-fr",
    "espeak_speed": 145,
    "espeak_amplitude": 120,
    "espeak_pitch": 50,
}


def load_config():
    try:
        with open(CONFIG_PATH) as f:
            cfg = json.load(f)
        # Merge with defaults so missing keys are filled in
        merged = dict(DEFAULT_CONFIG)
        merged.update(cfg)
        return merged
    except Exception:
        return dict(DEFAULT_CONFIG)


def strip_markdown_for_tts(text: str) -> str:
    """
    Clean up Butler output before sending to TTS:
    - Remove JSON formatting, brackets, key names
    - Keep just the meaningful sentence if it starts with Butler [...]:
    - Remove excessive punctuation/symbols
    """
    # Remove "Butler [chat]: " prefix
    text = re.sub(r'^Butler\s*\[[^\]]+\]:\s*', '', text.strip())
    # Remove JSON-looking tool_call outputs (multi-line with braces)
    if text.startswith('{') or text.startswith('['):
        # Extract any "message" or "value" field for better TTS
        try:
            data = json.loads(text)
            for key in ('message', 'value', 'answer', 'reason', 'error'):
                if key in data and isinstance(data[key], str) and data[key]:
                    return data[key]
        except Exception:
            pass
        return ""
    # Remove markdown bold/italic
    text = re.sub(r'\*+([^*]+)\*+', r'\1', text)
    text = re.sub(r'_+([^_]+)_+', r'\1', text)
    # Remove backticks
    text = re.sub(r'`[^`]*`', '', text)
    # Collapse whitespace
    text = re.sub(r'\s+', ' ', text).strip()
    return text


def try_piper(text: str, out_file: str, voice: str = "fr") -> dict:
    """Attempt Piper TTS. Returns result dict or raises."""
    if not os.path.isfile(PIPER_BIN):
        raise FileNotFoundError(f"Piper not found at {PIPER_BIN}")
    model = PIPER_MODEL_FR
    if not os.path.isfile(model):
        raise FileNotFoundError(f"Piper model not found at {model}")
    start = time.monotonic()
    result = subprocess.run(
        [PIPER_BIN, "--model", model, "--output_file", out_file],
        input=text.encode("utf-8"),
        capture_output=True,
        timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"Piper failed: {result.stderr.decode()[:200]}")
    return {
        "ok": True,
        "engine": "piper",
        "voice": voice,
        "output_file": out_file,
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "text_chars": len(text),
    }


def try_espeak(text: str, out_file: str, cfg: dict) -> dict:
    """espeak-ng TTS. Always available as fallback."""
    voice = cfg.get("espeak_voice", "fr-fr")
    speed = str(max(80, min(260, int(cfg.get("espeak_speed", 145)))))
    amplitude = str(max(20, min(200, int(cfg.get("espeak_amplitude", 120)))))
    pitch = str(max(0, min(99, int(cfg.get("espeak_pitch", 50)))))
    start = time.monotonic()
    cmd = ["espeak-ng", "-v", voice, "-s", speed, "-a", amplitude, "-p", pitch, "-w", out_file, text]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0 or not os.path.isfile(out_file):
        raise RuntimeError(f"espeak-ng failed: {result.stderr[:200]}")
    return {
        "ok": True,
        "engine": "espeak-ng",
        "voice": voice,
        "speed": int(speed),
        "amplitude": int(amplitude),
        "pitch": int(pitch),
        "output_file": out_file,
        "elapsed_seconds": round(time.monotonic() - start, 3),
        "text_chars": len(text),
    }


def synthesize(text: str, out_file: str, engine: str = "auto", voice: str = "fr", overrides: dict | None = None) -> dict:
    cfg = load_config()
    if overrides:
        for key, value in overrides.items():
            if value is not None and value != "":
                cfg[key] = value
    os.makedirs(os.path.dirname(out_file), exist_ok=True)

    max_chars = cfg.get("max_chars", 500)
    text_clean = strip_markdown_for_tts(text)
    if not text_clean:
        return {"ok": False, "error": "empty text after cleaning", "engine": None}
    if len(text_clean) > max_chars:
        text_clean = text_clean[:max_chars] + "…"

    if engine in ("auto", "piper"):
        try:
            return try_piper(text_clean, out_file, voice)
        except Exception as e:
            if engine == "piper":
                return {"ok": False, "error": str(e), "engine": "piper"}
            # auto -> fallthrough to espeak

    try:
        return try_espeak(text_clean, out_file, cfg)
    except Exception as e:
        return {"ok": False, "error": str(e), "engine": "espeak-ng"}


def main():
    parser = argparse.ArgumentParser(description="Butler TTS - local speech synthesis")
    parser.add_argument("--text", required=True, help="Text to synthesize")
    parser.add_argument("--out", required=True, help="Output WAV file path")
    parser.add_argument("--voice", default="fr", help="Voice/language (fr, en, ...)")
    parser.add_argument("--engine", default="auto", choices=["auto", "piper", "espeak-ng"],
                        help="TTS engine to use")
    parser.add_argument("--espeak-voice", default=None, help="espeak-ng voice id, e.g. fr-fr, en-gb")
    parser.add_argument("--speed", type=int, default=None, help="espeak-ng speed, 80-260")
    parser.add_argument("--amplitude", type=int, default=None, help="espeak-ng amplitude, 20-200")
    parser.add_argument("--pitch", type=int, default=None, help="espeak-ng pitch, 0-99")
    args = parser.parse_args()

    overrides = {
        "espeak_voice": args.espeak_voice,
        "espeak_speed": args.speed,
        "espeak_amplitude": args.amplitude,
        "espeak_pitch": args.pitch,
    }
    result = synthesize(args.text, args.out, engine=args.engine, voice=args.voice, overrides=overrides)
    print(json.dumps(result, ensure_ascii=False))
    sys.exit(0 if result.get("ok") else 1)


if __name__ == "__main__":
    main()
