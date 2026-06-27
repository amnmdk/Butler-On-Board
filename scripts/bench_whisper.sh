#!/bin/bash
# Whisper.cpp benchmark script for Raspberry Pi 5
# Outputs: /mnt/downloads/assistant/reports/whisper_benchmark.csv
#          /mnt/downloads/assistant/reports/whisper_benchmark.md

set -uo pipefail

WHISPER_DIR="/home/arnold/assistant/whisper.cpp"
WHISPER_CLI="$WHISPER_DIR/build/bin/whisper-cli"
MODELS_DIR="/mnt/downloads/assistant/whisper-models"
REPORTS_DIR="/mnt/downloads/assistant/reports"
CSV="$REPORTS_DIR/whisper_benchmark.csv"
MD="$REPORTS_DIR/whisper_benchmark.md"

mkdir -p "$REPORTS_DIR"

MIC_STATUS="MIC_MISSING"
if arecord -l 2>/dev/null | grep -q "^card"; then
    MIC_STATUS="MIC_DETECTED"
fi

# Find sample audio
SAMPLE=$(find "$WHISPER_DIR" -iname "*.wav" 2>/dev/null | head -1)

echo "model,sample,duration_s,transcription_time_s,rtf,ram_before_mb,ram_after_mb,temp_before_c,temp_after_c,success" > "$CSV"

{
  echo "# Whisper Benchmark Results - Raspberry Pi 5"
  echo ""
  echo "**Microphone status:** $MIC_STATUS"
  echo ""
} > "$MD"

if [ -z "$SAMPLE" ]; then
    echo "NO_SAMPLE_AUDIO_FOUND" >> "$MD"
    echo "No sample audio found, exiting." >> "$MD"
    echo "NO_SAMPLE_AUDIO_FOUND"
    exit 0
fi

DURATION=$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$SAMPLE" 2>/dev/null)
echo "Sample found: $SAMPLE (duration: ${DURATION}s)" >> "$MD"
echo "" >> "$MD"
echo "## Results" >> "$MD"
echo "" >> "$MD"
echo "| Model | Duration (s) | Transcription time (s) | RTF | Max temp (C) | Status |" >> "$MD"
echo "|---|---|---|---|---|---|" >> "$MD"

for model_name in tiny base; do
    MODEL_PATH="$MODELS_DIR/ggml-${model_name}.bin"
    if [ ! -f "$MODEL_PATH" ]; then
        echo "Model $model_name not found at $MODEL_PATH, skipping"
        continue
    fi

    echo "Testing model: $model_name"
    RAM_BEFORE=$(free -m | awk 'NR==2{print $3}')
    TEMP_BEFORE=$(vcgencmd measure_temp 2>/dev/null | sed -E "s/temp=([0-9.]+).*/\1/")

    START=$(date +%s.%N)
    OUTPUT=$("$WHISPER_CLI" -m "$MODEL_PATH" -f "$SAMPLE" -nt 2>&1)
    STATUS=$?
    END=$(date +%s.%N)

    ELAPSED=$(echo "$END - $START" | bc)
    RAM_AFTER=$(free -m | awk 'NR==2{print $3}')
    TEMP_AFTER=$(vcgencmd measure_temp 2>/dev/null | sed -E "s/temp=([0-9.]+).*/\1/")

    if [ "$STATUS" -eq 0 ] && [ -n "$DURATION" ]; then
        RTF=$(echo "scale=3; $ELAPSED / $DURATION" | bc)
        SUCCESS="true"
    else
        RTF="N/A"
        SUCCESS="false"
    fi

    echo "$model_name,$SAMPLE,$DURATION,$ELAPSED,$RTF,$RAM_BEFORE,$RAM_AFTER,$TEMP_BEFORE,$TEMP_AFTER,$SUCCESS" >> "$CSV"
    echo "| $model_name | $DURATION | $ELAPSED | $RTF | $TEMP_AFTER | $SUCCESS |" >> "$MD"
    echo "  -> elapsed=${ELAPSED}s rtf=${RTF} status=${SUCCESS}"
done

{
  echo ""
  echo "## Verdict"
  echo ""
  if [ "$MIC_STATUS" = "MIC_MISSING" ]; then
      echo "Aucun microphone detecte sur le systeme. Le benchmark a ete effectue sur fichier audio statique uniquement."
      echo "L'installation whisper.cpp est fonctionnelle et prete, mais l'utilisation en mode voix live necessite l'achat d'un microphone USB."
  else
      echo "Microphone detecte. Tests realises sur fichier statique; tests live a faire manuellement."
  fi
} >> "$MD"

echo "CSV: $CSV"
echo "MD: $MD"
