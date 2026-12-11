#!/usr/bin/env bash
# Laver skærmbilleder og video til docs/foerste-opsaetning.da.md ud fra eksempel-anlægget.
#   scripts/guide-video/make.sh            # begge dele
#   scripts/guide-video/make.sh shots      # kun PNG'er
#   scripts/guide-video/make.sh video      # kun video
# Kræver python3, node og Chrome. PLAYWRIGHT_CORE peger på playwright-core (se record.cjs).
# Video: MP4 (H.264) hvis der findes en ffmpeg med libx264, ellers WebM (VP8) med Playwrights ffmpeg.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PORT="${PORT:-8765}"
WHAT="${1:-all}"
WORK="$HERE/.work"; rm -rf "$WORK"; mkdir -p "$WORK"
trap 'if [[ -n "${PID:-}" ]]; then kill "$PID" 2>/dev/null || true; fi; rm -rf "$WORK"' EXIT

backend() {
  if [[ -n "${PID:-}" ]]; then kill "$PID" 2>/dev/null || true; fi
  python3 -I "$HERE/fake_backend.py" --port "$PORT" & PID=$!
  sleep 1
}
export BACKEND="http://127.0.0.1:$PORT"

if [[ "$WHAT" == all || "$WHAT" == shots ]]; then
  backend
  node "$HERE/record.cjs" shots
fi

if [[ "$WHAT" == all || "$WHAT" == video ]]; then
  backend
  node "$HERE/record.cjs" video "$WORK" | tee "$WORK/log"
  RAW="$(ls "$WORK"/*.webm)"
  START=2.5
  mkdir -p "$ROOT/docs/video"
  if command -v ffmpeg >/dev/null && ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264; then
    ffmpeg -y -loglevel error -ss "$START" -i "$RAW" -c:v libx264 -preset slow -crf 26 -pix_fmt yuv420p \
      -movflags +faststart -an "$ROOT/docs/video/foerste-opsaetning.mp4"
    echo "video docs/video/foerste-opsaetning.mp4"
  else
    FF="${PW_FFMPEG:-$(ls -d "$HOME"/.cache/ms-playwright/ffmpeg-*/ffmpeg-linux | head -1)}"
    "$FF" -y -loglevel error -ss "$START" -i "$RAW" -c:v libvpx -deadline good -cpu-used 1 -qmin 0 -qmax 40 \
      -crf 6 -b:v 1M -an "$ROOT/docs/video/foerste-opsaetning.webm"
    echo "video docs/video/foerste-opsaetning.webm (ingen ffmpeg med H.264 fundet)"
  fi
fi
