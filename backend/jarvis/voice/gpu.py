"""NVIDIA GPU support for Whisper (CTranslate2).

CTranslate2 needs only the NVIDIA driver plus cuBLAS 12 at runtime (the
Windows wheel bundles cuDNN 9). cuBLAS comes from the CUDA Toolkit or from
``pip install -r backend/requirements-gpu.txt`` (nvidia-cublas-cu12); this
module makes the pip-installed copy findable on Windows and Linux.

A broken CUDA setup can abort the whole process inside native code instead of
raising a Python error, so the GPU is proven in a short-lived child process
(``probe``) before the backend loads Whisper on it.
"""

from __future__ import annotations

import ctypes
import glob
import json
import logging
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("jarvis.gpu")

PROBE_TIMEOUT_S = 180
_prepared = False


def _nvidia_package_dirs(sub: str) -> list[Path]:
    """Folders of pip-installed NVIDIA libraries (nvidia/<lib>/bin|lib)."""
    found: list[Path] = []
    for entry in sys.path:
        base = Path(entry) / "nvidia"
        if base.is_dir():
            found.extend(p for p in base.glob(f"*/{sub}") if p.is_dir())
    return found


def prepare_cuda_libraries() -> None:
    """Make pip-installed cuBLAS/cuDNN loadable. Safe to call repeatedly."""
    global _prepared
    if _prepared:
        return
    _prepared = True
    try:
        if os.name == "nt":
            dirs = _nvidia_package_dirs("bin")
            for d in dirs:
                os.add_dll_directory(str(d))
            if dirs:
                os.environ["PATH"] = os.pathsep.join([*map(str, dirs), os.environ.get("PATH", "")])
        else:
            # dlopen() ignores LD_LIBRARY_PATH changes after start-up, so
            # preload the libraries globally; CTranslate2's later
            # dlopen("libcublas.so.12") then finds the already-loaded copy.
            for d in _nvidia_package_dirs("lib"):
                for pattern in ("libcublasLt.so.*", "libcublas.so.*", "libcudnn*.so.*"):
                    for lib in sorted(glob.glob(str(d / pattern))):
                        try:
                            ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
                        except OSError:
                            pass
    except Exception:  # never let library discovery break start-up
        log.debug("CUDA library preparation failed", exc_info=True)


def cuda_device_count() -> int:
    prepare_cuda_libraries()
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


@dataclass
class ProbeResult:
    ok: bool
    detail: str
    seconds: float = 0.0


def probe(model_path: Path, compute_type: str = "float16") -> ProbeResult:
    """Load Whisper on the GPU and run one transcription, in a child process."""
    backend_dir = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(backend_dir), os.environ.get("PYTHONPATH", "")])}
    started = time.perf_counter()
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "jarvis.voice.gpu", str(model_path), compute_type],
            capture_output=True, text=True, timeout=PROBE_TIMEOUT_S, env=env,
        )
    except subprocess.TimeoutExpired:
        return ProbeResult(False, f"GPU self-test timed out after {PROBE_TIMEOUT_S}s")
    except OSError as exc:
        return ProbeResult(False, f"GPU self-test could not start: {exc}")
    elapsed = time.perf_counter() - started
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    if proc.returncode == 0 and lines:
        info = json.loads(lines[-1])
        if info.get("ok"):
            return ProbeResult(True, info.get("detail", "ok"), elapsed)
        return ProbeResult(False, info.get("detail", "unknown error"), elapsed)
    tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
    return ProbeResult(False, f"GPU self-test crashed (exit code {proc.returncode}): {' | '.join(tail)}", elapsed)


def _probe_main(model_path: str, compute_type: str) -> int:
    """Child-process body: print one JSON line with the outcome."""
    try:
        prepare_cuda_libraries()
        import numpy as np
        from faster_whisper import WhisperModel

        model = WhisperModel(model_path, device="cuda", compute_type=compute_type)
        # One second of quiet noise exercises the encoder (cuBLAS/cuDNN) and decoder.
        audio = (np.random.default_rng(0).standard_normal(16_000) * 0.01).astype(np.float32)
        segments, _ = model.transcribe(audio, beam_size=1, without_timestamps=True)
        list(segments)
        print(json.dumps({"ok": True, "detail": f"Whisper ran on the GPU ({compute_type})"}), flush=True)
        return 0
    except Exception as exc:
        print(json.dumps({"ok": False, "detail": f"{type(exc).__name__}: {exc}"}), flush=True)
        return 0


if __name__ == "__main__":
    sys.exit(_probe_main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "float16"))
