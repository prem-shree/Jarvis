"""Download the local speech models JARVIS uses.

    python scripts/download_models.py                 # defaults
    python scripts/download_models.py --whisper small.en --voice en_US-ryan-high

Models are stored under <repo>/models (override with JARVIS_MODELS_DIR):
    models/whisper/<name>/      faster-whisper (CTranslate2) speech recognition
    models/piper/<voice>.onnx   Piper voices (+ .onnx.json config)
    models/wakeword/*.onnx      openWakeWord wake-word models ("Hey JARVIS", ...)

Downloads come from Hugging Face (Systran/faster-whisper-*, rhasspy/piper-voices)
and GitHub (dscripka/openWakeWord release v0.5.1, checked against SHA-256).
After this, wake word, speech recognition and synthesis run fully offline.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import sys
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WHISPER = "base.en"
DEFAULT_VOICES = [
    "en_GB-alan-medium",                  # British male: the default JARVIS voice
    "en_GB-northern_english_male-medium", # British male, warmer
    "en_US-ryan-high",                    # American male, high quality
    "en_GB-jenny_dioco-medium",           # British female
]

WAKEWORD_URL = "https://github.com/dscripka/openWakeWord/releases/download/v0.5.1/{name}"
# Feature models (required) and phrase models, pinned by SHA-256.
WAKEWORD_FILES = {
    "melspectrogram.onnx": "ba2b0e0f8b7b875369a2c89cb13360ff53bac436f2895cced9f479fa65eb176f",
    "embedding_model.onnx": "70d164290c1d095d1d4ee149bc5e00543250a7316b59f31d056cff7bd3075c1f",
    "hey_jarvis_v0.1.onnx": "94a13cfe60075b132f6a472e7e462e8123ee70861bc3fb58434a73712ee0d2cb",
    "hey_mycroft_v0.1.onnx": "c2a311e8fa1338de89c31b3b46dc4dffd4af2f9a8d6ddead48893c2d301b1f18",
    "alexa_v0.1.onnx": "6ff566a01d12670e8d9e3c59da32651db1575d17272a601b7f8a39283dfbae3e",
    "hey_rhasspy_v0.1.onnx": "5a9b3ed3be2910e35780e097905aa9f35a9c10038df47914cf2b3ec4d670f6ea",
}


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def download_wakeword(target: Path) -> bool:
    target.mkdir(parents=True, exist_ok=True)
    ok = True
    for name, digest in WAKEWORD_FILES.items():
        path = target / name
        if path.exists() and _sha256(path) == digest:
            print(f"[wakeword] {name} already present")
            continue
        print(f"[wakeword] downloading {name}")
        tmp = path.with_suffix(".part")
        try:
            with urllib.request.urlopen(WAKEWORD_URL.format(name=name), timeout=60) as resp, open(tmp, "wb") as f:
                while block := resp.read(1 << 16):
                    f.write(block)
            if _sha256(tmp) != digest:
                raise ValueError("checksum mismatch: the download is corrupt or was altered")
            tmp.replace(path)
        except Exception as exc:
            tmp.unlink(missing_ok=True)
            print(f"[wakeword] FAILED {name}: {exc}", file=sys.stderr)
            ok = False
    return ok


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--whisper", default=os.environ.get("JARVIS_STT_MODEL", DEFAULT_WHISPER),
                    help="faster-whisper model: tiny.en, base.en, small.en, medium.en, small, large-v3 ...")
    ap.add_argument("--voice", action="append", help="Piper voice id (repeatable). Default: a curated set.")
    ap.add_argument("--models-dir", default=os.environ.get("JARVIS_MODELS_DIR", str(REPO / "models")))
    ap.add_argument("--skip-whisper", action="store_true")
    ap.add_argument("--skip-voices", action="store_true")
    ap.add_argument("--skip-wakeword", action="store_true")
    args = ap.parse_args()

    models = Path(args.models_dir)
    ok = True

    if not args.skip_whisper:
        from faster_whisper import download_model

        target = models / "whisper" / args.whisper
        if (target / "model.bin").exists():
            print(f"[whisper] {args.whisper} already present at {target}")
        else:
            print(f"[whisper] downloading {args.whisper} -> {target}")
            try:
                download_model(args.whisper, output_dir=str(target))
                print("[whisper] done")
            except Exception as exc:  # network, unknown model name, disk
                print(f"[whisper] FAILED: {exc}", file=sys.stderr)
                ok = False

    if not args.skip_voices:
        from piper_tts.download_voices import download_voice

        voice_dir = models / "piper"
        voice_dir.mkdir(parents=True, exist_ok=True)
        for voice in args.voice or DEFAULT_VOICES:
            if (voice_dir / f"{voice}.onnx").exists() and (voice_dir / f"{voice}.onnx.json").exists():
                print(f"[piper] {voice} already present")
                continue
            print(f"[piper] downloading {voice}")
            try:
                download_voice(voice, voice_dir)
            except Exception as exc:
                print(f"[piper] FAILED {voice}: {exc}", file=sys.stderr)
                ok = False

    if not args.skip_wakeword:
        ok = download_wakeword(models / "wakeword") and ok

    print("All models ready." if ok else "Some downloads failed; see messages above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
