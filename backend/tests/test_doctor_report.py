"""The doctor's Memory and GPU lines, which docs/VALIDATION.md quotes as the
expected output. The GPU benchmark runs here with stand-ins (no GPU in CI);
on real hardware it is VALIDATION.md step 1."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import types
from pathlib import Path

import numpy as np
import pytest

from jarvis.config import Settings

DOCTOR = Path(__file__).resolve().parents[2] / "scripts" / "doctor.py"
DELETE_LINE = ("[INFO] Deleting memories: only with the on-screen Forget button; "
               "nothing spoken or typed in the chat confirms")


@pytest.fixture
def doctor():
    spec = importlib.util.spec_from_file_location("jarvis_doctor", DOCTOR)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _settings(tmp_path, **kw) -> Settings:
    return Settings(_env_file=None, db_path=tmp_path / "jarvis.db", models_dir=tmp_path / "models", **kw)


def _db(path, prefs: dict | None, active=0, pending=0, summaries=0):
    con = sqlite3.connect(path)
    con.executescript("CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);"
                      "CREATE TABLE memories (id INTEGER PRIMARY KEY, status TEXT);"
                      "CREATE TABLE conversation_summaries (id INTEGER PRIMARY KEY);")
    if prefs is not None:
        con.execute("INSERT INTO settings VALUES ('memory_prefs', ?)", (json.dumps(prefs),))
    con.executemany("INSERT INTO memories (status) VALUES (?)", [("active",)] * active + [("pending",)] * pending)
    con.executemany("INSERT INTO conversation_summaries DEFAULT VALUES", [()] * summaries)
    con.commit()
    con.close()


def test_memory_fresh_install(doctor, tmp_path, capsys):
    doctor.check_memory(_settings(tmp_path))
    out = capsys.readouterr().out.splitlines()
    assert "[INFO] Memory is off: no database yet (default after installing)" in out
    assert DELETE_LINE in out


def test_memory_database_from_before_phase4(doctor, tmp_path, capsys):
    s = _settings(tmp_path)
    sqlite3.connect(s.db_path).execute("CREATE TABLE settings (key TEXT, value TEXT)").connection.close()
    doctor.check_memory(s)
    out = capsys.readouterr().out.splitlines()
    assert out[-2].startswith("[INFO] Memory not set up yet: the database has no memory tables")
    assert out[-1] == DELETE_LINE


def test_memory_off_with_data(doctor, tmp_path, capsys):
    s = _settings(tmp_path)
    _db(s.db_path, {"enabled": False}, active=2, summaries=3)
    doctor.check_memory(s)
    out = capsys.readouterr().out.splitlines()
    assert ("[INFO] Memory is off: 2 memories, 0 pending suggestions, 3 session summaries; "
            "off means nothing is retrieved, saved or summarised") in out
    assert not any("Session summaries:" in line for line in out)
    assert out[-1] == DELETE_LINE


def test_memory_on(doctor, tmp_path, capsys):
    s = _settings(tmp_path)
    _db(s.db_path, {"enabled": True}, active=4, pending=1)
    doctor.check_memory(s)
    out = capsys.readouterr().out.splitlines()
    assert "[INFO] Memory is on: 4 memories, 1 pending suggestions, 0 session summaries" in out
    assert f"[INFO] Session summaries: on; model {s.summary_model} (effort {s.summary_effort})" in out
    assert out[-1] == DELETE_LINE


def test_memory_never_writes(doctor, tmp_path):
    s = _settings(tmp_path)
    _db(s.db_path, {"enabled": True, "voice_confirm_deletions": True})
    before = s.db_path.read_bytes()
    doctor.check_memory(s)
    assert s.db_path.read_bytes() == before


@pytest.mark.parametrize("small_installed", [True, False])
def test_gpu_benchmark_lines(doctor, tmp_path, capsys, monkeypatch, small_installed):
    from jarvis.voice import gpu, stt as stt_mod

    s = _settings(tmp_path)
    for model in ["base.en"] + (["small.en"] if small_installed else []):
        (s.models_dir / "whisper" / model).mkdir(parents=True)
        (s.models_dir / "whisper" / model / "model.bin").write_bytes(b"")
    found = {"whisper": True}
    monkeypatch.setattr(doctor, "nvidia_smi", lambda: "NVIDIA GeForce RTX 4070 Laptop GPU, 566.14, 8188 MiB")
    monkeypatch.setattr(doctor, "speech_sample", lambda s, text: np.zeros(16000 * 5, dtype=np.float32))
    monkeypatch.setattr(gpu, "cuda_device_count", lambda: 1)
    monkeypatch.setattr(gpu, "probe", lambda path, ct: types.SimpleNamespace(ok=True, detail="float16", seconds=2.0))
    loaded = []

    class FakeSTT:
        def __init__(self, models_dir, model, device, compute, lang):
            loaded.append((model, device, compute))

        def load(self):
            pass

        def transcribe(self, audio, final):
            return "ok"

    monkeypatch.setattr(stt_mod, "SpeechToText", FakeSTT)
    monkeypatch.setattr(doctor.time, "perf_counter", iter(range(0, 10_000, 1)).__next__)

    capsys.readouterr()
    found.update(doctor.check_models(s) | {"whisper": True, "voices": True})
    small_line = "[INFO] Whisper 'small.en' (used instead on a working GPU): "
    models_out = capsys.readouterr().out
    if small_installed:
        assert small_line + "installed" in models_out
    else:
        assert small_line + "not downloaded; the GPU would use 'base.en'. " \
            "Run: python scripts/download_models.py --whisper small.en" in models_out

    doctor.check_gpu(s, found, benchmark=True)
    out = capsys.readouterr().out
    assert "[ OK ] GPU self-test passed" in out
    assert "[ OK ] Whisper base.en on CPU: " in out and "[ OK ] Whisper base.en on CUDA: " in out
    assert "[INFO] GPU speed-up: " in out and "x (base.en, CPU vs GPU)" in out
    if small_installed:
        assert loaded == [("base.en", "cpu", "int8"), ("base.en", "cuda", "float16"), ("small.en", "cuda", "float16")]
        assert "[ OK ] Whisper small.en on CUDA: " in out
        assert "[INFO] Speech recognition model on this GPU: small.en: " in out
    else:
        assert loaded == [("base.en", "cpu", "int8"), ("base.en", "cuda", "float16")]
        assert "small.en" not in out
    assert "[FAIL]" not in out and "[WARN]" not in out
