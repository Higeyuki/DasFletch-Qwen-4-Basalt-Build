# Setup Guide (Windows 11 + WSL 2 + RTX 5090)

This guide reproduces the full dual-engine Basalt stack (`v0.7.3` + `RC3 + Hermes LoRA`), Vision/Video support, PLE `mlock`, and the Windows Control Panel from scratch.

---

## Prerequisites

- **Hardware:** NVIDIA RTX 5090 (32 GB, Blackwell `sm_120`) + 64 GB host RAM (at least 48 GB allocatable to WSL 2) + ~60 GB free disk inside WSL 2 ext4.
- **Windows:** Windows 11 with WSL 2 Ubuntu (`wsl --install -d Ubuntu`), up-to-date NVIDIA Game Ready / Studio driver supporting CUDA 13.x, and Python 3.11+ on Windows (for `dashboard.py`).
- **Storage rule:** Keep all model weights (43 GiB `.basalt`) and binaries inside WSL's native ext4 filesystem (`~/llm/...`), **never** under `/mnt/c/...` (9P virtual filesystem I/O severely bottlenecks loading and mmap).

---

## Step 1: Allocate WSL 2 Memory

Copy `.wslconfig.example` to `C:\Users\<YourUser>\.wslconfig`:

```ini
[wsl2]
memory=48GB
swap=16GB
```

Apply it by restarting WSL:

```powershell
wsl --shutdown
```

Verify inside WSL (`free -h` should show ~47 GiB total RAM):

```bash
wsl -d Ubuntu -- free -h
```

---

## Step 2: Prepare Python Venv, CUDA 13 Runtime & System Tools (Inside WSL)

Basalt's HTTP server uses Python (`serve/server.py`), and `v0.7.3` / `build-basalt-rc3.sh` use the CUDA 13 runtime (`libcudart.so.13`) and `hf` CLI from `~/llm/sglang-venv`.

```bash
sudo apt-get update
sudo apt-get install -y \
  build-essential cmake ninja-build git curl ffmpeg \
  python3.12 python3.12-venv

mkdir -p ~/llm/basalt-models ~/llm/qwen4-basalt ~/llm/loras
python3.12 -m venv ~/llm/sglang-venv
~/llm/sglang-venv/bin/pip install --upgrade pip
~/llm/sglang-venv/bin/pip install \
  "huggingface_hub[hf_xet]" \
  nvidia-cuda-runtime-cu13 nvidia-cuda-nvcc-cu13 nvidia-cublas-cu13 \
  fastapi uvicorn aiohttp pydantic orjson pyyaml pillow numpy
```

Clone the expert profile repository used by `basalt-start.sh`:

```bash
git clone https://github.com/aktor-lab/Qwen4-Basalt-NVFP4.git ~/llm/Qwen4-Basalt-NVFP4
```

Verify `ffmpeg` (Basalt requires FFmpeg 6, 7, 8, or 9 for video decoding):

```bash
ffmpeg -version | head -n 1
```

---

## Step 3: Sync WSL Scripts

From Windows PowerShell inside your cloned repository:

```powershell
.\wsl-scripts\sync-to-wsl.ps1
```

This strips Windows CRLF line endings, writes the scripts into `~/llm/` and `~/llm/qwen4-basalt/`, and sets `chmod +x`.

---

## Step 4: Install Basalt v0.7.3, Hermes LoRA & Build RC3

Run `setup-updates.sh` inside WSL to:
1. Pull the latest `aktor-lab/Qwen4-Basalt-NVFP4` profiles.
2. Download and SHA-256-verify `basalt-v0.7.3-linux-x64.tar.gz` into `~/llm/basalt-v073`.
3. Download the pinned 27.5 MB Hermes-adapted LoRA (`eec5d84dd91dd32648fc66e2ba278bee8dfd7f78`) into `~/llm/loras/hermes`.
4. Clone `aktor-lab/basalt` (`qwen4-nvfp4-rtx5090`) into `~/llm/basalt-rc3`.

```bash
wsl -d Ubuntu -- bash -c "~/llm/setup-updates.sh"
```

Then compile `basalt-rc3` for Blackwell `sm_120` (~5–8 minutes):

```bash
wsl -d Ubuntu -- bash -c "~/llm/build-basalt-rc3.sh"
```

---

## Step 5: Download the Bundled-DFlash2 Model Pack (~43.0 GiB)

```bash
wsl -d Ubuntu -- bash -c "~/llm/qwen4-basalt/download.sh"
```

This fetches pinned revision `85d2c8607ef80f00d4f6e3a49c6d37ea695e0b1f` of `jesdga/Qwen4-35B-A3B-Basalt` (`46,176,601,478` bytes), which bundles:
- Calibrated NVFP4 Qwen4-35B-A3B weights + 20.3 GiB PLE n-gram table
- RadixArk DFlash 2 drafter (no separate `--drafter` flag needed)
- Qwen4 `vision/mmproj` projector (images + video in place)

---

## Step 6: Enable PLE `mlock` (`ulimit -l unlimited`)

WSL 2 caps non-root `RLIMIT_MEMLOCK` at 64 MiB, which causes `PLE table lock incomplete (mlock failed)`. Run `install-memlock.sh` once as root to install:
- `/etc/security/limits.d/99-basalt-memlock.conf`
- `/etc/systemd/system.conf.d/99-memlock.conf`
- `/usr/local/bin/basalt-launch` (root-owned allowlisted wrapper that raises `ulimit -l unlimited`, detaches, and drops privileges back to your WSL user)
- `/etc/sudoers.d/basalt-launch` (NOPASSWD for only that single script)

```powershell
# Replace <path-to-repo> and <your-wsl-user>
wsl -d Ubuntu -u root -- bash /mnt/c/<path-to-repo>/wsl-scripts/install-memlock.sh <your-wsl-user>
```

Expected output at the end:

```text
unlimited
unlimited
<your-wsl-user>
```

---

## Step 7: Launch & Verify

### CLI Smoke Test

```bash
wsl -d Ubuntu -- bash -c "~/llm/qwen4-basalt/start.sh rc3_hermes_64k"
```

Wait ~20–25 seconds for weights to load, then check from Windows:

```powershell
curl http://127.0.0.1:30000/health
curl http://127.0.0.1:30000/v1/models
```

Confirm:
- `"loaded": true`, `"images": true`
- `"input_modalities": ["text", "image", "video"]`
- `wsl -d Ubuntu -- ss -tlnp | grep 30000` shows `127.0.0.1:30000` only (no `0.0.0.0`)
- `wsl -d Ubuntu -- free -h` shows ~26–27 GiB used / ~20 GiB available

### Windows Control Panel

Copy `control-panel/` anywhere outside OneDrive (e.g., `C:\Users\<You>\llm-control\`) and start it:

```powershell
# Interactive
python C:\Users\<You>\llm-control\dashboard.py

# Or silent background launcher (can pin a shortcut on Desktop)
wscript.exe C:\Users\<You>\llm-control\Launch-LLM-Control.vbs
```

Open `http://127.0.0.1:8765` in your browser. Use the top-right switcher to toggle between **BMW CI2020** and **Apple Pro Bento** themes, click any of the 4 presets to switch engines seamlessly, or click **Gaming Mode** to unload the model and run `wsl --shutdown`.

---

## Environment Overrides (`basalt-start.sh`)

| Variable | Default | Purpose |
|---|---|---|
| `PRESET` (or `$1`) | `v073_256k` | `v073_256k`, `v073_512k`, `v073_64k`, `rc3_hermes_64k`, `rc3_hermes_131k`, `rc3_64k` |
| `HOST` | `127.0.0.1` | Bind address. Set `HOST=0.0.0.0` only if pairing with `--api-key` |
| `PORT` | `30000` | Listening port |
| `EXPERT_MODE` | `mmap` | `mmap` (`--mmap-experts`, saves ~15 GiB RAM) or `resident` |
| `PLE_IO` | `ram` | `ram` (fastest on WSL 2 `.vhdx`) or `direct` |
| `VISION` | `dynamic` | `dynamic` (0 VRAM idle), `off`, `cpu`, or `0` (dedicated sidecar on GPU 0) |
| `FORCE` | `0` | Set `FORCE=1` to bypass the 22 GiB free-VRAM preflight guard |
