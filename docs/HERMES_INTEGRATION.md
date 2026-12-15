# Hermes Agent Integration

This setup was built to serve **Hermes Desktop / Hermes CLI** locally on an RTX 5090 alongside cloud frontier models.

---

## 1. Register as a Custom Provider (Not Just `model_aliases`)

Hermes Desktop's model picker reads `providers:` in `%LOCALAPPDATA%\hermes\config.yaml` (`get_compatible_custom_providers()`), not `model_aliases:` alone.

```bash
hermes config set providers.sglang-local.name "Local RTX 5090 (Basalt / SGLang)"
hermes config set providers.sglang-local.base_url "http://127.0.0.1:30000/v1"
hermes config set providers.sglang-local.model "RadixArk/Qwen4-35B-A3B-NVFP4"
hermes config set providers.sglang-local.api_key "local-basalt"
```

Optional CLI alias (`hermes -m qwen4`):

```yaml
model_aliases:
  qwen4:
    model: RadixArk/Qwen4-35B-A3B-NVFP4
    provider: custom
    base_url: http://127.0.0.1:30000/v1
    api_key: local-basalt
```

> **Always use `http://127.0.0.1:30000/v1`, never `http://localhost:30000/v1`.**
> On Windows, `localhost` resolves to IPv6 `::1` first and stalls ~2 seconds per request waiting for IPv6 timeout before falling back to IPv4.

---

## 2. Shared-Port Context-Length Cache Safety

All four Basalt presets (`64K`, `131K`, `256K`, `512K`) share the exact same URL (`http://127.0.0.1:30000/v1`) and model ID (`RadixArk/Qwen4-35B-A3B-NVFP4`) so you never need to change providers in Hermes when switching presets.

Because Hermes caches each model's `n_ctx` in `%LOCALAPPDATA%\hermes\context_length_cache.yaml`, switching from `v073_512k` (`524288`) down to `rc3_hermes_64k` (`65536`) would otherwise leave a stale `524288` entry and delay compression past the server's actual context window.

**Both `control-panel/dashboard.py` AND `wsl-scripts/basalt-start.sh` automatically strip `@http://127.0.0.1:30000/v1:` from `context_length_cache.yaml` on every preset start**, forcing Hermes to re-probe Basalt's live `/v1/models` (`meta.n_ctx`) on the next turn.

---

## 3. Recommended Subagent & Compression Tuning

For running 2–4 concurrent subagents on Basalt's 8-slot engine:

```bash
hermes config set delegation.independent_completions true
hermes config set delegation.max_concurrent_children 4
hermes config set delegation.max_iterations 60
hermes config set delegation.child_timeout_seconds 300
hermes config set compression.threshold 0.75
```

- `child_timeout_seconds: 300` is an **inactivity** guard (not a total wall-clock cap), keeping long coding subagents alive while catching stuck loops.
- `compression.threshold: 0.75` keeps multi-turn context safely inside the active preset window (`64K`–`512K`).

---

## 4. Vision, Video & Audio Capabilities

| Modality | Handled By | Status |
|---|---|---|
| **Images** | Basalt `--vision dynamic` (in-pack `vision/mmproj`) | Native (`/v1/models` advertises `"image"`) |
| **Video (frames)** | Basalt `--vision dynamic` + WSL FFmpeg 8 | Native (`/v1/models` advertises `"video"`, up to 12,288 image tokens) |
| **Audio (native LLM)** | Qwen4-35B-A3B | **Not supported by model** (VLM only; video audio tracks are ignored) |
| **Voice I/O (STT + TTS)** | Hermes Desktop (`stt` + `tts` + `voice`) | Enabled in Hermes (`tts.provider: edge` free Neural TTS; `stt.enabled: true` with Nous Portal Whisper or offline local `faster-whisper`) |

Keep `auxiliary.vision.provider: auto` in Hermes so cloud models still have vision available whenever **Gaming Mode** has WSL shut down.
