#!/usr/bin/env bash
set -euo pipefail

# Installed to /usr/local/bin/basalt-launch (root:root 0755) by install-memlock.sh.
# Raises RLIMIT_MEMLOCK to unlimited so Basalt can mlock the 20.3 GiB PLE n-gram table
# under WSL 2, then immediately drops privileges back to TARGET_USER.

TARGET_USER="__WSL_USER__"
TARGET_HOME="/home/${TARGET_USER}"

BIN="${1:-}"
shift || true

case "$BIN" in
  "${TARGET_HOME}/llm/basalt/bin/basalt"|\
  "${TARGET_HOME}/llm/basalt-v073/bin/basalt"|\
  "${TARGET_HOME}/llm/basalt-rc3/bin/basalt")
    ;;
  --check-limit)
    ulimit -l unlimited
    exec setpriv --reuid="$TARGET_USER" --regid="$TARGET_USER" --init-groups -- /usr/bin/env bash -c 'ulimit -Sl; ulimit -Hl; id -un'
    ;;
  *)
    echo "ERROR: Refusing disallowed binary: $BIN" >&2
    exit 1
    ;;
esac

LOG_FILE=""
PID_FILE=""
if [ "${1:-}" = "--detach" ]; then
  LOG_FILE="${2:-}"
  PID_FILE="${3:-}"
  shift 3
  case "$LOG_FILE" in "${TARGET_HOME}/llm/"*) ;; *) echo "ERROR: Invalid log path" >&2; exit 1 ;; esac
  case "$PID_FILE" in "${TARGET_HOME}/llm/"*) ;; *) echo "ERROR: Invalid pid path" >&2; exit 1 ;; esac
fi

ulimit -l unlimited
export HOME="$TARGET_HOME"
export USER="$TARGET_USER"
export CUDA_DEVICE_ORDER=PCI_BUS_ID
export CUDA_VISIBLE_DEVICES=0
export LD_LIBRARY_PATH="${TARGET_HOME}/llm/sglang-venv/lib/python3.12/site-packages/nvidia/cu13/lib:/usr/lib/wsl/lib"

if [ -n "$LOG_FILE" ]; then
  setsid setpriv --reuid="$TARGET_USER" --regid="$TARGET_USER" --init-groups -- "$BIN" "$@" >> "$LOG_FILE" 2>&1 < /dev/null &
  CHILD_PID=$!
  printf '%s\n' "$CHILD_PID" > "$PID_FILE"
  chown "${TARGET_USER}:${TARGET_USER}" "$PID_FILE"
  exit 0
fi

exec setpriv --reuid="$TARGET_USER" --regid="$TARGET_USER" --init-groups -- "$BIN" "$@"
