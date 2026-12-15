# Qwen4-35B-A3B Basalt Build (RTX 5090 · Windows 11 + WSL 2)

A production local-inference setup for running **Qwen4-35B-A3B (NVFP4 + bundled DFlash 2 + Vision/Video)** on a single **32 GB NVIDIA RTX 5090** inside **WSL 2 Ubuntu**, controlled by a zero-dependency **Windows 11 Control Panel** (`http://127.0.0.1:8765`) with one-click preset switching, live telemetry, a MoE expert routing heatmap, and **Gaming Mode** (`wsl --shutdown`) to return 100% of VRAM and RAM to Windows.

Built to run alongside [Hermes Agent](https://github.com/NousResearch/hermes-agent) (or any OpenAI/Anthropic-compatible client) over loopback `http://127.0.0.1:30000/v1`.

---

## Highlights

- **Two Basalt engines sharing one 43.0 GiB `.basalt` pack** (`jesdga/Qwen4-35B-A3B-Basalt`):
  - **Basalt RC3 (`aktor-lab/basalt`, `e5b12041`) + load-time Hermes LoRA** — **730 tok/s** code decode, **359 tok/s** prose decode (`59–68 ms` TTFT), **834 tok/s** 4-agent swarm (64K or 131K × 8 slots, INT8 KV).
  - **Basalt v0.7.3 (`jesdga95/basalt`)** — **256K or 512K × 8 concurrent slots** on a single 32 GB card via Tensor-Core NVFP4 KV, **18,500 tok/s** 24K-token prompt prefill (`1.29 s` TTFT), **1,028–1,045 tok/s** 8-agent swarm, and a 4 GiB pinned conversation cache.
- **Native Vision + Video with 0 MiB standing VRAM:** Uses the bundled `vision/mmproj` projector via `--vision dynamic` + FFmpeg 8 (`input_modalities: ["text", "image", "video"]`). Zero text speed regression (`733 tok/s` post-image). *(Note: Qwen4-35B-A3B has no native audio encoder; audio tracks are not read.)*
- **~16 GiB RAM saved & PLE table page-locked:** Switching from `--resident-experts` to `--mmap-experts` drops WSL RAM from **42–43 GiB → 26–27 GiB** (all 10,240 experts stay resident in 5090 VRAM), and a narrow root-owned wrapper (`/usr/local/bin/basalt-launch`) raises `RLIMIT_MEMLOCK=unlimited` so the **20.3 GiB** PLE n-gram table stays genuinely `mlock`'d (`VmLck = 20.27 GiB`).
- **Loopback-only by default:** Binds `127.0.0.1:30000` (no unauthenticated `0.0.0.0` LAN exposure); WSL 2 localhost forwarding exposes it cleanly to Windows clients.
- **Automatic Hermes context-cache sync:** Both the Windows Control Panel and CLI `start.sh` clear `127.0.0.1:30000` from Hermes's `context_length_cache.yaml` on preset switch so changing between 512K and 64K never causes stale-length overflows.
- **Windows Control Panel (`http://127.0.0.1:8765`):** Single-file Python server (`dashboard.py`) + hot-reloaded `index.html` with **BMW CI2020** and **Apple Pro Bento** themes, GPU/VRAM/power/temp/clock sparklines, host + WSL RAM meters, live MoE expert routing matrix, built-in latency test, and one-click **Gaming Mode**.

---

## Reference Hardware

| Component | Spec |
|---|---|
| GPU | NVIDIA GeForce RTX 5090 (32 GB GDDR7, Blackwell `sm_120`, Driver 621.47 / CUDA 13.5) |
| CPU | AMD Ryzen 7 9800X3D |
| Host RAM | 64 GB DDR5-6400 (`48 GB` allocated to WSL 2 + `16 GB` swap) |
| OS | Windows 11 + WSL 2 Ubuntu (native ext4 `.vhdx` storage for weights & scripts) |

---

## Verified RTX 5090 Benchmarks

All runs measured quiet on `127.0.0.1`, streaming, `temperature=0`, `reasoning_effort=none`, `--mmap-experts`, `--ple-io ram`, ~27 / 47 GiB WSL RAM:

### 1. Apples-to-Apples Engine & LoRA Comparison (identical 64K × 8, INT8 KV)

| Preset | `c=1` Prose (256 tok) | `c=1` Code (512 tok) | `c=4` Swarm (e2e) | `c=8` Swarm (e2e) | 10-Case Tool Eval |
|---|---|---|---|---|---|
| `rc3_64k` (RC3 base, no LoRA) | 344.3 tok/s *(67 ms)* | 705.9 tok/s *(89 ms)* | 826.4 tok/s | 983.0 tok/s | 10/10 |
| `rc3_hermes_64k` (RC3 + Hermes LoRA) | **359.2 tok/s** *(59 ms)* | **730.1 tok/s** *(68 ms)* | **833.9 tok/s** | 981.8 tok/s | 10/10 |
| `v073_64k` (v0.7.3 base, no LoRA) | 255.7 tok/s *(105 ms)* | 623.7 tok/s *(132 ms)* | 810.8 tok/s | **1,044.6 tok/s** | 10/10 |

### 2. Long-Context & High-Concurrency Presets (with real 23,808-token prompt)

| Preset | Context × Slots | KV Type | Post-24K VRAM | `c=1` Code | `c=4` Swarm | `c=8` Swarm | 24K Prefill (TTFT) | 24K Decode |
|---|---|---|---|---|---|---|---|---|
| `rc3_hermes_131k` | 131K × 8 | INT8 | 27.5 / 32.6 GiB | **700.4 tok/s** | 781.6 tok/s | — | 8,797 tok/s *(2.71 s)* | **592.8 tok/s** |
| `v073_256k` | 256K × 8 | NVFP4 | 27.7 / 32.6 GiB | 551.7 tok/s | 789–816 tok/s | 987.6 tok/s | 18,198 tok/s *(1.31 s)* | 503.9 tok/s |
| `v073_512k` | **512K × 8** | NVFP4 | 27.6 / 32.6 GiB | 542.7 tok/s | 802.9 tok/s | **1,028.1 tok/s** | **18,512 tok/s** *(1.29 s)* | 506.1 tok/s |

Full methodology, vision/video timing, and caveats are in [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

---

## Architecture

```
Windows 11 Host
├── control-panel/dashboard.py (http://127.0.0.1:8765)
│   ├── Serves hot-reloaded index.html (BMW + Apple themes, live telemetry & expert matrix)
│   ├── Polls nvidia-smi + Windows CPU/RAM + Basalt /metrics + WSL unified-status.sh
│   ├── Preset Start/Stop -> runs WSL start.sh/stop.sh + clears Hermes context_length_cache.yaml
│   └── Gaming Mode -> stops Basalt + runs `wsl --shutdown`
└── Clients (Hermes Desktop, OpenAI/Anthropic SDKs) -> http://127.0.0.1:30000/v1
        │  (WSL 2 loopback relay — always 127.0.0.1, never localhost)
        ▼
WSL 2 Ubuntu (ext4 native filesystem, 48 GB RAM cap)
├── /usr/local/bin/basalt-launch (root-owned wrapper: ulimit -l unlimited -> drops to user)
├── ~/llm/qwen4-basalt/{start,stop,download}.sh
├── ~/llm/basalt-rc3/bin/basalt        (RC3 sm_120 + ~/llm/loras/hermes)
├── ~/llm/basalt-v073/bin/basalt       (Upstream v0.7.3 NVFP4 KV)
└── ~/llm/basalt-models/Qwen4-35B-A3B-NVFP4.basalt (43.0 GiB: NVFP4 + DFlash 2 + Vision)
```

---

## Repository Layout

```
.
├── .wslconfig.example              # Recommended WSL 2 memory=48GB / swap=16GB
├── control-panel/
│   ├── dashboard.py                # Windows telemetry & control server (:8765)
│   ├── index.html                  # Hot-reloaded BMW / Apple dashboard UI
│   ├── models.json                 # Declarative 4-preset menu
│   ├── app.py                      # Compatibility shim -> dashboard.main()
│   └── Launch-LLM-Control.vbs      # Silent Windows launcher (auto-finds pythonw)
├── wsl-scripts/
│   ├── basalt-start.sh             # Multi-engine launcher (127.0.0.1, mmap, vision, cache clear)
│   ├── basalt-stop.sh              # Clean shutdown + VRAM release wait
│   ├── basalt-launch.sh            # Memlock wrapper template (installed by install-memlock.sh)
│   ├── install-memlock.sh          # One-command root setup for ulimit -l unlimited
│   ├── unified-status.sh           # Health & process probe
│   ├── basalt-download.sh          # Downloads pinned 43.0 GiB Qwen4 NVFP4 Basalt pack
│   ├── setup-updates.sh            # Installs verified Basalt v0.7.3, Hermes LoRA, clones RC3
│   ├── build-basalt-rc3.sh         # Builds aktor-lab/basalt RC3 for Blackwell sm_120
│   └── sync-to-wsl.ps1             # Syncs scripts from Windows -> WSL ~/llm with LF endings
└── docs/
    ├── SETUP.md                    # Complete Windows 11 + WSL 2 installation guide
    ├── BENCHMARKS.md               # Full benchmark tables, tool eval & memory audit
    ├── HERMES_INTEGRATION.md       # Hermes Desktop setup (provider, cache, vision, voice)
    └── TROUBLESHOOTING.md          # Every real pitfall encountered & how it was fixed
```

---

## Quick Start

See [docs/SETUP.md](docs/SETUP.md) for full step-by-step instructions. Short version:

1. **Configure WSL 2 RAM:** Copy `.wslconfig.example` to `%USERPROFILE%\.wslconfig` and run `wsl --shutdown`.
2. **Sync scripts into WSL:**
   ```powershell
   .\wsl-scripts\sync-to-wsl.ps1
   ```
3. **Install FFmpeg, Basalt v0.7.3, Hermes LoRA, RC3, and the 43 GiB pack inside WSL:**
   ```bash
   sudo apt-get update && sudo apt-get install -y ffmpeg cmake ninja-build build-essential git
   ~/llm/setup-updates.sh
   ~/llm/build-basalt-rc3.sh
   ~/llm/qwen4-basalt/download.sh
   ```
4. **Enable PLE `mlock` (`ulimit -l unlimited`):**
   ```powershell
   wsl -d Ubuntu -u root -- bash /mnt/c/<path-to-repo>/wsl-scripts/install-memlock.sh <your-wsl-user>
   ```
5. **Start the Control Panel:** Double-click `control-panel\Launch-LLM-Control.vbs` (or run `python control-panel\dashboard.py`) and open `http://127.0.0.1:8765`.
6. **Launch a preset:** Click **Start** on `RC3 + Hermes LoRA (64K)` (fastest single-stream) or `v0.7.3 (256K / 512K)` (long context & 8-agent swarms), or run from CLI:
   ```bash
   ~/llm/qwen4-basalt/start.sh rc3_hermes_64k
   ```

---

## Credits & Upstream Projects

- **Inference Engine:** [jesdga95/basalt](https://github.com/jesdga95/basalt) (`v0.7.3`) & [aktor-lab/basalt](https://github.com/aktor-lab/basalt) (`qwen4-nvfp4-rtx5090` RC3 branch)
- **Expert Profiles & Recipes:** [aktor-lab/Qwen4-Basalt-NVFP4](https://github.com/aktor-lab/Qwen4-Basalt-NVFP4)
- **Model Pack:** [jesdga/Qwen4-35B-A3B-Basalt](https://huggingface.co/jesdga/Qwen4-35B-A3B-Basalt) (from `Qwen/Qwen4-35B-A3B`, Apache-2.0)
- **Hermes LoRA:** [harness-hub/Qwen4-35B-A3B-hermes-adapted-xhigh-preview](https://huggingface.co/harness-hub/Qwen4-35B-A3B-hermes-adapted-xhigh-preview)
- **Agent Client:** [NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent)
