"""JARVIS doctor: check that this machine is ready, end to end.

    python scripts/doctor.py            # everything local (no network, no cost)
    python scripts/doctor.py --live     # also send one tiny real request to Claude
    python scripts/doctor.py --quick    # skip the speech round-trip and GPU benchmark
    python scripts/doctor.py --live-summaries   # the summary-accuracy set against JARVIS_SUMMARY_MODEL
    python scripts/doctor.py --live-memory      # remember -> recall -> confirmed forget, on a throwaway database

Checks Python and packages, .env / API key (never printed), the UI build,
speech + wake-word models, a real Piper -> Whisper round trip, wake-word
detection, the NVIDIA GPU (driver, CUDA libraries, a crash-safe self-test and
a CPU-vs-GPU speed comparison, including small.en when it is used on the
GPU), privacy settings and memory state (both read-only) and, with --live,
Claude itself.
Exit code 0 = ready, 1 = something needs fixing (see FAIL lines).
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import json
import os
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

results: list[tuple[str, str]] = []


def report(status: str, what: str, detail: str = "") -> None:
    results.append((status, what))
    tag = {"ok": "[ OK ]", "warn": "[WARN]", "fail": "[FAIL]", "info": "[INFO]"}[status]
    print(f"{tag} {what}" + (f": {detail}" if detail else ""), flush=True)


def section(title: str) -> None:
    print(f"\n== {title} ==", flush=True)


def check_python() -> None:
    section("Python")
    v = sys.version_info
    where = sys.executable
    if (3, 11) <= v[:2] <= (3, 13):
        report("ok", f"Python {v.major}.{v.minor}.{v.micro}", where)
    else:
        report("fail", f"Python {v.major}.{v.minor}", "use Python 3.11-3.13 (3.12/3.13 recommended)")
    if ".venv" not in where and os.environ.get("VIRTUAL_ENV") is None:
        report("warn", "Not running inside the project's .venv",
               r"run with .venv\Scripts\python (Windows) or .venv/bin/python")


def check_packages() -> bool:
    section("Python packages")
    ok = True
    for mod, label in [("fastapi", "FastAPI"), ("uvicorn", "uvicorn"), ("anthropic", "Anthropic SDK"),
                       ("pydantic_settings", "pydantic-settings"), ("numpy", "NumPy"),
                       ("onnxruntime", "onnxruntime"), ("ctranslate2", "CTranslate2"),
                       ("faster_whisper", "faster-whisper"), ("piper", "Piper TTS")]:
        try:
            m = importlib.import_module(mod)
            report("ok", label, getattr(m, "__version__", "installed"))
        except Exception as exc:
            report("fail", label, f"not importable ({exc}). Run: pip install -r backend/requirements.txt")
            ok = False
    return ok


def check_config():
    section("Configuration")
    env = ROOT / ".env"
    if env.exists():
        report("ok", ".env found", str(env))
    else:
        report("fail", ".env missing", "copy .env.example to .env and set ANTHROPIC_API_KEY")
    from jarvis.config import Settings

    s = Settings()
    key = s.anthropic_api_key.get_secret_value() if s.anthropic_api_key else ""
    if key:
        shape = "looks like an Anthropic key" if key.startswith("sk-ant-") else "unusual format: check it"
        report("ok" if key.startswith("sk-ant-") else "warn", "ANTHROPIC_API_KEY is set",
               f"{len(key)} characters, {shape} (value not shown)")
    else:
        report("fail", "ANTHROPIC_API_KEY not set", "add it to .env (the backend reads it; the UI never sees it)")
    report("info", "Model / effort", f"{s.model} / {s.effort}")
    if s.host not in ("127.0.0.1", "localhost", "::1"):
        report("warn", f"JARVIS_HOST={s.host}", "the backend is reachable from other machines; keep it on 127.0.0.1")
    dist = ROOT / "frontend" / "dist" / "index.html"
    if dist.exists():
        report("ok", "UI build present", str(dist.parent))
    else:
        report("fail", "UI not built", "cd frontend && npm install && npm run build")
    with socket.socket() as sock:
        try:
            sock.bind((s.host, s.port))
            report("ok", f"Port {s.port} is free")
        except OSError:
            report("warn", f"Port {s.port} is in use", "JARVIS may already be running (or set JARVIS_PORT)")
    return s


def check_models(s) -> dict:
    section("Speech models")
    found = {}
    whisper = s.models_dir / "whisper" / s.stt_model
    found["whisper"] = (whisper / "model.bin").exists()
    report("ok" if found["whisper"] else "fail", f"Whisper '{s.stt_model}'",
           str(whisper) if found["whisper"] else "missing. Run: python scripts/download_models.py")
    found["gpu_model"] = bool(s.stt_gpu_model) and s.stt_gpu_model != s.stt_model \
        and (s.models_dir / "whisper" / s.stt_gpu_model / "model.bin").exists()
    if s.stt_gpu_model and s.stt_gpu_model != s.stt_model:
        report("info", f"Whisper '{s.stt_gpu_model}' (used instead on a working GPU)",
               "installed" if found["gpu_model"]
               else f"not downloaded; the GPU would use '{s.stt_model}'. "
                    f"Run: python scripts/download_models.py --whisper {s.stt_gpu_model}")
    from jarvis.voice.tts import TextToSpeech
    from jarvis.voice.wakeword import WakeWordEngine

    voices = TextToSpeech(s.models_dir, s.tts_default_voice).list_voices()
    found["voices"] = [v["id"] for v in voices]
    report("ok" if voices else "fail", f"Piper voices: {len(voices)}",
           ", ".join(found["voices"]) if voices else "none. Run: python scripts/download_models.py")
    wake = WakeWordEngine(s.models_dir)
    found["wake"] = wake.available
    report("ok" if wake.available else "fail", "Wake-word models",
           ", ".join(m["label"] for m in wake.list_models()) if wake.available
           else "missing. Run: python scripts/download_models.py")
    return found


def speech_sample(s, text: str):
    import numpy as np

    from jarvis.voice.tts import TextToSpeech

    tts = TextToSpeech(s.models_dir, s.tts_default_voice)
    voice = tts.resolve(None)
    a = np.frombuffer(b"".join(tts.synthesize(text, voice)), np.int16).astype(np.float32) / 32768
    n = int(len(a) * 16000 / tts.sample_rate(voice))
    a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype(np.float32)
    pad = np.zeros(8000, np.float32)
    return np.concatenate([pad, a, pad])


def check_speech(s, found) -> None:
    section("Speech round trip (local)")
    if not (found["whisper"] and found["voices"]):
        report("warn", "Skipped", "models missing")
        return
    from jarvis.voice.stt import SpeechToText

    t0 = time.perf_counter()
    audio = speech_sample(s, "Hey Jarvis, what is the weather like in London today?")
    report("ok", "Piper synthesised a test sentence", f"{len(audio) / 16000:.1f}s of audio in {time.perf_counter() - t0:.1f}s")
    stt = SpeechToText(s.models_dir, s.stt_model, "cpu", "int8", s.stt_language)
    stt.load()
    t0 = time.perf_counter()
    text = stt.transcribe(audio, True)
    took = time.perf_counter() - t0
    good = "weather" in text.lower() and "london" in text.lower()
    report("ok" if good else "warn", "Whisper (CPU) heard it", f'"{text}" in {took:.2f}s')
    if found["wake"]:
        import numpy as np

        from jarvis.voice.wakeword import WakeWordEngine

        det = WakeWordEngine(s.models_dir).detector("hey_jarvis_v0.1")
        pcm = (audio * 0.8 * 32767).astype(np.int16)
        t0 = time.process_time()
        score = max(det.process(pcm))
        per_step = (time.process_time() - t0) / max(1, len(pcm) // 1280) * 1000
        report("ok" if score >= 0.5 else "warn", "Wake word detected in the sentence",
               f"confidence {score:.2f}; {per_step:.1f} ms CPU per 80 ms of audio")


def nvidia_smi() -> str | None:
    exe = shutil.which("nvidia-smi")
    if not exe and os.name == "nt":
        cand = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "nvidia-smi.exe"
        exe = str(cand) if cand.exists() else None
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=name,driver_version,memory.total", "--format=csv,noheader"],
                             capture_output=True, text=True, timeout=15)
        return out.stdout.strip() or None
    except Exception:
        return None


def check_gpu(s, found, benchmark: bool) -> None:
    section("NVIDIA GPU (speech recognition)")
    from jarvis.voice import gpu

    smi = nvidia_smi()
    if smi:
        for line in smi.splitlines():
            report("ok", "GPU", line.strip())
    else:
        report("info", "nvidia-smi not found",
               "no NVIDIA GPU, or the driver isn't installed. JARVIS will use the CPU.")
    count = gpu.cuda_device_count()
    if count == 0:
        if smi:
            report("warn", "CUDA not usable by CTranslate2",
                   "update the NVIDIA driver (R525+), then pip install -r backend/requirements-gpu.txt")
        report("info", "Speech recognition will run on the CPU", f"JARVIS_STT_DEVICE={s.stt_device}")
        return
    report("ok", f"CUDA devices visible to CTranslate2: {count}")
    if not found["whisper"]:
        report("warn", "GPU self-test skipped", "Whisper model missing")
        return
    model_path = s.models_dir / "whisper" / s.stt_model
    result = gpu.probe(model_path, "float16")
    if not result.ok:
        report("fail", "GPU self-test failed (JARVIS will fall back to the CPU)", result.detail)
        report("info", "Fix", "pip install -r backend/requirements-gpu.txt  (provides cuBLAS 12), then re-run")
        return
    report("ok", "GPU self-test passed", f"{result.detail} ({result.seconds:.1f}s incl. start-up)")
    if s.stt_device == "cpu":
        report("warn", "JARVIS_STT_DEVICE=cpu", "set it to auto (or remove it) to use the GPU")
    else:
        report("ok", "JARVIS will use the GPU for Whisper", f"JARVIS_STT_DEVICE={s.stt_device}")
    if not benchmark or not found["voices"]:
        return
    from jarvis.voice.stt import SpeechToText

    audio = speech_sample(s, "Hey Jarvis, remind me to call my mother tomorrow at nine in the morning.")
    timings = {}
    seconds = len(audio) / 16000
    runs = [("cpu", "int8", s.stt_model), ("cuda", "float16", s.stt_model)]
    if found.get("gpu_model"):
        runs.append(("cuda", "float16", s.stt_gpu_model))      # what JARVIS actually uses on this GPU
    for device, compute, model in runs:
        stt = SpeechToText(s.models_dir, model, device, compute, s.stt_language)
        stt.load()
        stt.transcribe(audio, True)                     # warm-up
        t0 = time.perf_counter()
        for _ in range(3):
            text = stt.transcribe(audio, True)
        timings[(device, model)] = (time.perf_counter() - t0) / 3
        report("ok", f"Whisper {model} on {device.upper()}",
               f"{timings[(device, model)] * 1000:.0f} ms for {seconds:.1f} s of speech: \"{text}\"")
    report("info", "GPU speed-up", f"{timings[('cpu', s.stt_model)] / timings[('cuda', s.stt_model)]:.1f}x "
           f"({s.stt_model}, CPU vs GPU)")
    if found.get("gpu_model"):
        report("info", "Speech recognition model on this GPU",
               f"{s.stt_gpu_model}: {timings[('cuda', s.stt_gpu_model)] * 1000:.0f} ms for {seconds:.1f} s of speech")


def check_privacy(s) -> None:
    """What JARVIS is set to do with the microphone, from the saved settings."""
    section("Privacy")
    import json
    import sqlite3

    from jarvis.voice.prefs import SETTINGS_KEY, VoicePrefs

    stored = {}
    if s.db_path.exists():
        try:
            con = sqlite3.connect(f"file:{s.db_path}?mode=ro", uri=True)   # read-only: changes nothing
            row = con.execute("SELECT value FROM settings WHERE key = ?", (SETTINGS_KEY,)).fetchone()
            con.close()
            stored = json.loads(row[0]) if row else {}
        except (sqlite3.Error, ValueError) as exc:
            if "no such table" not in str(exc):      # a fresh database: nothing saved yet
                report("warn", "Couldn't read saved voice settings", str(exc))
    try:
        prefs = VoicePrefs(**stored)
    except ValueError:
        prefs = VoicePrefs()
    source = "from your saved settings" if stored else "default; nothing saved yet"
    if prefs.retain_audio:
        report("warn", "Keep recordings is ON", f"utterances are saved to {s.recordings_dir}")
    else:
        report("ok", "Keep recordings is off", f"no audio is written to disk ({source})")
    wavs = list(s.recordings_dir.glob("*.wav")) if s.recordings_dir.exists() else []
    if wavs:
        size = sum(f.stat().st_size for f in wavs) / 1e6
        report("info", f"{len(wavs)} earlier recording(s) on disk ({size:.1f} MB)",
               f"delete {s.recordings_dir} to remove them")
    else:
        report("ok", "No recordings on disk", str(s.recordings_dir))
    if prefs.activation == "wake_word":
        report("info", "Activation: wake word", "the detector and the confirmation step run on this computer; "
               "only the transcribed request text is sent to Claude")
    else:
        report("info", "Activation: mic button", "every transcribed utterance while the mic is on is a request")
    report("info", "Mic opens automatically when JARVIS opens",
           "yes (you opted in)" if prefs.activation == "wake_word" and prefs.wake_autostart else "no")
    if s.host in ("127.0.0.1", "localhost", "::1"):
        report("ok", f"Server bound to {s.host}", "not reachable from other machines")
    if sys.platform == "win32":
        link = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs\Startup\JARVIS.lnk"
        report("info", "Starts with Windows", "yes (scripts\\autostart.ps1 -Disable to stop)" if link.exists() else "no")


def check_memory(s) -> None:
    """Memory settings and counts, read from the database (nothing is changed)."""
    section("Memory (Phase 4)")
    if not s.db_path.exists():
        report("info", "Memory is off", "no database yet (default after installing)")
        report("info", "Deleting memories", "only with the on-screen Forget button; nothing spoken or typed in the chat confirms")
        return
    import sqlite3

    try:
        con = sqlite3.connect(f"file:{s.db_path}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT value FROM settings WHERE key = 'memory_prefs'").fetchone()
            prefs = json.loads(row[0]) if row else {}
            counts = dict(con.execute("SELECT status, COUNT(*) FROM memories GROUP BY status").fetchall())
            summaries = con.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0]
        finally:
            con.close()
    except (sqlite3.Error, ValueError) as exc:
        report("info", "Memory not set up yet", f"the database has no memory tables ({exc}); they are created at start-up")
        report("info", "Deleting memories", "only with the on-screen Forget button; nothing spoken or typed in the chat confirms")
        return
    on = bool(prefs.get("enabled"))
    report("info", f"Memory is {'on' if on else 'off'}",
           f"{counts.get('active', 0)} memories, {counts.get('pending', 0)} pending suggestions, "
           f"{summaries} session summaries" + ("" if on else "; off means nothing is retrieved, saved or summarised"))
    if on:
        report("info", "Session summaries", f"{'on' if prefs.get('session_summaries', True) else 'off'}; "
               f"model {s.summary_model} (effort {s.summary_effort})")
    report("info", "Deleting memories", "only with the on-screen Forget button; nothing spoken or typed in the chat confirms")


def check_live(s) -> None:
    section("Claude (live request)")
    if not s.anthropic_api_key:
        report("fail", "Claude live test skipped", "no ANTHROPIC_API_KEY")
        return
    from jarvis.brain.llm import LLMService, LLMUnavailable

    svc = LLMService(s.model_copy(update={"effort": "low", "max_tokens": 200}))

    async def run():
        t0 = time.perf_counter()
        first = None
        async for ev in svc.stream_reply([{"role": "user", "content": "Systems check. Reply in one short sentence."}]):
            if ev.type == "delta" and first is None:
                first = time.perf_counter() - t0
            if ev.type == "done":
                return ev, first, time.perf_counter() - t0
        return None, first, time.perf_counter() - t0

    try:
        ev, first, total = asyncio.run(run())
    except LLMUnavailable as exc:
        report("fail", "Claude request failed", str(exc))
        return
    if ev is None:
        report("fail", "Claude returned no reply")
        return
    i = ev.info
    report("ok", f"Claude replied ({i.get('model')})", f'"{ev.text.strip()[:120]}"')
    report("ok", "Latency", f"first words {first or 0:.1f}s, complete {total:.1f}s; "
           f"{i.get('input_tokens')} tokens in / {i.get('output_tokens')} out")


def check_live_summaries(s) -> None:
    section(f"Session summaries (live accuracy set, {s.summary_model})")
    if not s.anthropic_api_key:
        report("fail", "Summary accuracy test skipped", "no ANTHROPIC_API_KEY")
        return
    from jarvis.brain.llm import LLMService, LLMUnavailable
    from jarvis.memory.summary_eval import run_live

    try:
        report_ = asyncio.run(run_live(LLMService(s).client, s))
    except LLMUnavailable as exc:
        report("fail", "Summary requests failed", str(exc))
        return
    for r in report_["results"]:
        if not r["ok"]:
            report("warn", f"Summary case '{r['case']}'", "; ".join(r["problems"]))
    cost = report_["max_cost_usd"]
    detail = (f"{report_['tokens']} tokens" + (f", at most ${cost:.3f}" if cost is not None else "")
              + ". Synthetic conversations only; nothing of yours was sent.")
    status = "ok" if report_["passed"] == report_["total"] else "warn"
    report(status, f"{report_['passed']} of {report_['total']} summaries kept every fact and added nothing", detail)


def check_live_memory(s) -> None:
    section("Memory (live round trip, throwaway database)")
    if not s.anthropic_api_key:
        report("fail", "Memory live test skipped", "no ANTHROPIC_API_KEY")
        return
    from jarvis.brain.llm import LLMUnavailable
    from jarvis.memory.live_check import run

    try:
        lines = run(s)
    except LLMUnavailable as exc:
        report("fail", "Memory round trip failed", str(exc))
        return
    for status, label, detail in lines:
        report(status, label, detail)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--live", action="store_true", help="send one small real request to Claude (costs a fraction of a cent)")
    ap.add_argument("--live-summaries", action="store_true",
                    help="run the ~20-conversation summary-accuracy set against JARVIS_SUMMARY_MODEL (a few cents)")
    ap.add_argument("--live-memory", action="store_true",
                    help="remember, recall and a confirmed forget through the real app and Claude, on a "
                         "temporary database (your memories are not touched; about a cent)")
    ap.add_argument("--quick", action="store_true", help="skip the speech round trip and GPU benchmark")
    args = ap.parse_args()
    import logging

    logging.getLogger("jarvis").setLevel(logging.ERROR)   # results are reported below instead
    print("JARVIS doctor\n" + "=" * 13)
    check_python()
    if not check_packages():
        print("\nInstall the Python packages first, then run the doctor again.")
        return 1
    s = check_config()
    found = check_models(s)
    if not args.quick:
        check_speech(s, found)
    check_gpu(s, found, benchmark=not args.quick)
    check_privacy(s)
    check_memory(s)
    if args.live_summaries:
        check_live_summaries(s)
    if args.live_memory:
        check_live_memory(s)
    if args.live:
        check_live(s)
    elif not (args.live_summaries or args.live_memory):
        print("\n(Claude was not contacted. Add --live to send one small test request.)")
    fails = [w for st, w in results if st == "fail"]
    warns = [w for st, w in results if st == "warn"]
    print("\n" + ("READY" if not fails else "NOT READY") + f": {len(fails)} problem(s), {len(warns)} warning(s)")
    for w in fails:
        print(f"  - fix: {w}")
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
