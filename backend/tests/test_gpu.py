"""Whisper device selection: GPU when it provably works, otherwise CPU."""

from pathlib import Path

import pytest

from jarvis.voice import gpu
from jarvis.voice.stt import SpeechToText


def stt(device="auto", compute="auto"):
    return SpeechToText(Path("/nonexistent"), "base.en", device, compute)


def test_cpu_requested_never_touches_cuda(monkeypatch):
    monkeypatch.setattr(gpu, "cuda_device_count", lambda: pytest.fail("probed CUDA"))
    assert stt("cpu")._choose_device() == ("cpu", "int8", None)


def test_auto_without_gpu_uses_cpu_and_says_why(monkeypatch):
    monkeypatch.setattr(gpu, "cuda_device_count", lambda: 0)
    device, compute, note = stt()._choose_device()
    assert (device, compute) == ("cpu", "int8") and "No usable NVIDIA GPU" in note


def test_auto_with_working_gpu_uses_float16(monkeypatch):
    monkeypatch.setattr(gpu, "cuda_device_count", lambda: 1)
    seen = {}

    def probe(path, compute):
        seen["compute"] = compute
        return gpu.ProbeResult(True, "ok", 1.0)
    monkeypatch.setattr(gpu, "probe", probe)
    assert stt()._choose_device() == ("cuda", "float16", None)
    assert seen["compute"] == "float16"


def test_explicit_compute_type_is_kept(monkeypatch):
    monkeypatch.setattr(gpu, "cuda_device_count", lambda: 1)
    monkeypatch.setattr(gpu, "probe", lambda p, c: gpu.ProbeResult(True, "ok"))
    assert stt("cuda", "int8_float16")._choose_device() == ("cuda", "int8_float16", None)


def test_broken_gpu_falls_back_to_cpu_with_a_fix(monkeypatch):
    monkeypatch.setattr(gpu, "cuda_device_count", lambda: 1)
    monkeypatch.setattr(gpu, "probe", lambda p, c: gpu.ProbeResult(False, "cublas64_12.dll not found"))
    device, compute, note = stt()._choose_device()
    assert (device, compute) == ("cpu", "int8")
    assert "cublas64_12.dll" in note and "requirements-gpu.txt" in note


def test_probe_runs_in_a_child_process_and_never_raises(tmp_path):
    # No GPU (or no model) here: the child reports failure; this process is unaffected.
    result = gpu.probe(tmp_path / "missing-model", "float16")
    assert result.ok is False and result.detail


def test_probe_reports_a_crashing_child(monkeypatch):
    import subprocess

    class Proc:
        returncode = -11
        stdout = ""
        stderr = "Segmentation fault"
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: Proc())
    result = gpu.probe(Path("x"))
    assert not result.ok and "crashed" in result.detail and "Segmentation fault" in result.detail


def test_gpu_model_used_only_on_working_gpu_when_installed(tmp_path, monkeypatch):
    for name in ("base.en", "small.en"):
        (tmp_path / "whisper" / name).mkdir(parents=True)
        (tmp_path / "whisper" / name / "model.bin").write_bytes(b"x")
    s = SpeechToText(tmp_path, "base.en", gpu_model="small.en")
    s.device = "cuda"
    s._maybe_use_gpu_model()
    assert s.model_name == "small.en" and s.model_path == tmp_path / "whisper" / "small.en"

    cpu = SpeechToText(tmp_path, "base.en", gpu_model="small.en")
    cpu.device = "cpu"
    cpu._maybe_use_gpu_model()
    assert cpu.model_name == "base.en"           # CPU: keep the faster model

    missing = SpeechToText(tmp_path, "base.en", gpu_model="medium.en")
    missing.device = "cuda"
    missing._maybe_use_gpu_model()
    assert missing.model_name == "base.en"       # not downloaded: unchanged
