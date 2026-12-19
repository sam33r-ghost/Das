"""
================================================================
RUNTIME - things that must be true before any native library loads
================================================================
This module does its whole job at import time, and it has to be imported
FIRST, above numpy and above anything that reaches a compiled extension. That
is an unusual requirement, so it lives in a file of its own where the reason
can be written down rather than in a comment somebody tidies away.

THE CRASH THIS EXISTS TO PREVENT

    OMP: Error #15: Initializing libomp.dll, but found libiomp5md.dll
    already initialized.

Two different OpenMP runtimes end up inside one process:

    libiomp5md.dll   Intel's, which arrives with torch -- and kokoro, the
                     text-to-speech, is built on torch.
    libomp.dll       LLVM's, which arrives with ctranslate2 -- and
                     faster-whisper, the speech recognition, is built on
                     ctranslate2.

So the assistant loads both by design: one to hear, one to speak. Whichever
initialises second finds the other already there, and the Intel runtime
responds by calling abort().

That abort is why this looked like "it crashes the moment I say something"
rather than an error. It is not a Python exception -- there is no traceback,
no exception to catch, and the try/except around the transcription never sees
it. The process is simply gone.

WHY THE ENVIRONMENT VARIABLE HAS TO BE SET HERE AND NOT LATER

KMP_DUPLICATE_LIB_OK is read by the Intel runtime once, when the DLL
initialises. Setting it inside the whisper loader is far too late: by then
torch has usually pulled Intel OpenMP in already. It has to be in the process
environment before the first of those DLLs loads, which means before numpy,
before torch, before ctranslate2 -- so, first import in the program.

Intel's own documentation calls this workaround unsafe and unsupported, and
that is worth repeating honestly: two OpenMP runtimes in one process can
oversubscribe the CPU and, in principle, produce wrong results. In practice it
is what every project combining torch and ctranslate2 on Windows does, because
the alternative is not shipping one of them. The thread caps below exist to
take the edge off the oversubscription half of that risk.

WHAT ELSE IS NEEDED, AND IS NOT HERE

The variable stops the abort. It does not make two runtimes initialising at
the same instant a good idea, and this assistant used to start Whisper and
Kokoro on separate threads simultaneously. That race is fixed in models.py,
which serialises the two native loads. Both halves are needed: this one so the
second runtime is allowed to load at all, that one so they do not load at once.
"""
import os

# The flag that turns the abort into a warning. Set with setdefault so a user
# who has deliberately configured their own value keeps it.
os.environ.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

# Two OpenMP runtimes each sizing their thread pool to the whole machine is how
# oversubscription happens: on an 8-core laptop that is two pools of eight
# fighting for eight cores, which is slower than either alone and is the part
# of the warning that is not theoretical.
#
# Capped rather than pinned to 1: transcription is genuinely parallel work and
# throwing it away to avoid contention trades a real cost for a hypothetical
# one. Half the cores each is enough to stop them thrashing.
_cores = os.cpu_count() or 4
os.environ.setdefault("OMP_NUM_THREADS", str(max(1, _cores // 2)))


def openmp_runtimes():
    """
    Which OpenMP DLLs are loaded in this process right now.

    For diagnosis, and for the self test. An abort leaves nothing behind to
    look at, so being able to ask the question before it happens is the only
    way to see it coming.
    """
    found = []
    try:
        import ctypes
        import ctypes.wintypes

        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        handle = kernel32.GetCurrentProcess()
        needed = ctypes.wintypes.DWORD()
        array = (ctypes.wintypes.HMODULE * 2048)()
        if not psapi.EnumProcessModules(handle, ctypes.byref(array),
                                        ctypes.sizeof(array), ctypes.byref(needed)):
            return found

        count = min(needed.value // ctypes.sizeof(ctypes.wintypes.HMODULE),
                    len(array))
        buffer = ctypes.create_unicode_buffer(1024)
        for index in range(count):
            if psapi.GetModuleFileNameExW(handle, array[index], buffer, 1024):
                name = os.path.basename(buffer.value).lower()
                if "omp" in name and name.endswith(".dll"):
                    found.append(name)
    except Exception:
        pass
    return sorted(set(found))


def status() -> str:
    loaded = openmp_runtimes()
    guard = os.environ.get("KMP_DUPLICATE_LIB_OK", "unset")
    if len(loaded) > 1 and guard.upper() != "TRUE":
        return (f"DANGER: {len(loaded)} OpenMP runtimes loaded ({', '.join(loaded)}) "
                f"with KMP_DUPLICATE_LIB_OK={guard}. This process can abort.")
    if len(loaded) > 1:
        return (f"{len(loaded)} OpenMP runtimes loaded ({', '.join(loaded)}), "
                f"tolerated via KMP_DUPLICATE_LIB_OK, "
                f"OMP_NUM_THREADS={os.environ.get('OMP_NUM_THREADS')}")
    if loaded:
        return f"one OpenMP runtime loaded ({loaded[0]})"
    return "no OpenMP runtime loaded yet"
