"""
================================================================
HARDWARE - what this PC can run, so nobody has to guess
================================================================
The right voice, ears and brain depend on the machine. A 6 GB laptop GPU runs a
4B model and Whisper comfortably and an 8B model badly; an office laptop with no
GPU at all should not be loading either; and anybody with an API key can skip
the question entirely. Asking people to know that is asking too much, so this
module looks, and brains/presets.py turns what it saw into a recommendation.

Everything here is quick and none of it imports torch: nvidia-smi answers in a
few hundred milliseconds, and loading a deep learning framework to find out
whether you should load a deep learning framework would be its own joke.
"""
import os
import shutil
import subprocess
import threading

_cache = None
_lock = threading.Lock()


def _nvidia():
    """[(name, vram_gb)] for every NVIDIA GPU, or [] when there is none."""
    executable = shutil.which("nvidia-smi")
    if not executable:
        candidate = r"C:\Windows\System32\nvidia-smi.exe"
        executable = candidate if os.path.isfile(candidate) else None
    if not executable:
        return []
    try:
        output = subprocess.run(
            [executable, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=4,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return []
    gpus = []
    for line in output.splitlines():
        name, _, memory = line.partition(",")
        try:
            gpus.append((name.strip(), round(float(memory.strip()) / 1024, 1)))
        except ValueError:
            continue
    return gpus


def _ram_gb():
    try:
        import psutil
        return round(psutil.virtual_memory().total / 2 ** 30, 1)
    except Exception:
        return 0.0


def detect(refresh: bool = False) -> dict:
    """What this machine has. Cached, because the answer does not change."""
    global _cache
    with _lock:
        if _cache is not None and not refresh:
            return dict(_cache)
        gpus = _nvidia()
        best = max(gpus, key=lambda g: g[1]) if gpus else (None, 0.0)
        _cache = {
            "gpu": best[0],
            "vram_gb": best[1],
            "gpus": gpus,
            "cuda": bool(gpus),
            "ram_gb": _ram_gb(),
            "cpu_threads": os.cpu_count() or 1,
        }
        return dict(_cache)


def describe(info=None) -> str:
    info = info or detect()
    parts = []
    if info.get("gpu"):
        parts.append(f"{info['gpu']} · {info['vram_gb']:g} GB VRAM")
    else:
        parts.append("No NVIDIA GPU")
    if info.get("ram_gb"):
        parts.append(f"{info['ram_gb']:g} GB RAM")
    parts.append(f"{info.get('cpu_threads', 1)} CPU threads")
    return " · ".join(parts)


def tier(info=None) -> str:
    """'gpu-large', 'gpu-small' or 'cpu' -- the only distinction presets need."""
    info = info or detect()
    vram = float(info.get("vram_gb") or 0)
    if vram >= 11:
        return "gpu-large"
    if vram >= 3.5:
        return "gpu-small"
    return "cpu"
