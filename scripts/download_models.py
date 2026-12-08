"""Download the local speech models JARVIS uses.

    python scripts/download_models.py                 # defaults
    python scripts/download_models.py --whisper small.en --voice en_US-ryan-high

Models are stored under <repo>/models (override with JARVIS_MODELS_DIR):
    models/whisper/<name>/      faster-whisper (CTranslate2) speech recognition
    models/piper/<voice>.onnx   Piper voices (+ .onnx.json config)

Downloads come from Hugging Face (Systran/faster-whisper-*, rhasspy/piper-voices).
After this, speech recognition and synthesis run fully offline.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
DEFAULT_WHISPER = "base.en"
DEFAULT_VOICES = [
    "en_GB-alan-medium",                  # British male: the default JARVIS voice
    "en_GB-northern_english_male-medium", # British male, warmer
    "en_US-ryan-high",                    # American male, high quality
    "en_GB-jenny_dioco-medium",           # British female
]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--whisper", default=os.environ.get("JARVIS_STT_MODEL", DEFAULT_WHISPER),
                    help="faster-whisper model: tiny.en, base.en, small.en, medium.en, small, large-v3 ...")
    ap.add_argument("--voice", action="append", help="Piper voice id (repeatable). Default: a curated set.")
    ap.add_argument("--models-dir", default=os.environ.get("JARVIS_MODELS_DIR", str(REPO / "models")))
    ap.add_argument("--skip-whisper", action="store_true")
    ap.add_argument("--skip-voices", action="store_true")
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

    print("All models ready." if ok else "Some downloads failed; see messages above.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
