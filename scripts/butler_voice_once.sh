#!/bin/bash
# butler_voice_once.sh - Push-to-talk voice wrapper for the butler agent.
#
# 1. Records N seconds of audio from the microphone (or uses --input-file
#    for testing without a mic).
# 2. Transcribes with whisper.cpp (tiny or base).
# 3. Sends the transcription to butler_cli.py --once.
# 4. Prints transcription + butler response + timing.
#
# Usage:
#   bash butler_voice_once.sh --duration 5 --model tiny --lang fr
#   bash butler_voice_once.sh --duration 5 --model base --lang fr --device hw:1,0
#   bash butler_voice_once.sh --input-file /path/to/sample.wav --model tiny --lang fr
#
set -uo pipefail

WHISPER_CLI="/home/arnold/assistant/whisper.cpp/build/bin/whisper-cli"
WHISPER_MODELS_DIR="/mnt/downloads/assistant/whisper-models"
BUTLER_CLI="/home/arnold/assistant/scripts/butler_cli.py"
AUDIO_DIR="/mnt/downloads/assistant/audio-tests"
LOG_FILE="/mnt/downloads/assistant/logs/butler_voice.log"

DURATION=5
MODEL="tiny"
LANG="fr"
DEVICE=""
INPUT_FILE=""
YES_RECORD=""
ALLOW_LLM_FALLBACK=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --duration) DURATION="$2"; shift 2 ;;
        --model) MODEL="$2"; shift 2 ;;
        --lang) LANG="$2"; shift 2 ;;
        --device) DEVICE="$2"; shift 2 ;;
        --input-file) INPUT_FILE="$2"; shift 2 ;;
        --yes-record) YES_RECORD="1"; shift ;;
        --allow-llm-fallback) ALLOW_LLM_FALLBACK="1"; shift ;;
        *) echo "Unknown argument: $1"; exit 1 ;;
    esac
done

# Voice mode ALWAYS uses --no-llm-fallback by default: a slow 40-85s Ollama
# call defeats the purpose of a push-to-talk voice assistant. Pass
# --allow-llm-fallback explicitly to opt back into the LLM for one run.
BUTLER_FALLBACK_FLAG="--no-llm-fallback"
if [ -n "$ALLOW_LLM_FALLBACK" ]; then
    BUTLER_FALLBACK_FLAG="--allow-llm-fallback"
fi

MODEL_PATH="$WHISPER_MODELS_DIR/ggml-${MODEL}.bin"
if [ ! -f "$MODEL_PATH" ]; then
    echo "ERROR: model file not found: $MODEL_PATH"
    exit 1
fi

mkdir -p "$AUDIO_DIR" "$(dirname "$LOG_FILE")"

log() {
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] $1" >> "$LOG_FILE"
}

TOTAL_START=$(date +%s.%N)

# --- Step 1: get audio (record or use provided file) ---
if [ -n "$INPUT_FILE" ]; then
    if [ ! -f "$INPUT_FILE" ]; then
        echo "ERROR: input file not found: $INPUT_FILE"
        exit 1
    fi
    AUDIO_FILE="$INPUT_FILE"
    log "Using provided input file: $AUDIO_FILE"
else
    # Check microphone availability before attempting to record
    if ! arecord -l 2>/dev/null | grep -q "^card"; then
        echo "ERROR: no microphone detected (arecord -l shows no capture device)."
        echo "Use --input-file <path.wav> to test the pipeline without a mic."
        log "ABORT: no microphone detected"
        exit 1
    fi

    if [ -z "$YES_RECORD" ]; then
        read -p "Confirmer l'enregistrement de ${DURATION}s ? (o/n) " CONFIRM
        if [[ ! "$CONFIRM" =~ ^[oOyY] ]]; then
            echo "Enregistrement annule."
            exit 0
        fi
    fi

    AUDIO_FILE="$AUDIO_DIR/voice_$(date +%Y%m%d_%H%M%S).wav"
    REC_ARGS=(-f S16_LE -r 16000 -c 1 -d "$DURATION")
    if [ -n "$DEVICE" ]; then
        REC_ARGS=(-D "$DEVICE" "${REC_ARGS[@]}")
    fi

    echo "Enregistrement de ${DURATION}s en cours..."
    arecord "${REC_ARGS[@]}" "$AUDIO_FILE" 2>>"$LOG_FILE"
    if [ $? -ne 0 ]; then
        echo "ERROR: recording failed, see $LOG_FILE"
        log "ABORT: arecord failed"
        exit 1
    fi
    log "Recorded $DURATION s to $AUDIO_FILE"
fi

# --- Step 2: transcribe with whisper.cpp ---
TRANSCRIBE_START=$(date +%s.%N)
WHISPER_OUTPUT=$("$WHISPER_CLI" -m "$MODEL_PATH" -f "$AUDIO_FILE" -l "$LANG" -nt 2>&1)
TRANSCRIBE_STATUS=$?
TRANSCRIBE_END=$(date +%s.%N)
TRANSCRIBE_TIME=$(echo "$TRANSCRIBE_END - $TRANSCRIBE_START" | bc)

if [ $TRANSCRIBE_STATUS -ne 0 ]; then
    echo "ERROR: whisper-cli failed"
    echo "$WHISPER_OUTPUT"
    log "ABORT: whisper-cli failed: $WHISPER_OUTPUT"
    exit 1
fi

# Extract clean transcription text: whisper-cli -nt prints just the text lines
# (no timestamps), but may include blank lines / leading-trailing whitespace.
TRANSCRIPTION=$(echo "$WHISPER_OUTPUT" | grep -v '^whisper_\|^main:\|^system_info:\|^read_audio_data:\|^$' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//' | tr '\n' ' ' | sed 's/[[:space:]]*$//')

if [ -z "$TRANSCRIPTION" ]; then
    echo "ERROR: empty transcription, nothing to send to butler"
    log "ABORT: empty transcription from $AUDIO_FILE"
    exit 1
fi

echo "Transcription: $TRANSCRIPTION"
log "Transcription ($MODEL): $TRANSCRIPTION"

# --- Step 3: send to butler_cli.py ---
BUTLER_START=$(date +%s.%N)
BUTLER_OUTPUT=$(python3 "$BUTLER_CLI" $BUTLER_FALLBACK_FLAG --once "$TRANSCRIPTION" 2>&1)
BUTLER_END=$(date +%s.%N)
BUTLER_TIME=$(echo "$BUTLER_END - $BUTLER_START" | bc)

echo "$BUTLER_OUTPUT"
log "Butler response: $BUTLER_OUTPUT"

TOTAL_END=$(date +%s.%N)
TOTAL_TIME=$(echo "$TOTAL_END - $TOTAL_START" | bc)

echo ""
echo "--- Timing ---"
echo "Transcription ($MODEL): ${TRANSCRIBE_TIME}s"
echo "Butler processing: ${BUTLER_TIME}s"
echo "Total: ${TOTAL_TIME}s"
log "Timing: transcribe=${TRANSCRIBE_TIME}s butler=${BUTLER_TIME}s total=${TOTAL_TIME}s"
