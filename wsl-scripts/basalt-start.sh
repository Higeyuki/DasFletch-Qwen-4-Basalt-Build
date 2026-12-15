#!/usr/bin/env bash
set -euo pipefail

DIR="$HOME/llm/qwen4-basalt"
mkdir -p "$DIR"
VENV_PY="$HOME/llm/sglang-venv/bin/python"
CU13_LIB="$HOME/llm/sglang-venv/lib/python3.12/site-packages/nvidia/cu13/lib"
MODEL="$HOME/llm/basalt-models/Qwen4-35B-A3B-NVFP4.basalt"
PROFILE="$HOME/llm/Qwen4-Basalt-NVFP4/configs/profiles/qwen4exp-40x256.prof"
HERMES_LORA="$HOME/llm/loras/hermes"
PID_FILE="$DIR/.basalt.pid"
MODE_FILE="$DIR/.basalt.mode"
LOG_FILE="$HOME/llm/active.log"

PRESET="${1:-${PRESET:-v073_256k}}"
HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-30000}"
EXPERT_MODE="${EXPERT_MODE:-mmap}"
VISION="${VISION:-dynamic}"

export LD_LIBRARY_PATH="$CU13_LIB:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}"

if [ ! -f "$MODEL" ]; then
  echo "ERROR: Basalt pack not found at $MODEL. Run download first (~43 GiB)." >&2
  exit 1
fi

# Stop any running SGLang or Basalt cleanly first
"$HOME/llm/qwen4-35b-a3b/stop.sh" >/dev/null 2>&1 || true
"$DIR/stop.sh" >/dev/null 2>&1 || true

FREE_VRAM=$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -n 1 | tr -d ' ')
if [ "${FORCE:-0}" != "1" ] && [ -n "$FREE_VRAM" ] && [ "$FREE_VRAM" -lt 22000 ]; then
  echo "ERROR: Only ${FREE_VRAM} MiB VRAM free (need ~23000+ MiB)." >&2
  echo "Close GPU-heavy apps first, then retry (or pass FORCE=1)." >&2
  exit 1
fi

PLE_IO="${PLE_IO:-ram}"

# Pick binary + flags per preset
case "$PRESET" in
  v073_256k)
    BASALT_BIN="$HOME/llm/basalt-v073/bin/basalt"
    ENGINE_ARGS=(
      --kv nvfp4
      --max-context 262144
      --max-running 8
      --prompt-cache 6
      --conversation-cache-mib 4096
      --spec 8
    )
    [ "$VISION" = "dynamic" ] && ENGINE_ARGS+=(--media-cache)
    ;;
  v073_512k)
    BASALT_BIN="$HOME/llm/basalt-v073/bin/basalt"
    ENGINE_ARGS=(
      --kv nvfp4
      --max-context 524288
      --max-running 8
      --prompt-cache 6
      --conversation-cache-mib 4096
      --spec 8
    )
    [ "$VISION" = "dynamic" ] && ENGINE_ARGS+=(--media-cache)
    ;;
  v073_64k)
    BASALT_BIN="$HOME/llm/basalt-v073/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 65536
      --max-running 8
      --prompt-cache 6
      --conversation-cache-mib 4096
      --spec 8
    )
    [ "$VISION" = "dynamic" ] && ENGINE_ARGS+=(--media-cache)
    ;;
  rc3_hermes_64k)
    BASALT_BIN="$HOME/llm/basalt-rc3/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 65536
      --max-running 8
      --prompt-cache 6
      --spec 8
      --lora "$HERMES_LORA"
      --exp "df2_max_t=8,df2_solo_policy=0,q80p_2048=1"
    )
    ;;
  rc3_hermes_131k)
    BASALT_BIN="$HOME/llm/basalt-rc3/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 131072
      --max-running 8
      --prompt-cache 6
      --spec 8
      --lora "$HERMES_LORA"
      --exp "df2_max_t=8,df2_solo_policy=0,q80p_2048=1"
    )
    ;;
  rc3_64k)
    BASALT_BIN="$HOME/llm/basalt-rc3/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 65536
      --max-running 8
      --prompt-cache 6
      --spec 8
      --exp "df2_max_t=8,df2_solo_policy=0,q80p_2048=1"
    )
    ;;
  swarm64k)
    BASALT_BIN="$HOME/llm/basalt/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 65536
      --max-running 8
      --prompt-cache 6
      --spec 8
      --exp "df2_max_t=8,df2_solo_policy=0,q80p_2048=1"
    )
    ;;
  swarm131k)
    BASALT_BIN="$HOME/llm/basalt/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 131072
      --max-running 8
      --prompt-cache 6
      --spec 8
      --exp "df2_max_t=8,df2_solo_policy=0,q80p_2048=1"
    )
    ;;
  long262k)
    BASALT_BIN="$HOME/llm/basalt/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 262144
      --max-running 4
      --kv-resident 0
      --prompt-cache 4
      --spec 8
      --exp "df2_max_t=8,df2_solo_policy=0"
    )
    ;;
  fast8k)
    BASALT_BIN="$HOME/llm/basalt/bin/basalt"
    ENGINE_ARGS=(
      --kv int8
      --max-context 8704
      --max-running 8
      --prompt-cache 6
      --spec 8
      --exp "df2_max_t=40,df2_solo_policy=0,q80p_2048=1"
    )
    ;;
  *)
    echo "Unknown preset: $PRESET" >&2
    exit 1
    ;;
esac

if [ ! -x "$BASALT_BIN" ]; then
  echo "ERROR: Engine binary not built yet at $BASALT_BIN" >&2
  exit 1
fi

COMMON_ARGS=(
  serve
  --python "$VENV_PY"
  --model "$MODEL"
  --alias "RadixArk/Qwen4-35B-A3B-NVFP4"
  --host "$HOST"
  --port "$PORT"
  --gpu 0
  --ple-io "$PLE_IO"
  --vision "$VISION"
  --vram-reserve-mib 1500
  --ram-reserve-mib 4096
)

if [ "$EXPERT_MODE" = "mmap" ]; then
  COMMON_ARGS+=(--mmap-experts)
else
  COMMON_ARGS+=(--resident-experts)
fi

if [ -f "$PROFILE" ]; then
  COMMON_ARGS+=(--expert-profile "$PROFILE")
fi

# Clear Hermes cached context length for this local port so CLI switches stay in sync
for CACHE_FILE in /mnt/c/Users/*/AppData/Local/hermes/context_length_cache.yaml; do
  if [ -f "$CACHE_FILE" ]; then
    python3 -c "
import pathlib, sys
p = pathlib.Path(sys.argv[1])
needle = sys.argv[2]
lines = p.read_text(encoding='utf-8').splitlines()
kept = [ln for ln in lines if needle not in ln]
if len(kept) != len(lines):
    p.write_text('\n'.join(kept) + '\n', encoding='utf-8')
" "$CACHE_FILE" "@http://127.0.0.1:${PORT}/v1:" 2>/dev/null || true
  fi
done

export CUDA_DEVICE_ORDER=PCI_BUS_ID
export CUDA_VISIBLE_DEVICES=0

echo "[$(date -Is)] Launching Basalt ($PRESET via $(basename "$(dirname "$(dirname "$BASALT_BIN")")"), host=$HOST, ple=$PLE_IO, experts=$EXPERT_MODE, port=$PORT)..." > "$LOG_FILE"
if [ -x /usr/local/bin/basalt-launch ] && sudo -n /usr/local/bin/basalt-launch --check-limit >/dev/null 2>&1; then
  sudo -n /usr/local/bin/basalt-launch "$BASALT_BIN" --detach "$LOG_FILE" "$PID_FILE" "${COMMON_ARGS[@]}" "${ENGINE_ARGS[@]}"
  SERVER_PID="$(cat "$PID_FILE")"
else
  setsid "$BASALT_BIN" "${COMMON_ARGS[@]}" "${ENGINE_ARGS[@]}" >> "$LOG_FILE" 2>&1 < /dev/null &
  SERVER_PID=$!
  echo "$SERVER_PID" > "$PID_FILE"
fi
echo "basalt:$PRESET" > "$MODE_FILE"
echo "Started Basalt Qwen4-35B-A3B ($PRESET, pid=$SERVER_PID) -> http://127.0.0.1:${PORT}/v1"
sleep 1
