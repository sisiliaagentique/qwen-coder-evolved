#!/bin/sh
# Serves the locked abliterated GGUF, UNTOUCHED, with an optional LoRA adapter loaded beside it (never merged).
# The adapter starts disabled (scale 0): llama-server 2.86.1 still applies it at scale 1 despite
# --lora-init-without-apply, so this script sets scale 0 itself once the server is up.
# Turn it on or off at runtime without reloading the model:
#   curl -s localhost:8090/lora-adapters -H 'Content-Type: application/json' -d '[{"id":0,"scale":1}]'   # on
#   curl -s localhost:8090/lora-adapters -H 'Content-Type: application/json' -d '[{"id":0,"scale":0}]'   # off
# Then point QCE at it:  QCE_BACKEND=llama-server LMSTUDIO_BASE_URL=http://127.0.0.1:8090 bin/qce check
# (the client checks the loaded file against config/model.lock.json and reports the active adapter).
#
# Usage: training/serve_adapter.sh [adapter.gguf] [port]     (no adapter: serves the plain model)
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
ADAPTER=${1:-}
PORT=${2:-8090}
LOCK=$ROOT/config/model.lock.json
GGUF=$(python3 -c "import json,os;print(os.path.expanduser(json.load(open('$LOCK'))['gguf_path']))")
WANT=$(python3 -c "import json;print(json.load(open('$LOCK'))['sha256'])")
SERVER=${LLAMA_SERVER:-$(ls -d "$HOME"/.lmstudio/extensions/backends/llama.cpp-mac-arm64-*/llama-server 2>/dev/null | tail -1)}

[ -x "$SERVER" ] || { echo "llama-server not found (set LLAMA_SERVER)" >&2; exit 1; }
[ -z "$ADAPTER" ] || [ -f "$ADAPTER" ] || { echo "adapter not found: $ADAPTER" >&2; exit 1; }
echo "Checking the locked GGUF (sha256)…"
GOT=$(shasum -a 256 "$GGUF" | cut -d' ' -f1)
[ "$GOT" = "$WANT" ] || { echo "STOP: $GGUF does not match the lock ($GOT)" >&2; exit 1; }

set -- -m "$GGUF" --alias qwen2.5-coder-7b-instruct-abliterated --host 127.0.0.1 --port "$PORT" \
       -c 4096 -np 1 -ngl 99 --jinja --no-webui
[ -z "$ADAPTER" ] && exec "$SERVER" "$@"

"$SERVER" "$@" --lora "$ADAPTER" --lora-init-without-apply &
PID=$!
trap 'kill $PID 2>/dev/null' INT TERM
until curl -sf "http://127.0.0.1:$PORT/health" >/dev/null 2>&1; do
  kill -0 $PID 2>/dev/null || { wait $PID; exit 1; }
  sleep 1
done
curl -sf -X POST "http://127.0.0.1:$PORT/lora-adapters" -H 'Content-Type: application/json' \
     -d '[{"id":0,"scale":0}]' >/dev/null || { echo "STOP: could not disable the adapter" >&2; kill $PID; exit 1; }
echo "LoRA $ADAPTER loaded, disabled (scale 0)."
wait $PID
