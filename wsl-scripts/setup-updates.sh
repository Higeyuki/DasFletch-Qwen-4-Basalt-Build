#!/usr/bin/env bash
set -euo pipefail

mkdir -p "$HOME/llm/basalt-v073" "$HOME/llm/loras/hermes"

echo "=== 1. Updating aktor-lab/Qwen4-Basalt-NVFP4 ==="
cd "$HOME/llm/Qwen4-Basalt-NVFP4"
git pull --ff-only origin main
git log -1 --oneline

echo "=== 2. Downloading & verifying Basalt v0.7.3 prebuilt linux-x64 (80.7 MB) ==="
TAR="/tmp/basalt-v0.7.3-linux-x64.tar.gz"
URL="https://github.com/jesdga95/basalt/releases/download/v0.7.3/basalt-v0.7.3-linux-x64.tar.gz"
EXPECTED_SHA="800395a6520157e02096d9397548e8da0f492077e13b4c8fbc409659132852a3"
curl -fL --retry 3 -o "$TAR" "$URL"
ACTUAL_SHA="$(sha256sum "$TAR" | awk '{print $1}')"
echo "SHA256: $ACTUAL_SHA"
if [ "$ACTUAL_SHA" != "$EXPECTED_SHA" ]; then
  echo "ERROR: SHA256 mismatch!" >&2
  exit 1
fi
rm -rf "$HOME/llm/basalt-v073"
mkdir -p "$HOME/llm/basalt-v073"
tar -xzf "$TAR" -C "$HOME/llm/basalt-v073" --strip-components=1 2>/dev/null || tar -xzf "$TAR" -C "$HOME/llm/basalt-v073"
rm -f "$TAR"
ls -la "$HOME/llm/basalt-v073"

echo "=== 3. Downloading pinned Hermes LoRA (27.5 MB) ==="
VENV="$HOME/llm/sglang-venv"
export HF_XET_HIGH_PERFORMANCE=1
"$VENV/bin/hf" download harness-hub/Qwen4-35B-A3B-hermes-adapted-xhigh-preview \
  --revision eec5d84dd91dd32648fc66e2ba278bee8dfd7f78 \
  --local-dir "$HOME/llm/loras/hermes"
ls -la "$HOME/llm/loras/hermes"

echo "=== 4. Cloning aktor-lab/basalt qwen4-nvfp4-rtx5090 @ e5b12041 ==="
if [ ! -d "$HOME/llm/basalt-rc3/.git" ]; then
  git clone --branch qwen4-nvfp4-rtx5090 --depth 1 https://github.com/aktor-lab/basalt.git "$HOME/llm/basalt-rc3"
else
  cd "$HOME/llm/basalt-rc3"
  git fetch --depth 1 origin qwen4-nvfp4-rtx5090
  git checkout --detach FETCH_HEAD
fi
cd "$HOME/llm/basalt-rc3"
echo "RC3 HEAD: $(git rev-parse HEAD)"
