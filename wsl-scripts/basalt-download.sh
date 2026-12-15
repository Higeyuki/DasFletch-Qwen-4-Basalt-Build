#!/usr/bin/env bash
set -euo pipefail
VENV="$HOME/llm/sglang-venv"
OUT_DIR="$HOME/llm/basalt-models"
mkdir -p "$OUT_DIR"
export HF_XET_HIGH_PERFORMANCE=1

echo "Downloading official bundled-DFlash2 Basalt pack (~43.0 GiB, rev 85d2c8607e)..."
"$VENV/bin/hf" download jesdga/Qwen4-35B-A3B-Basalt Qwen4-35B-A3B-NVFP4.basalt \
  --revision 85d2c8607ef80f00d4f6e3a49c6d37ea695e0b1f \
  --local-dir "$OUT_DIR"

echo "Verifying file size (expected 46176601478 bytes)..."
ls -la "$OUT_DIR/Qwen4-35B-A3B-NVFP4.basalt"
echo "Basalt pack ready at $OUT_DIR/Qwen4-35B-A3B-NVFP4.basalt"
