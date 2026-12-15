#!/usr/bin/env bash
set -euo pipefail

PORT="${PORT:-30000}"
PID=0
MODE="none"
RUNNING="false"
HEALTHY="false"

# Check Basalt first, then SGLang
if [ -f "$HOME/llm/qwen4-basalt/.basalt.pid" ]; then
  BPID="$(cat "$HOME/llm/qwen4-basalt/.basalt.pid" 2>/dev/null || true)"
  if [ -n "$BPID" ] && kill -0 "$BPID" 2>/dev/null; then
    RUNNING="true"
    PID="$BPID"
    MODE="$(cat "$HOME/llm/qwen4-basalt/.basalt.mode" 2>/dev/null || echo "basalt")"
  fi
fi

if [ "$RUNNING" = "false" ] && [ -f "$HOME/llm/qwen4-35b-a3b/.sglang.pid" ]; then
  SPID="$(cat "$HOME/llm/qwen4-35b-a3b/.sglang.pid" 2>/dev/null || true)"
  if [ -n "$SPID" ] && kill -0 "$SPID" 2>/dev/null; then
    RUNNING="true"
    PID="$SPID"
    MODE="sglang:$(cat "$HOME/llm/qwen4-35b-a3b/.sglang.mode" 2>/dev/null || echo "dflash2")"
  fi
fi

if [ "$RUNNING" = "true" ]; then
  if curl -sf --max-time 2 "http://127.0.0.1:${PORT}/health" >/dev/null 2>&1 || \
     curl -sf --max-time 2 "http://127.0.0.1:${PORT}/v1/models" >/dev/null 2>&1; then
    HEALTHY="true"
  fi
fi

echo "running=$RUNNING healthy=$HEALTHY mode=$MODE pid=${PID:-0} port=$PORT"
