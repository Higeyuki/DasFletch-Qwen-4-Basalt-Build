# RTX 5090 Benchmarks & Verification Audit

All numbers below were measured on the reference machine (**RTX 5090 32 GB**, **Ryzen 7 9800X3D**, **64 GB DDR5-6400**, **WSL 2 Ubuntu `memory=48GB`**) against `http://127.0.0.1:30000/v1/chat/completions` on a quiet server with `temperature=0.0`, `reasoning_effort="none"`, streaming with `include_usage=True`, `--mmap-experts`, and `--ple-io ram`.

- **Decode tok/s** = `completion_tokens / (total_time - ttft)` (client-side streaming measurement)
- **e2e tok/s** = `completion_tokens / total_time` (includes TTFT and HTTP overhead)
- **Swarm (`c=4`, `c=8`)** = `sum(completion_tokens) / wall_clock_seconds` across concurrent threads submitting distinct coding tasks (512 output tokens each)

---

## 1. Apples-to-Apples Engine & LoRA Matrix (64K × 8, INT8 KV)

Isolates pure engine differences (`rc3_64k` vs `v073_64k`) and pure Hermes LoRA overhead (`rc3_64k` vs `rc3_hermes_64k`) with identical context size, slot count, and KV precision:

| Preset | `c=1` Prose-256 (TTFT) | `c=1` Code-512 (TTFT) | `c=4` Swarm (e2e) | `c=8` Swarm (e2e) | WSL RAM Used (Avail) | `VmLck` | 10-Case Tool Eval |
|---|---|---|---|---|---|---|---|
| **`rc3_64k`** (RC3 base) | 344.3 tok/s *(67 ms)* | 705.9 tok/s *(89 ms)* | 826.4 tok/s | 983.0 tok/s | 27.4 / 47.0 GiB *(19.6)* | 20.27 GiB | 10/10 |
| **`rc3_hermes_64k`** (RC3 + LoRA) | **359.2 tok/s** *(59 ms)* | **730.1 tok/s** *(68 ms)* | **833.9 tok/s** | 981.8 tok/s | 27.4 / 47.0 GiB *(19.6)* | 20.27 GiB | 10/10 |
| **`v073_64k`** (v0.7.3 base) | 255.7 tok/s *(105 ms)* | 623.7 tok/s *(132 ms)* | 810.8 tok/s | **1,044.6 tok/s** | 26.8 / 47.0 GiB *(20.3)* | 0 KiB* | 10/10 |

*\*Upstream `v0.7.3` maps the PLE table differently so `/proc/<pid>/status` reports `VmLck=0`, though it runs with ~20 GiB free WSL RAM and emits no `mlock failed` warning.*

### Takeaways
1. **Single-stream speed (`c=1`):** RC3 (`e5b12041` + `q80p_2048=1`) beats `v0.7.3` by **+35% on prose** (`344` vs `256 tok/s`) and **+13% on code** (`706` vs `624 tok/s`), with lower TTFT.
2. **8-stream saturation (`c=8`):** `v0.7.3` pulls ahead by **+6%** (`1,045` vs `983 tok/s`) due to batched DFlash 2 CUDA graphs.
3. **Hermes LoRA overhead:** Zero penalty — merged into base weights at load time, slightly improving draft acceptance on these prompts (`730` vs `706 tok/s` code, `359` vs `344 tok/s` prose).

---

## 2. Long-Context & High-Concurrency Presets

Tested with both short prompts and a **23,808-token telemetry-log prompt** (256-token code output):

| Preset | Context × Slots | KV | Post-24K VRAM | `c=1` Prose | `c=1` Code | `c=4` Swarm | `c=8` Swarm | 24K Prefill (TTFT) | 24K Decode |
|---|---|---|---|---|---|---|---|---|---|
| `rc3_hermes_64k` | 64K × 8 | INT8 | 27.4 / 32.6 GiB | 359.2 tok/s | **730.1 tok/s** | **833.9 tok/s** | 981.8 tok/s | 14,156 tok/s *(1.68 s)* | **593.8 tok/s** |
| `rc3_hermes_131k` | 131K × 8 | INT8 | 27.5 / 32.6 GiB | 313.8 tok/s | 700.4 tok/s | 781.6 tok/s | — | 8,797 tok/s *(2.71 s)* | 592.8 tok/s |
| `v073_256k` | 256K × 8 | NVFP4 | 27.7 / 32.6 GiB | 242.5 tok/s | 551.7 tok/s | 789.2 → 816.3* | 987.6 tok/s | 18,198 tok/s *(1.31 s)* | 503.9 tok/s |
| `v073_512k` | **512K × 8** | NVFP4 | 27.6 / 32.6 GiB | 240.6 tok/s | 542.7 tok/s | 802.9 tok/s | **1,028.1 tok/s** | **18,512 tok/s** *(1.29 s)* | 506.1 tok/s |

*\*`v073_256k` `c=4` was run twice consecutively to check variance: run #1 `789.2 tok/s` (`232 ms` avg TTFT), run #2 `816.3 tok/s` (`86 ms` avg TTFT with warm prompt cache).*

### Takeaways
- **`v0.7.3` NVFP4 KV dominates long-prompt prefill:** Both `v073_256k` and `v073_512k` ingest ~24K tokens at **18.2K–18.5K tok/s (~1.3 s TTFT)** — roughly **1.3–2.1× faster prefill** than RC3 — while fitting half a million tokens of elastic KV capacity inside 27.6 GiB VRAM.
- **Preset recommendation:**
  - Use **`rc3_hermes_64k`** (or `131k`) for interactive coding, chat, and 1–4 subagent workflows.
  - Use **`v073_256k`** or **`v073_512k`** for massive repo contexts, long-running multi-turn sessions, or 8-agent swarms.

---

## 3. Memory Optimization (`--resident-experts` vs `--mmap-experts`)

Inspecting `/proc/<pid>/smaps` on `rc3_hermes_64k` revealed why WSL RAM initially sat at 42–43 GiB / 47 GiB:

| VMA | `--resident-experts` | `--mmap-experts` |
|---|---|---|
| PLE n-gram table (`--ple-io ram`) | 20.27 GiB anon (unlocked; `mlock failed`) | 20.27 GiB anon (**page-locked via `basalt-launch`**) |
| Host-RAM expert copy | **15.03 GiB anon (redundant on 32 GB GPU)** | **0 GiB** (all 10,240 experts already resident in VRAM) |
| **Total WSL RAM used** | **42–43 / 47 GiB (89%)** | **26–27 / 47 GiB (57%, 20 GiB free)** |
| `c=1` Code decode | 695.1 tok/s | **730.1 tok/s** |

---

## 4. Vision & Video Verification (`--vision dynamic` + FFmpeg 8)

Tested on `rc3_hermes_64k` (`pid=19095`) and verified loaded on `v073_256k`:

| Test | Input | Result | Latency |
|---|---|---|---|
| Image (`image_url`, PNG) | 256×128 red-left / blue-right PNG | *"The left half of the image is red and the right half is blue."* | 1.70 s (cold encode) |
| Video (`video_url`, MP4) | 3 s H.264 clip (1.5 s green → 1.5 s yellow) | *"The video starts with green and changes to yellow."* | 0.74 s |
| Post-vision text Code-512 | Standard 512-token coding prompt | **733.0 tok/s** decode (664.8 tok/s e2e) | 0.77 s |

Standing VRAM increase from `--vision dynamic`: **0 MiB** (borrows expert-cache slots transiently during media encode and refills them afterward).

---

## 5. OpenAI Tool-Calling Eval & Honest Caveats

- **10-case OpenAI function-calling suite** (`rc3_64k`, `rc3_hermes_64k`, `v073_64k`): tested simple tool call, typed integer args, glob search, parallel 2× reads, parallel mixed tools, nested object + enum + boolean + array schema, negative no-tool math, unavailable-tool refusal, integer shell timeout, and post-tool multi-turn synthesis. **All three scored 10/10.**
- **Caveats:**
  - Passing 10/10 on a 10-case synthetic eval confirms **no regressions** from the Hermes LoRA, but does **not** prove how much the LoRA improves long-horizon multi-turn agentic trajectories compared to the base model.
  - Long-context tests above used **~24K tokens**, not full 256K/512K saturation; 512K VRAM/speed behavior near full fill has not been stress-tested here.
  - No live LM Studio GGUF benchmark was recorded on this machine for direct comparison; SGLang NVFP4 + DFlash 2 reached ~358–393 tok/s single-stream code in earlier tests on the same hardware before switching to Basalt.
