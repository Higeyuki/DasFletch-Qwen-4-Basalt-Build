# Troubleshooting & Lessons Learned

Every issue below was encountered and resolved on Windows 11 + WSL 2 + RTX 5090.

---

### 1. ~2-Second Delay on Every Request (`localhost` vs `127.0.0.1`)
- **Symptom:** Idle TTFT is ~2.1 seconds even though Basalt's log says `ttft=0.1s`.
- **Cause:** Windows resolves `localhost` to IPv6 `::1` first; Basalt listens on IPv4, causing a ~2 s TCP fallback timeout on every connection.
- **Fix:** Always use `http://127.0.0.1:30000/v1` in Hermes, `dashboard.py`, and scripts.

### 2. `error while loading shared libraries: libcudart.so.13`
- **Symptom:** Running `~/llm/basalt-v073/bin/basalt` directly fails to find `libcudart.so.13`.
- **Cause:** CUDA 13 runtime libraries live inside the Python venv (`nvidia-cuda-runtime-cu13`), not system `/usr/lib`.
- **Fix:** `basalt-start.sh` and `/usr/local/bin/basalt-launch` export:
  ```bash
  LD_LIBRARY_PATH="$HOME/llm/sglang-venv/lib/python3.12/site-packages/nvidia/cu13/lib:/usr/lib/wsl/lib"
  ```

### 3. WSL RAM Hits 42–43 / 47 GiB (89% Full)
- **Symptom:** Even with a 48 GB `.wslconfig` cap, WSL RAM sits near full with only ~5 GiB free.
- **Cause:** `--resident-experts` allocates an extra **15.03 GiB** anonymous host-RAM copy of routed experts (`auto ram-experts=15.1GB`) even when all 10,240 experts already fit inside RTX 5090's 32 GB VRAM.
- **Fix:** Use `--mmap-experts` (now the default `EXPERT_MODE=mmap` in `basalt-start.sh`). WSL RAM drops to **26–27 / 47 GiB (~20 GiB free)** with zero decode penalty.

### 4. `warning: PLE table lock incomplete (mlock failed (raise ulimit -l))`
- **Symptom:** Basalt cannot page-lock the 20.3 GiB PLE n-gram table in WSL 2.
- **Cause:** WSL 2 sets a hard `RLIMIT_MEMLOCK` of `65536` KB (64 MiB) for non-root shells.
- **Pitfall:** Do **not** use `setcap cap_ipc_lock=+ep` on the Basalt binary — glibc enables `AT_SECURE` on capability-elevated binaries and silently strips `LD_LIBRARY_PATH`, breaking `libcudart.so.13`.
- **Fix:** Run `wsl-scripts/install-memlock.sh <your-wsl-user>` as root. It installs `/usr/local/bin/basalt-launch`, which raises `ulimit -l unlimited`, sets the fixed `LD_LIBRARY_PATH`, detaches Basalt, and drops privileges back to your normal WSL user (`VmLck = 20.27 GiB`).

### 5. Slow Multi-Agent Swarm with `--ple-io direct` on WSL 2
- **Symptom:** `--ple-io direct` loses ~25–30% aggregate throughput under `c=4` load compared to bare-metal NVMe receipts.
- **Cause:** Random 4 KiB direct-I/O reads through WSL 2's `.vhdx` virtual disk incur virtualization overhead.
- **Fix:** Keep `PLE_IO=ram` (default in `basalt-start.sh`), which keeps the 20.3 GiB table locked in DDR5.

### 6. `warning: no api key, open to the network`
- **Symptom:** Binding `--host 0.0.0.0` exposes an unauthenticated inference endpoint on the WSL virtual NIC / LAN.
- **Fix:** `basalt-start.sh` defaults to `HOST=127.0.0.1`. WSL 2 localhost forwarding still delivers `127.0.0.1:30000` to Windows cleanly. If you intentionally expose it on LAN, pass `HOST=0.0.0.0` together with `--api-key-file`.

### 7. Context Overflow After Switching From 512K Down to 64K
- **Symptom:** Hermes tries to send >64K tokens to `rc3_hermes_64k` after an earlier `v073_512k` session.
- **Cause:** Stale `524288` entry cached in `%LOCALAPPDATA%\hermes\context_length_cache.yaml`.
- **Fix:** Both `dashboard.py` and `basalt-start.sh` automatically delete the `@http://127.0.0.1:30000/v1:` cache line on every preset start.

### 8. `video off` When `--vision dynamic` Is On
- **Symptom:** Images work, but video clips are rejected.
- **Fix:** Install FFmpeg 6–9 inside WSL (`sudo apt-get install -y ffmpeg`) and restart Basalt. Confirm `video on, FFmpeg 8 (...)` in `~/llm/active.log`.

### 9. Windows CRLF Line Endings Breaking WSL `.sh` Scripts
- **Symptom:** `bash: $'\r': command not found` after editing scripts on Windows.
- **Fix:** Always sync via `.\wsl-scripts\sync-to-wsl.ps1`, which converts `\r\n` → `\n` and validates permissions automatically.

### 10. Reclaiming 100% of GPU & RAM Before Gaming
- Click **Gaming Mode** in `http://127.0.0.1:8765`, or run:
  ```powershell
  wsl -d Ubuntu -- bash -c "~/llm/qwen4-basalt/stop.sh"
  wsl --shutdown
  ```
- Verify `nvidia-smi` shows no WSL/Basalt VRAM usage before launching your game.
