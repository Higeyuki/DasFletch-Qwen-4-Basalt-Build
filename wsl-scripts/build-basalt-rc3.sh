#!/usr/bin/env bash
set -euo pipefail

CU13="$HOME/llm/sglang-venv/lib/python3.12/site-packages/nvidia/cu13"
export CUDA_HOME="$CU13"
export PATH="$CU13/bin:$PATH"
export NVCC_PREPEND_FLAGS="-DCCCL_DISABLE_CTK_COMPATIBILITY_CHECK"
export LD_LIBRARY_PATH="$CU13/lib:/usr/lib/wsl/lib:${LD_LIBRARY_PATH:-}"

cd "$HOME/llm/basalt-rc3"
echo "Building Basalt RC3 ($(git rev-parse --short HEAD)) for sm_120..."
rm -rf build
cmake -S . -B build -G Ninja \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_CUDA_ARCHITECTURES=120 \
  -DBASALT_CUDA_CC=120 \
  -DBASALT_MODELS=qwen4exp \
  -DCMAKE_CUDA_COMPILER="$CU13/bin/nvcc" \
  -DCUDAToolkit_ROOT="$CU13" \
  -DCMAKE_EXE_LINKER_FLAGS="-Wl,-rpath,$CU13/lib -Wl,-rpath,/usr/lib/wsl/lib"

cmake --build build --target basalt basalt-probe basalt-plan -j "$(nproc)"
ls -la bin/basalt
