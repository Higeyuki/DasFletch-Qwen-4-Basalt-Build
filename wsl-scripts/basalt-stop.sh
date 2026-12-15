#!/usr/bin/env bash
set -euo pipefail

DIR="$HOME/llm/qwen4-basalt"
PID_FILE="$DIR/.basalt.pid"
MODE_FILE="$DIR/.basalt.mode"

if [ -f "$PID_FILE" ]; then
  PID="$(cat "$PID_FILE" 2>/dev/null || true)"
  if [ -n "$PID" ] && kill -0 "$PID" 2>/dev/null; then
    echo "Stopping Basalt (PID $PID)..."
    kill -TERM -"$PID" 2>/dev/null || kill -TERM "$PID" 2>/dev/null || true
    for _ in $(seq 1 20); do
      kill -0 "$PID" 2>/dev/null || break
      sleep 0.5
    done
    if kill -0 "$PID" 2>/dev/null; then
      kill -KILL -"$PID" 2>/dev/null || kill -KILL "$PID" 2>/dev/null || true
    fi
  fi
  rm -f "$PID_FILE" "$MODE_FILE"
fi

pkill -f "bin/basalt" 2>/dev/null || true
pkill -f "serve/server.py" 2>/dev/null || true
pkill -f "serve\.server" 2>/dev/null || true
for _ in $(seq 1 20); do
  pgrep -f "bin/basalt" >/dev/null 2>&1 || break
  sleep 0.25
done
echo "Basalt stopped."
