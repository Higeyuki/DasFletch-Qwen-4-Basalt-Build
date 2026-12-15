import collections
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "models.json"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# Fast zero-overhead Windows host CPU & RAM monitor via ctypes
class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint32),
        ("dwMemoryLoad", ctypes.c_uint32),
        ("ullTotalPhys", ctypes.c_uint64),
        ("ullAvailPhys", ctypes.c_uint64),
        ("ullTotalPageFile", ctypes.c_uint64),
        ("ullAvailPageFile", ctypes.c_uint64),
        ("ullTotalVirtual", ctypes.c_uint64),
        ("ullAvailVirtual", ctypes.c_uint64),
        ("ullAvailExtendedVirtual", ctypes.c_uint64),
    ]


_cpu_lock = threading.Lock()
_prev_cpu = None
_last_cpu_pct = 0.0

_hist_lock = threading.Lock()
_gpu_util_hist = collections.deque([0] * 60, maxlen=60)
_gpu_pwr_hist = collections.deque([0.0] * 60, maxlen=60)
_gpu_temp_hist = collections.deque([0] * 60, maxlen=60)
_tps_hist = collections.deque([0.0] * 60, maxlen=60)

# Cache slower WSL shell check slightly so 1.5s UI ticks stay snappy
_wsl_cache_lock = threading.Lock()
_wsl_cache = {"ts": 0.0, "wsl_up": False, "server": None, "wsl_ram": None, "logs": ""}


def _ft_to_int(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def get_host_stats():
    global _prev_cpu, _last_cpu_pct
    mem = _MEMORYSTATUSEX()
    mem.dwLength = ctypes.sizeof(_MEMORYSTATUSEX)
    ram_total_gb = 0.0
    ram_used_gb = 0.0
    ram_pct = 0
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
        ram_total_gb = mem.ullTotalPhys / (1024 ** 3)
        ram_used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / (1024 ** 3)
        ram_pct = int(mem.dwMemoryLoad)

    idle, kernel, user = _FILETIME(), _FILETIME(), _FILETIME()
    if ctypes.windll.kernel32.GetSystemTimes(
        ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user)
    ):
        cur = (_ft_to_int(idle), _ft_to_int(kernel), _ft_to_int(user))
        with _cpu_lock:
            if _prev_cpu is not None:
                d_idle = cur[0] - _prev_cpu[0]
                d_total = (cur[1] - _prev_cpu[1]) + (cur[2] - _prev_cpu[2])
                if d_total > 0:
                    _last_cpu_pct = round(max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0)), 1)
            _prev_cpu = cur
            cpu_pct = _last_cpu_pct
    else:
        cpu_pct = 0.0

    return {
        "cpu_pct": cpu_pct,
        "ram_used_gb": round(ram_used_gb, 1),
        "ram_total_gb": round(ram_total_gb, 1),
        "ram_pct": ram_pct,
    }


def load_config():
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def run_win(cmd, timeout=15):
    try:
        r = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
        return r.returncode, r.stdout.strip(), r.stderr.strip()
    except Exception as e:
        return 1, "", str(e)


def is_wsl_running(distro="Ubuntu"):
    code, out, _ = run_win(["wsl", "--list", "--running", "--quiet"], timeout=4)
    if code != 0:
        return False
    cleaned = out.replace("\x00", "")
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    return any(ln.lower() == distro.lower() for ln in lines)


def run_wsl(distro, bash_cmd, timeout=30):
    return run_win(["wsl", "-d", distro, "--", "bash", "-c", bash_cmd], timeout=timeout)


def _safe_float(s, default=0.0):
    try:
        return float(s)
    except Exception:
        return default


def _safe_int(s, default=0):
    try:
        return int(float(s))
    except Exception:
        return default


def get_gpu_stats():
    code, out, err = run_win(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.used,memory.total,memory.free,temperature.gpu,utilization.gpu,utilization.memory,power.draw,power.limit,fan.speed,clocks.gr,clocks.mem",
            "--format=csv,noheader,nounits",
        ],
        timeout=4,
    )
    if code != 0 or not out:
        return {"ok": False, "error": err or "nvidia-smi unavailable"}
    parts = [p.strip() for p in out.splitlines()[0].split(",")]
    if len(parts) < 12:
        return {"ok": False, "error": f"unexpected output: {out}"}
    vram_used = _safe_int(parts[1])
    vram_total = max(1, _safe_int(parts[2], 1))
    power_w = round(_safe_float(parts[7]), 1)
    power_limit = max(1.0, round(_safe_float(parts[8], 600.0), 0))
    return {
        "ok": True,
        "name": parts[0],
        "vram_used_mb": vram_used,
        "vram_total_mb": vram_total,
        "vram_free_mb": _safe_int(parts[3]),
        "vram_pct": round((vram_used / vram_total) * 100.0, 1),
        "temp_c": _safe_int(parts[4]),
        "util_pct": _safe_int(parts[5]),
        "mem_util_pct": _safe_int(parts[6]),
        "power_w": power_w,
        "power_limit_w": power_limit,
        "power_pct": round((power_w / power_limit) * 100.0, 1),
        "fan_pct": _safe_int(parts[9]),
        "sm_clock_mhz": _safe_int(parts[10]),
        "mem_clock_mhz": _safe_int(parts[11]),
    }


def fetch_basalt_metrics(port=30000):
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{port}/metrics")
        with urllib.request.urlopen(req, timeout=1.2) as r:
            raw = json.loads(r.read().decode("utf-8"))
        live = raw.get("live") or {}
        engine = raw.get("engine") or {}
        totals = raw.get("totals") or {}
        best = raw.get("best") or {}
        hw = raw.get("hardware") or {}
        hist = raw.get("history") or {}
        hw_gpu = (hw.get("gpus") or [{}])[0]

        reqs = []
        for rq in (raw.get("requests") or [])[:10]:
            p_tok = rq.get("prompt_tokens") or 0
            reused = rq.get("reused") or 0
            offered = rq.get("drafts_offered") or 0
            accepted = rq.get("drafts_accepted") or 0
            reqs.append(
                {
                    "id": rq.get("id", ""),
                    "slot": rq.get("slot", 0),
                    "prompt_tokens": p_tok,
                    "reused": reused,
                    "cache_pct": round((reused / p_tok) * 100.0, 1) if p_tok > 0 else 0.0,
                    "output_tokens": rq.get("output_tokens") or 0,
                    "decode_tok_s": round(rq.get("decode_tok_s") or 0.0, 1),
                    "ttft_s": round(rq.get("ttft_s") or 0.0, 2),
                    "draft_len": round(rq.get("draft_len") or 0.0, 2),
                    "accept_pct": round((accepted / offered) * 100.0, 0) if offered > 0 else 0,
                    "duration_s": round(rq.get("duration_s") or 0.0, 1),
                }
            )

        vparts = hw_gpu.get("vram_parts") or {}
        emap = raw.get("experts_map") or {}
        emap_recent = [round(float(x or 0.0), 2) for x in (emap.get("recent") or [])[:640]]
        return {
            "ok": True,
            "experts": {
                "total": emap.get("total") or engine.get("expert_total") or 10240,
                "resident": engine.get("expert_slots") or 10240,
                "active": sum(1 for x in emap_recent if x > 0.0),
                "recent": emap_recent,
            },
            "engine": {
                "model": engine.get("model", ""),
                "version": engine.get("version", ""),
                "commit": engine.get("commit", ""),
                "kv": engine.get("kv", ""),
                "max_context": engine.get("max_context", 0),
                "batch_slots": engine.get("batch_slots", 8),
                "spec": engine.get("spec", 0),
            },
            "live": {
                "state": live.get("state", "idle"),
                "phase": live.get("phase") or "",
                "tok_s": round(live.get("tok_s") or 0.0, 1),
                "prefill_tok_s_mean": round(live.get("prefill_tok_s_mean") or 0.0, 0),
                "slots_active": (live.get("slots") or {}).get("active", 0),
                "slots_total": (live.get("slots") or {}).get("total", engine.get("batch_slots", 8)),
                "queue_depth": (live.get("slots") or {}).get("queue_depth", 0),
                "prompt_tokens": live.get("prompt_tokens") or 0,
                "generated": live.get("generated") or 0,
                "elapsed_s": round(live.get("elapsed_s") or 0.0, 1),
            },
            "best": {
                "decode_tok_s": round((best.get("decode") or {}).get("tok_s") or 0.0, 1),
                "prefill_tok_s": round((best.get("prefill") or {}).get("tok_s") or 0.0, 0),
            },
            "totals": {
                "requests": totals.get("requests") or 0,
                "prompt": totals.get("prompt") or 0,
                "reused": totals.get("reused") or 0,
                "written": totals.get("written") or 0,
                "cache_pct": round((totals.get("reused", 0) / totals.get("prompt", 1)) * 100.0, 1)
                if totals.get("prompt", 0) > 0
                else 0.0,
            },
            "vram_parts_gb": {
                "experts": round((vparts.get("experts") or 0) / (1024 ** 3), 2),
                "kv": round((vparts.get("kv") or 0) / (1024 ** 3), 2),
                "other": round((vparts.get("other") or 0) / (1024 ** 3), 2),
            },
            "pcie": {
                "gen": hw_gpu.get("pcie_gen", 5),
                "width": hw_gpu.get("pcie_width", 16),
                "rx_mb": round(hw_gpu.get("pcie_rx_mb") or 0.0, 1),
                "tx_mb": round(hw_gpu.get("pcie_tx_mb") or 0.0, 1),
            },
            "history": {
                "tok_s": [round(x or 0.0, 1) for x in (hist.get("tok_s") or [])[-60:]],
                "gpu_util": [int(x or 0) for x in ((hist.get("gpus") or [{}])[0].get("util") or [])[-60:]],
                "gpu_power": [round(x or 0.0, 1) for x in ((hist.get("gpus") or [{}])[0].get("power") or [])[-60:]],
            },
            "requests": reqs,
        }
    except Exception:
        return {"ok": False}


def get_wsl_state(distro, port):
    now = time.time()
    with _wsl_cache_lock:
        if now - _wsl_cache["ts"] < 2.2 and _wsl_cache["server"] is not None:
            return (
                _wsl_cache["wsl_up"],
                dict(_wsl_cache["server"]),
                dict(_wsl_cache["wsl_ram"]),
                _wsl_cache["logs"],
            )

    wsl_up = is_wsl_running(distro)
    server = {"running": False, "healthy": False, "mode": "none", "pid": 0, "port": port}
    wsl_ram = {"used_mb": 0, "total_mb": 0, "pct": 0.0}
    logs = ""

    if wsl_up:
        code, out, _ = run_wsl(
            distro,
            "~/llm/unified-status.sh; echo '---RAM---'; free -m; echo '---LOG---'; tail -n 80 ~/llm/active.log 2>/dev/null || true",
            timeout=8,
        )
        if code == 0 and out:
            sections = out.split("---RAM---")
            for kv in sections[0].strip().split():
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    if k in ("running", "healthy"):
                        server[k] = v.lower() == "true"
                    elif k in ("pid", "port"):
                        server[k] = _safe_int(v)
                    elif k == "mode":
                        server[k] = v
            if len(sections) > 1:
                ram_and_log = sections[1].split("---LOG---")
                for line in ram_and_log[0].splitlines():
                    if line.startswith("Mem:"):
                        parts = line.split()
                        if len(parts) >= 3:
                            tot = max(1, _safe_int(parts[1], 1))
                            used = _safe_int(parts[2])
                            wsl_ram["total_mb"] = tot
                            wsl_ram["used_mb"] = used
                            wsl_ram["pct"] = round((used / tot) * 100.0, 1)
                        break
                if len(ram_and_log) > 1:
                    logs = ram_and_log[1].lstrip("\n")

    with _wsl_cache_lock:
        _wsl_cache.update(
            {"ts": time.time(), "wsl_up": wsl_up, "server": server, "wsl_ram": wsl_ram, "logs": logs}
        )
    return wsl_up, server, wsl_ram, logs


def invalidate_wsl_cache():
    with _wsl_cache_lock:
        _wsl_cache["ts"] = 0.0


def clear_hermes_local_ctx_cache(port=30000):
    """Drop cached context_length for 127.0.0.1:<port> so Hermes re-probes n_ctx after preset switches."""
    cache_file = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "context_length_cache.yaml"
    if not cache_file.is_file():
        return
    try:
        needle = f"@http://127.0.0.1:{port}/v1:"
        kept = [ln for ln in cache_file.read_text(encoding="utf-8").splitlines() if needle not in ln]
        cache_file.write_text("\n".join(kept) + "\n", encoding="utf-8")
    except Exception:
        pass


def get_status():
    cfg = load_config()
    distro = cfg.get("wsl_distro", "Ubuntu")
    port = cfg.get("port", 30000)

    gpu = get_gpu_stats()
    host = get_host_stats()
    wsl_up, server, wsl_ram, logs = get_wsl_state(distro, port)

    metrics = fetch_basalt_metrics(port) if (wsl_up and server.get("running")) else {"ok": False}

    with _hist_lock:
        _gpu_util_hist.append(gpu["util_pct"] if gpu.get("ok") else 0)
        _gpu_pwr_hist.append(gpu["power_w"] if gpu.get("ok") else 0.0)
        _gpu_temp_hist.append(gpu["temp_c"] if gpu.get("ok") else 0)
        live_tps = metrics["live"]["tok_s"] if metrics.get("ok") else 0.0
        _tps_hist.append(live_tps)
        fallback_hist = {
            "tok_s": list(_tps_hist),
            "gpu_util": list(_gpu_util_hist),
            "gpu_power": list(_gpu_pwr_hist),
        }

    if metrics.get("ok") and len(metrics["history"].get("tok_s", [])) >= 10:
        chart_hist = metrics["history"]
    else:
        chart_hist = fallback_hist

    return {
        "gpu": gpu,
        "host": host,
        "wsl_running": wsl_up,
        "wsl_ram": wsl_ram,
        "server": server,
        "metrics": metrics,
        "chart_history": chart_hist,
        "logs": logs,
        "models": cfg.get("models", []),
        "endpoint": f"http://127.0.0.1:{port}/v1",
        "basalt_ui": f"http://127.0.0.1:{port}/",
    }


HTML_PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>RTX 5090 · AI Command Center</title>
<style>
  :root {
    --bg: #070a10;
    --surface: #0e131d;
    --surface-2: #141b28;
    --border: rgba(255,255,255,0.08);
    --border-hi: rgba(255,255,255,0.16);
    --text: #eef2f8;
    --muted: #8895aa;
    --dim: #556175;
    --green: #34d399;
    --cyan: #38bdf8;
    --violet: #a78bfa;
    --amber: #fbbf24;
    --rose: #fb7185;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: var(--bg); color: var(--text); }
  body {
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, Roboto, sans-serif;
    background-image:
      radial-gradient(900px 420px at 15% -10%, rgba(52,211,153,0.08), transparent 60%),
      radial-gradient(800px 420px at 90% -15%, rgba(167,139,250,0.09), transparent 60%);
    min-height: 100vh;
    padding: 20px 24px 36px;
  }
  .wrap { max-width: 1320px; margin: 0 auto; }
  .mono { font-family: ui-monospace, "Cascadia Code", "SF Mono", Consolas, monospace; font-variant-numeric: tabular-nums; }
  .num { font-variant-numeric: tabular-nums; }

  header {
    display: flex; justify-content: space-between; align-items: center; gap: 16px;
    flex-wrap: wrap; margin-bottom: 18px; padding-bottom: 16px;
    border-bottom: 1px solid var(--border);
  }
  .brand { display: flex; align-items: center; gap: 12px; flex-wrap: wrap; }
  .logo {
    width: 36px; height: 36px; border-radius: 10px;
    background: linear-gradient(135deg, rgba(52,211,153,0.22), rgba(56,189,248,0.22));
    border: 1px solid rgba(52,211,153,0.35);
    display: grid; place-items: center; font-weight: 800; font-size: 13px; color: var(--green);
    box-shadow: 0 0 24px rgba(52,211,153,0.14);
  }
  h1 { margin: 0; font-size: 18px; font-weight: 700; letter-spacing: -0.02em; }
  .subtitle { font-size: 12px; color: var(--muted); margin-top: 2px; }
  .pill {
    display: inline-flex; align-items: center; gap: 7px;
    font-size: 12px; font-weight: 600; padding: 5px 11px; border-radius: 999px;
    border: 1px solid var(--border); background: var(--surface);
  }
  .dot { width: 8px; height: 8px; border-radius: 50%; background: var(--dim); }
  .pill.gen { border-color: rgba(52,211,153,0.45); background: rgba(52,211,153,0.12); color: var(--green); }
  .pill.gen .dot { background: var(--green); box-shadow: 0 0 10px var(--green); animation: pulse 1.2s infinite; }
  .pill.ready { border-color: rgba(56,189,248,0.4); background: rgba(56,189,248,0.1); color: var(--cyan); }
  .pill.ready .dot { background: var(--cyan); }
  .pill.loading { border-color: rgba(251,191,36,0.45); background: rgba(251,191,36,0.12); color: var(--amber); }
  .pill.loading .dot { background: var(--amber); animation: pulse 1s infinite; }
  .pill.gaming { border-color: rgba(167,139,250,0.45); background: rgba(167,139,250,0.12); color: var(--violet); }
  .pill.gaming .dot { background: var(--violet); }
  @keyframes pulse { 0%,100% { opacity: 1; transform: scale(1); } 50% { opacity: .45; transform: scale(0.85); } }

  .actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  button, a.btn {
    cursor: pointer; border: 1px solid var(--border); background: var(--surface-2); color: var(--text);
    padding: 8px 13px; border-radius: 9px; font-size: 12.5px; font-weight: 600;
    text-decoration: none; display: inline-flex; align-items: center; gap: 6px;
    transition: all .15s ease;
  }
  button:hover, a.btn:hover { border-color: var(--border-hi); background: #1c2536; }
  button:disabled { opacity: .45; cursor: not-allowed; }
  button.primary { background: linear-gradient(180deg, #10b981, #059669); border-color: rgba(52,211,153,0.5); color: #04130e; }
  button.primary:hover { filter: brightness(1.08); }
  button.stop { border-color: rgba(251,113,133,0.35); color: #fda4af; }
  button.stop:hover { background: rgba(251,113,133,0.14); border-color: rgba(251,113,133,0.55); }
  button.gaming {
    background: linear-gradient(180deg, #7c3aed, #6d28d9); border-color: rgba(167,139,250,0.55); color: #f5f3ff;
    box-shadow: 0 4px 18px rgba(124,58,237,0.22);
  }
  button.gaming:hover { filter: brightness(1.1); }
  button.sm { padding: 5px 10px; font-size: 11.5px; border-radius: 7px; }

  .card {
    background: linear-gradient(180deg, rgba(20,27,40,0.86), rgba(13,18,28,0.92));
    border: 1px solid var(--border); border-radius: 14px; padding: 16px 18px;
    box-shadow: 0 8px 28px rgba(0,0,0,0.28);
  }
  .kicker {
    font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em;
    color: var(--muted); display: flex; justify-content: space-between; align-items: center;
    margin-bottom: 10px;
  }
  .hero-grid { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px; margin-bottom: 14px; }
  .charts-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin-bottom: 14px; }
  .work-grid { display: grid; grid-template-columns: 1.05fr 1.25fr; gap: 14px; margin-bottom: 14px; }
  @media (max-width: 1120px) { .hero-grid { grid-template-columns: repeat(2, 1fr); } .work-grid, .charts-grid { grid-template-columns: 1fr; } }
  @media (max-width: 640px) { .hero-grid { grid-template-columns: 1fr; } }

  .big-row { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; }
  .big { font-size: 30px; font-weight: 750; letter-spacing: -0.03em; line-height: 1.05; }
  .unit { font-size: 13px; font-weight: 500; color: var(--muted); margin-left: 3px; }
  .meta { font-size: 12px; color: var(--muted); margin-top: 8px; line-height: 1.45; }
  .meta strong { color: var(--text); font-weight: 600; }

  .ring-wrap { display: flex; align-items: center; gap: 14px; }
  .ring { width: 68px; height: 68px; flex: 0 0 68px; position: relative; }
  .ring svg { width: 68px; height: 68px; transform: rotate(-90deg); }
  .ring .pct-label {
    position: absolute; inset: 0; display: grid; place-items: center;
    font-size: 15px; font-weight: 700;
  }

  .bar { height: 8px; background: rgba(255,255,255,0.06); border-radius: 999px; overflow: hidden; display: flex; margin-top: 10px; }
  .seg { height: 100%; transition: width .35s ease; }
  .seg.green { background: linear-gradient(90deg, #10b981, #34d399); }
  .seg.cyan { background: linear-gradient(90deg, #0ea5e9, #38bdf8); }
  .seg.violet { background: linear-gradient(90deg, #7c3aed, #a78bfa); }
  .seg.amber { background: linear-gradient(90deg, #d97706, #fbbf24); }
  .seg.rose { background: linear-gradient(90deg, #e11d48, #fb7185); }

  .mini-bars { display: grid; gap: 7px; margin-top: 10px; }
  .mini-row { display: grid; grid-template-columns: 74px 1fr 44px; align-items: center; gap: 8px; font-size: 11.5px; color: var(--muted); }
  .mini-row .bar { margin: 0; height: 6px; }
  .mini-row .r { text-align: right; color: var(--text); font-weight: 600; }

  .slots-row { display: flex; gap: 5px; margin-top: 10px; }
  .slot-pip { flex: 1; height: 8px; border-radius: 4px; background: rgba(255,255,255,0.07); transition: all .25s ease; }
  .slot-pip.on { background: var(--green); box-shadow: 0 0 10px rgba(52,211,153,0.55); }

  .legend { display: flex; gap: 12px; flex-wrap: wrap; margin-top: 8px; font-size: 11px; color: var(--muted); }
  .legend span { display: inline-flex; align-items: center; gap: 5px; }
  .sw { width: 8px; height: 8px; border-radius: 2px; display: inline-block; }

  .chart-box { width: 100%; height: 138px; position: relative; margin-top: 4px; }
  .chart-box svg { width: 100%; height: 100%; display: block; overflow: visible; }

  .strip {
    display: flex; align-items: center; justify-content: space-between; gap: 16px; flex-wrap: wrap;
    padding: 12px 18px; margin-bottom: 14px;
  }
  .stat-chips { display: flex; gap: 22px; flex-wrap: wrap; }
  .chip .cl { font-size: 10.5px; text-transform: uppercase; letter-spacing: .07em; color: var(--muted); }
  .chip .cv { font-size: 15px; font-weight: 700; margin-top: 2px; }
  .ep-box { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  code {
    background: rgba(255,255,255,0.06); border: 1px solid var(--border);
    padding: 5px 9px; border-radius: 7px; font-size: 12px; color: var(--cyan);
  }

  .preset {
    display: flex; justify-content: space-between; align-items: center; gap: 12px;
    padding: 12px 14px; border-radius: 10px; border: 1px solid var(--border);
    background: rgba(255,255,255,0.02); margin-bottom: 8px; transition: .15s;
  }
  .preset:last-child { margin-bottom: 0; }
  .preset.active { border-color: rgba(52,211,153,0.45); background: rgba(52,211,153,0.06); }
  .preset-title { font-size: 13.5px; font-weight: 650; display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
  .tag {
    font-size: 10.5px; font-weight: 650; padding: 2px 7px; border-radius: 6px;
    background: rgba(56,189,248,0.14); color: var(--cyan);
  }
  .tag.live { background: rgba(52,211,153,0.18); color: var(--green); }
  .preset-desc { font-size: 11.8px; color: var(--muted); margin-top: 4px; line-height: 1.4; }

  table { width: 100%; border-collapse: collapse; font-size: 12px; }
  th {
    text-align: left; font-size: 10.5px; text-transform: uppercase; letter-spacing: .06em;
    color: var(--muted); padding: 6px 8px; border-bottom: 1px solid var(--border); font-weight: 650;
  }
  td { padding: 7px 8px; border-bottom: 1px solid rgba(255,255,255,0.04); color: #d6deeb; }
  tr:last-child td { border-bottom: none; }
  td.r, th.r { text-align: right; }
  .tps-hi { color: var(--green); font-weight: 700; }
  .tps-mid { color: var(--cyan); font-weight: 650; }
  .empty { padding: 26px; text-align: center; color: var(--muted); font-size: 12.5px; }

  details summary { cursor: pointer; list-style: none; user-select: none; }
  details summary::-webkit-details-marker { display: none; }
  pre {
    background: #05070b; border: 1px solid var(--border); border-radius: 10px; padding: 12px 14px;
    font-size: 11.5px; line-height: 1.5; max-height: 240px; overflow: auto;
    white-space: pre-wrap; margin: 10px 0 0; color: #b9c4d6;
  }
  .toast { font-size: 12px; color: var(--cyan); min-height: 16px; margin-top: 8px; }
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="brand">
      <div class="logo">5090</div>
      <div>
        <h1>RTX 5090 · AI Command Center</h1>
        <div class="subtitle" id="hw-subtitle">Blackwell SM120 · Basalt NVFP4 + DFlash2 · WSL 2 Ubuntu</div>
      </div>
      <span id="status-pill" class="pill"><span class="dot"></span><span id="status-text">Connecting...</span></span>
    </div>
    <div class="actions">
      <a id="basalt-link" class="btn" href="http://127.0.0.1:30000/" target="_blank" style="display:none;">Basalt Stats ↗</a>
      <button class="stop" onclick="doAction('/api/stop')">Stop Model</button>
      <button class="gaming" onclick="doAction('/api/gaming-mode')" title="Stops local LLM and shuts down WSL 2 to hand 100% of VRAM and 48 GB RAM back to Windows">Gaming Mode (Shutdown WSL)</button>
    </div>
  </header>

  <div class="hero-grid">
    <div class="card">
      <div class="kicker">
        <span>Decode Throughput</span>
        <span id="phase-badge" class="mono" style="color:var(--green)">IDLE</span>
      </div>
      <div class="big-row">
        <div class="big num" id="live-tps">0.0<span class="unit">tok/s</span></div>
        <div class="mono" style="font-size:12px; color:var(--muted)" id="slots-txt">0 / 8 slots</div>
      </div>
      <div class="slots-row" id="slots-pips"></div>
      <div class="meta">
        Peak: <strong class="mono" id="best-tps">—</strong> · Prefill: <strong class="mono" id="prefill-tps">—</strong>
      </div>
    </div>

    <div class="card">
      <div class="kicker">
        <span>RTX 5090 Load</span>
        <span class="mono" id="gpu-clocks">—</span>
      </div>
      <div class="ring-wrap">
        <div class="ring">
          <svg viewBox="0 0 68 68">
            <circle cx="34" cy="34" r="28" fill="none" stroke="rgba(255,255,255,0.08)" stroke-width="6"/>
            <circle id="gpu-ring" cx="34" cy="34" r="28" fill="none" stroke="#a78bfa" stroke-width="6"
                    stroke-linecap="round" stroke-dasharray="175.93" stroke-dashoffset="175.93"/>
          </svg>
          <div class="pct-label mono" id="gpu-util-pct">0%</div>
        </div>
        <div style="flex:1; min-width:0;">
          <div class="mini-bars" style="margin-top:0;">
            <div class="mini-row">
              <span>Mem Ctrl</span>
              <div class="bar"><div id="mem-ctrl-bar" class="seg cyan" style="width:0%"></div></div>
              <span class="r mono" id="mem-ctrl-pct">0%</span>
            </div>
            <div class="mini-row">
              <span>Power</span>
              <div class="bar"><div id="pwr-bar" class="seg amber" style="width:0%"></div></div>
              <span class="r mono" id="pwr-pct">0%</span>
            </div>
            <div class="mini-row">
              <span>Fan</span>
              <div class="bar"><div id="fan-bar" class="seg green" style="width:0%"></div></div>
              <span class="r mono" id="fan-pct">0%</span>
            </div>
          </div>
        </div>
      </div>
      <div class="meta" id="gpu-therm-meta">—</div>
    </div>

    <div class="card">
      <div class="kicker">
        <span>VRAM Usage</span>
        <span class="mono" id="vram-gb-txt">—</span>
      </div>
      <div class="big-row">
        <div class="big num" id="vram-pct">0<span class="unit">%</span></div>
        <div class="mono" style="font-size:12px; color:var(--muted)" id="vram-free-txt">— free</div>
      </div>
      <div class="bar" id="vram-stack">
        <div id="vram-seg-exp" class="seg green" style="width:0%"></div>
        <div id="vram-seg-kv" class="seg cyan" style="width:0%"></div>
        <div id="vram-seg-oth" class="seg violet" style="width:0%"></div>
      </div>
      <div class="legend" id="vram-legend">
        <span><i class="sw" style="background:var(--green)"></i>Experts</span>
        <span><i class="sw" style="background:var(--cyan)"></i>KV Cache</span>
        <span><i class="sw" style="background:var(--violet)"></i>Desktop/Other</span>
      </div>
    </div>

    <div class="card">
      <div class="kicker">
        <span>System &amp; WSL Memory</span>
        <span class="mono" id="cpu-badge">CPU 0%</span>
      </div>
      <div class="big-row">
        <div class="big num" id="host-ram-pct">0<span class="unit">%</span></div>
        <div class="mono" style="font-size:12px; color:var(--muted)" id="host-ram-gb">— / 64 GiB</div>
      </div>
      <div class="mini-bars">
        <div class="mini-row">
          <span>Host CPU</span>
          <div class="bar"><div id="cpu-bar" class="seg cyan" style="width:0%"></div></div>
          <span class="r mono" id="cpu-pct-r">0%</span>
        </div>
        <div class="mini-row">
          <span>WSL RAM</span>
          <div class="bar"><div id="wsl-bar" class="seg violet" style="width:0%"></div></div>
          <span class="r mono" id="wsl-pct-r">0%</span>
        </div>
      </div>
      <div class="meta" id="wsl-meta">—</div>
    </div>
  </div>

  <div class="charts-grid">
    <div class="card">
      <div class="kicker">
        <span>Live Decode Throughput (60s)</span>
        <span class="mono" style="color:var(--green)" id="chart-tps-val">0.0 tok/s</span>
      </div>
      <div class="chart-box" id="chart-tps"></div>
    </div>
    <div class="card">
      <div class="kicker">
        <span>GPU Compute % &amp; Power % (60s)</span>
        <span class="mono" id="chart-gpu-val">Util 0% · Power 0W</span>
      </div>
      <div class="chart-box" id="chart-gpu"></div>
    </div>
  </div>

  <div class="card strip">
    <div class="stat-chips">
      <div class="chip"><div class="cl">Requests</div><div class="cv mono" id="tot-reqs">0</div></div>
      <div class="chip"><div class="cl">Generated</div><div class="cv mono" id="tot-gen">0</div></div>
      <div class="chip"><div class="cl">Prompt Read</div><div class="cv mono" id="tot-prompt">0</div></div>
      <div class="chip"><div class="cl">Prefix Cache Hit</div><div class="cv mono" style="color:var(--green)" id="tot-cache">0%</div></div>
      <div class="chip"><div class="cl">Context Cap</div><div class="cv mono" id="eng-ctx">—</div></div>
    </div>
    <div class="ep-box">
      <code class="mono" id="endpoint">http://127.0.0.1:30000/v1</code>
      <button class="sm" onclick="copyEndpoint()">Copy</button>
      <button class="sm primary" onclick="testPrompt()">Benchmark 256 tok</button>
      <span class="mono" style="font-size:12px; color:var(--green)" id="test-result"></span>
    </div>
  </div>

  <div class="work-grid">
    <div class="card">
      <div class="kicker">
        <span>Basalt Profiles (RTX 5090 · NVFP4 + DFlash2)</span>
        <span class="mono" style="color:var(--dim)">Port 30000</span>
      </div>
      <div id="models-list"></div>
      <div class="toast" id="toast"></div>
    </div>

    <div class="card">
      <div class="kicker">
        <span>Recent Inference Requests</span>
        <span class="mono" id="req-count-sub">Last 10</span>
      </div>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>Slot</th>
              <th class="r">Prompt</th>
              <th class="r">Cache</th>
              <th class="r">Output</th>
              <th class="r">Decode</th>
              <th class="r">TTFT</th>
              <th class="r">DFlash2</th>
            </tr>
          </thead>
          <tbody id="req-tbody">
            <tr><td colspan="7" class="empty">No requests recorded yet.</td></tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>

  <div class="card">
    <details open>
      <summary class="kicker" style="margin-bottom:0;">
        <span>Live Engine Log (~/llm/active.log)</span>
        <span class="mono" style="color:var(--dim)">Click to collapse</span>
      </summary>
      <pre class="mono" id="logs">Waiting for telemetry...</pre>
    </details>
  </div>
</div>

<script>
let busy = false;
const RING_CIRC = 2 * Math.PI * 28;

function fmtNum(n) {
  if (n >= 1e6) return (n / 1e6).toFixed(2) + 'M';
  if (n >= 1e3) return (n / 1e3).toFixed(1) + 'K';
  return String(Math.round(n));
}

function renderAreaChart(elId, series, opts) {
  const el = document.getElementById(elId);
  const W = 560, H = 132, padL = 34, padR = 8, padT = 10, padB = 18;
  const cw = W - padL - padR, ch = H - padT - padB;
  const maxVal = Math.max(opts.minMax || 100, ...series.flatMap(s => s.data)) * 1.08;
  const ticks = [0, maxVal * 0.5, maxVal];

  let grid = ticks.map(v => {
    const y = padT + ch - (v / maxVal) * ch;
    const lbl = opts.unit === '%' ? Math.round(v) + '%' : fmtNum(v);
    return `<line x1="${padL}" y1="${y}" x2="${W-padR}" y2="${y}" stroke="rgba(255,255,255,0.06)" stroke-dasharray="3 3"/>
            <text x="${padL-6}" y="${y+3.5}" text-anchor="end" fill="#64748b" font-size="10" font-family="ui-monospace,monospace">${lbl}</text>`;
  }).join('');

  let defs = '';
  let paths = '';
  series.forEach((s, idx) => {
    const data = s.data && s.data.length ? s.data : [0, 0];
    const step = cw / Math.max(1, data.length - 1);
    const pts = data.map((v, i) => [padL + i * step, padT + ch - (Math.max(0, v) / maxVal) * ch]);
    const line = pts.map((p, i) => (i === 0 ? 'M' : 'L') + p[0].toFixed(1) + ',' + p[1].toFixed(1)).join(' ');
    const area = line + ` L${pts[pts.length-1][0].toFixed(1)},${(padT+ch).toFixed(1)} L${pts[0][0].toFixed(1)},${(padT+ch).toFixed(1)} Z`;
    const gid = `${elId}_g${idx}`;
    defs += `<linearGradient id="${gid}" x1="0" y1="0" x2="0" y2="1">
               <stop offset="0%" stop-color="${s.color}" stop-opacity="${s.fillOpacity ?? 0.30}"/>
               <stop offset="100%" stop-color="${s.color}" stop-opacity="0.0"/>
             </linearGradient>`;
    if (s.fill !== false) paths += `<path d="${area}" fill="url(#${gid})"/>`;
    paths += `<path d="${line}" fill="none" stroke="${s.color}" stroke-width="${s.width || 2}" stroke-linejoin="round"/>`;
    const last = pts[pts.length - 1];
    paths += `<circle cx="${last[0].toFixed(1)}" cy="${last[1].toFixed(1)}" r="3" fill="${s.color}"/>`;
  });

  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><defs>${defs}</defs>${grid}${paths}</svg>`;
}

async function refresh() {
  try {
    const res = await fetch('/api/status');
    const d = await res.json();
    const m = d.metrics || {};
    const g = d.gpu || {};
    const h = d.host || {};

    const pill = document.getElementById('status-pill');
    const stxt = document.getElementById('status-text');
    const bLink = document.getElementById('basalt-link');
    if (d.server.healthy) {
      bLink.style.display = d.server.mode.startsWith('basalt') ? 'inline-flex' : 'none';
      if (m.ok && m.live.state === 'generating') {
        pill.className = 'pill gen';
        stxt.textContent = `Generating · ${m.live.tok_s} tok/s`;
      } else {
        pill.className = 'pill ready';
        stxt.textContent = `Ready · ${d.server.mode}`;
      }
    } else if (d.server.running) {
      bLink.style.display = 'none';
      pill.className = 'pill loading';
      stxt.textContent = `Loading · ${d.server.mode}...`;
    } else if (!d.wsl_running) {
      bLink.style.display = 'none';
      pill.className = 'pill gaming';
      stxt.textContent = 'Gaming Mode · WSL Off';
    } else {
      bLink.style.display = 'none';
      pill.className = 'pill';
      stxt.textContent = 'Stopped · WSL Idle';
    }

    const tps = m.ok ? m.live.tok_s : 0.0;
    const activeSlots = m.ok ? m.live.slots_active : 0;
    const totalSlots = m.ok ? m.live.slots_total : 8;
    document.getElementById('live-tps').innerHTML = `${tps.toFixed(1)}<span class="unit">tok/s</span>`;
    document.getElementById('phase-badge').textContent = m.ok
      ? (m.live.state === 'generating' ? (m.live.phase || 'DECODING').toUpperCase() : 'IDLE')
      : (d.wsl_running ? 'OFFLINE' : 'GAMING');
    document.getElementById('slots-txt').textContent = `${activeSlots} / ${totalSlots} slots`;
    document.getElementById('slots-pips').innerHTML = Array.from({length: totalSlots}, (_, i) =>
      `<div class="slot-pip ${i < activeSlots ? 'on' : ''}"></div>`
    ).join('');
    document.getElementById('best-tps').textContent = m.ok && m.best.decode_tok_s ? `${m.best.decode_tok_s} tok/s` : '—';
    document.getElementById('prefill-tps').textContent = m.ok && m.best.prefill_tok_s ? `${fmtNum(m.best.prefill_tok_s)} t/s` : '—';

    if (g.ok) {
      const u = g.util_pct;
      const ring = document.getElementById('gpu-ring');
      ring.style.strokeDashoffset = RING_CIRC * (1 - u / 100);
      ring.style.stroke = u > 85 ? '#34d399' : (u > 40 ? '#a78bfa' : '#38bdf8');
      document.getElementById('gpu-util-pct').textContent = `${u}%`;
      document.getElementById('gpu-clocks').textContent = `${g.sm_clock_mhz} MHz`;
      document.getElementById('mem-ctrl-bar').style.width = g.mem_util_pct + '%';
      document.getElementById('mem-ctrl-pct').textContent = g.mem_util_pct + '%';
      document.getElementById('pwr-bar').style.width = Math.min(100, g.power_pct) + '%';
      document.getElementById('pwr-pct').textContent = Math.round(g.power_pct) + '%';
      document.getElementById('fan-bar').style.width = g.fan_pct + '%';
      document.getElementById('fan-pct').textContent = g.fan_pct + '%';
      const pcie = m.ok && m.pcie ? ` · PCIe Gen${m.pcie.gen}×${m.pcie.width}` : '';
      document.getElementById('gpu-therm-meta').innerHTML =
        `<strong>${g.temp_c}°C</strong> · <strong>${g.power_w}W</strong> / ${g.power_limit_w}W${pcie}`;

      const totalGb = g.vram_total_mb / 1024;
      const usedGb = g.vram_used_mb / 1024;
      const freeGb = g.vram_free_mb / 1024;
      document.getElementById('vram-pct').innerHTML = `${g.vram_pct.toFixed(1)}<span class="unit">%</span>`;
      document.getElementById('vram-gb-txt').textContent = `${usedGb.toFixed(1)} / ${totalGb.toFixed(1)} GiB`;
      document.getElementById('vram-free-txt').textContent = `${freeGb.toFixed(1)} GiB free`;

      if (m.ok && m.vram_parts_gb && (m.vram_parts_gb.experts > 0 || m.vram_parts_gb.kv > 0)) {
        const expP = (m.vram_parts_gb.experts / totalGb) * 100;
        const kvP = (m.vram_parts_gb.kv / totalGb) * 100;
        const othP = Math.max(0, g.vram_pct - expP - kvP);
        document.getElementById('vram-seg-exp').style.width = expP.toFixed(1) + '%';
        document.getElementById('vram-seg-kv').style.width = kvP.toFixed(1) + '%';
        document.getElementById('vram-seg-oth').style.width = othP.toFixed(1) + '%';
        document.getElementById('vram-legend').innerHTML =
          `<span><i class="sw" style="background:var(--green)"></i>Experts ${m.vram_parts_gb.experts.toFixed(1)}G</span>` +
          `<span><i class="sw" style="background:var(--cyan)"></i>KV ${m.vram_parts_gb.kv.toFixed(1)}G</span>` +
          `<span><i class="sw" style="background:var(--violet)"></i>Other ${Math.max(0, usedGb - m.vram_parts_gb.experts - m.vram_parts_gb.kv).toFixed(1)}G</span>`;
      } else {
        document.getElementById('vram-seg-exp').style.width = '0%';
        document.getElementById('vram-seg-kv').style.width = '0%';
        document.getElementById('vram-seg-oth').style.width = g.vram_pct.toFixed(1) + '%';
        document.getElementById('vram-legend').innerHTML =
          `<span><i class="sw" style="background:var(--violet)"></i>Windows / Games ${usedGb.toFixed(1)} GiB</span>`;
      }
    }

    document.getElementById('host-ram-pct').innerHTML = `${h.ram_pct}<span class="unit">%</span>`;
    document.getElementById('host-ram-gb').textContent = `${h.ram_used_gb} / ${h.ram_total_gb} GiB`;
    document.getElementById('cpu-badge').textContent = `CPU ${h.cpu_pct}%`;
    document.getElementById('cpu-bar').style.width = h.cpu_pct + '%';
    document.getElementById('cpu-pct-r').textContent = Math.round(h.cpu_pct) + '%';
    if (d.wsl_running && d.wsl_ram.total_mb > 0) {
      document.getElementById('wsl-bar').style.width = d.wsl_ram.pct + '%';
      document.getElementById('wsl-pct-r').textContent = Math.round(d.wsl_ram.pct) + '%';
      document.getElementById('wsl-meta').innerHTML =
        `WSL 2: <strong class="mono">${(d.wsl_ram.used_mb/1024).toFixed(1)} / ${(d.wsl_ram.total_mb/1024).toFixed(1)} GiB</strong> (PLE staged in DDR5)`;
    } else {
      document.getElementById('wsl-bar').style.width = '0%';
      document.getElementById('wsl-pct-r').textContent = '0%';
      document.getElementById('wsl-meta').textContent = 'WSL 2 shut down — 100% RAM free for Windows';
    }

    const ch = d.chart_history || {};
    const tpsArr = ch.tok_s || [0];
    const utilArr = ch.gpu_util || [0];
    const pwrLimit = g.ok ? g.power_limit_w : 600;
    const pwrPctArr = (ch.gpu_power || [0]).map(w => (w / pwrLimit) * 100);
    document.getElementById('chart-tps-val').textContent = `${tps.toFixed(1)} tok/s`;
    document.getElementById('chart-gpu-val').textContent = g.ok ? `Util ${g.util_pct}% · Power ${g.power_w}W` : '—';
    renderAreaChart('chart-tps', [{data: tpsArr, color: '#34d399', fillOpacity: 0.32}], {minMax: 600, unit: 'tps'});
    renderAreaChart('chart-gpu', [
      {data: utilArr, color: '#a78bfa', fillOpacity: 0.25},
      {data: pwrPctArr, color: '#fbbf24', fill: false, width: 1.7}
    ], {minMax: 100, unit: '%'});

    document.getElementById('tot-reqs').textContent = m.ok ? fmtNum(m.totals.requests) : '—';
    document.getElementById('tot-gen').textContent = m.ok ? fmtNum(m.totals.written) : '—';
    document.getElementById('tot-prompt').textContent = m.ok ? fmtNum(m.totals.prompt) : '—';
    document.getElementById('tot-cache').textContent = m.ok ? `${m.totals.cache_pct}%` : '—';
    document.getElementById('eng-ctx').textContent = m.ok && m.engine.max_context ? `${Math.round(m.engine.max_context/1024)}K · ${m.engine.kv.toUpperCase()}` : '—';
    document.getElementById('endpoint').textContent = d.endpoint;

    const activeMode = d.server.running ? d.server.mode : '';
    const modeMap = {
      'basalt-swarm-64k': 'basalt:swarm64k',
      'basalt-swarm-131k': 'basalt:swarm131k',
      'basalt-long-262k': 'basalt:long262k',
      'basalt-fast-8k': 'basalt:fast8k',
    };
    document.getElementById('models-list').innerHTML = d.models.map(mdl => {
      const isActive = activeMode && modeMap[mdl.id] === activeMode;
      return `<div class="preset ${isActive ? 'active' : ''}">
        <div>
          <div class="preset-title">
            ${mdl.name}
            ${isActive ? '<span class="tag live">RUNNING</span>' : `<span class="tag">${mdl.badge || ''}</span>`}
          </div>
          <div class="preset-desc">${mdl.description}</div>
        </div>
        <button class="sm ${isActive ? '' : 'primary'}" ${busy ? 'disabled' : ''} onclick="startModel('${mdl.id}')">
          ${isActive ? 'Restart' : 'Start'}
        </button>
      </div>`;
    }).join('');

    const tbody = document.getElementById('req-tbody');
    if (m.ok && m.requests && m.requests.length) {
      tbody.innerHTML = m.requests.map(r => `
        <tr>
          <td class="mono">s${r.slot}</td>
          <td class="r mono">${fmtNum(r.prompt_tokens)}</td>
          <td class="r mono" style="color:${r.cache_pct > 50 ? 'var(--green)' : 'var(--muted)'}">${r.cache_pct.toFixed(0)}%</td>
          <td class="r mono">${fmtNum(r.output_tokens)}</td>
          <td class="r mono ${r.decode_tok_s >= 450 ? 'tps-hi' : 'tps-mid'}">${r.decode_tok_s} t/s</td>
          <td class="r mono">${r.ttft_s}s</td>
          <td class="r mono">${r.draft_len}× (${r.accept_pct}%)</td>
        </tr>
      `).join('');
    } else {
      tbody.innerHTML = `<tr><td colspan="7" class="empty">${d.server.healthy ? 'Ready — waiting for first request.' : 'Start a Basalt profile to stream live request telemetry.'}</td></tr>`;
    }

    const logEl = document.getElementById('logs');
    const atBottom = logEl.scrollHeight - logEl.scrollTop <= logEl.clientHeight + 40;
    logEl.textContent = d.logs || (d.wsl_running ? '(no logs yet)' : '(WSL is shut down — Gaming Mode active)');
    if (atBottom) logEl.scrollTop = logEl.scrollHeight;
  } catch (e) {
    console.error(e);
  }
}

async function startModel(id) {
  busy = true;
  setToast('Switching Basalt profile in WSL 2...');
  const res = await fetch('/api/start', {method:'POST', headers:{'Content-Type':'application/json'}, body: JSON.stringify({id})});
  const d = await res.json();
  setToast(d.ok ? d.message : ('Error: ' + d.error));
  busy = false;
  refresh();
}

async function doAction(url) {
  busy = true;
  setToast('Executing...');
  const res = await fetch(url, {method:'POST'});
  const d = await res.json();
  setToast(d.ok ? d.message : ('Error: ' + d.error));
  busy = false;
  refresh();
}

async function testPrompt() {
  const el = document.getElementById('test-result');
  el.textContent = 'Running...';
  const res = await fetch('/api/test', {method:'POST'});
  const d = await res.json();
  el.textContent = d.ok ? d.message : ('Error: ' + d.error);
}

function copyEndpoint() {
  navigator.clipboard.writeText(document.getElementById('endpoint').textContent);
  setToast('Copied http://127.0.0.1:30000/v1 to clipboard.');
}

function setToast(msg) { document.getElementById('toast').textContent = msg; }

refresh();
setInterval(refresh, 1500);
</script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def send_json(self, obj, code=200):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/" or self.path.startswith("/?"):
            index_path = BASE_DIR / "index.html"
            if index_path.is_file():
                data = index_path.read_bytes()
            else:
                data = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
        elif self.path == "/api/status":
            self.send_json(get_status())
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        cfg = load_config()
        distro = cfg.get("wsl_distro", "Ubuntu")
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length).decode("utf-8") if length > 0 else "{}"
        try:
            payload = json.loads(body) if body else {}
        except Exception:
            payload = {}

        if self.path == "/api/start":
            model_id = payload.get("id")
            model = next((m for m in cfg["models"] if m["id"] == model_id), None)
            if not model:
                return self.send_json({"ok": False, "error": "Unknown model id"}, 400)
            code, out, err = run_wsl(distro, model["start_cmd"], timeout=30)
            invalidate_wsl_cache()
            clear_hermes_local_ctx_cache(cfg.get("port", 30000))
            if code != 0:
                return self.send_json({"ok": False, "error": err or out or "Failed to start"})
            return self.send_json({"ok": True, "message": out or f"Started {model['name']}"})

        if self.path == "/api/stop":
            if not is_wsl_running(distro):
                return self.send_json({"ok": True, "message": "WSL is already stopped."})
            code, out, err = run_wsl(
                distro,
                "~/llm/qwen4-basalt/stop.sh; ~/llm/qwen4-35b-a3b/stop.sh",
                timeout=30,
            )
            invalidate_wsl_cache()
            return self.send_json({"ok": code == 0, "message": out or "Stopped.", "error": err})

        if self.path == "/api/gaming-mode":
            if is_wsl_running(distro):
                run_wsl(
                    distro,
                    "~/llm/qwen4-basalt/stop.sh; ~/llm/qwen4-35b-a3b/stop.sh",
                    timeout=20,
                )
            code, out, err = run_win(["wsl", "--shutdown"], timeout=20)
            invalidate_wsl_cache()
            return self.send_json(
                {
                    "ok": code == 0,
                    "message": "Gaming Mode active — LLM stopped and WSL 2 shut down (100% VRAM & RAM reclaimed).",
                    "error": err,
                }
            )

        if self.path == "/api/test":
            port = cfg.get("port", 30000)
            req_body = json.dumps(
                {
                    "model": "RadixArk/Qwen4-35B-A3B-NVFP4",
                    "messages": [
                        {
                            "role": "user",
                            "content": "Write a concise Python async LRU cache with TTL and type hints.",
                        }
                    ],
                    "max_tokens": 256,
                    "temperature": 0.0,
                    "reasoning_effort": "none",
                }
            ).encode("utf-8")
            t0 = time.perf_counter()
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/v1/chat/completions",
                data=req_body,
                headers={"Content-Type": "application/json"},
            )
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                dt = time.perf_counter() - t0
                toks = data.get("usage", {}).get("completion_tokens", 0)
                tps = (toks / dt) if dt > 0 else 0
                return self.send_json(
                    {"ok": True, "message": f"{toks} tok in {dt:.2f}s ({tps:.1f} tok/s)"}
                )
            except Exception as e:
                return self.send_json({"ok": False, "error": str(e)})

        self.send_response(404)
        self.end_headers()


def port_in_use(port):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


def main():
    cfg = load_config()
    ui_port = cfg.get("ui_port", 8765)
    url = f"http://127.0.0.1:{ui_port}"
    if port_in_use(ui_port):
        webbrowser.open(url)
        return
    server = ThreadingHTTPServer(("127.0.0.1", ui_port), Handler)
    if "--no-browser" not in sys.argv:
        threading.Timer(0.4, lambda: webbrowser.open(url)).start()
    print(f"RTX 5090 AI Command Center running at {url}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
