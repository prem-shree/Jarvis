"""Test server for the browser E2E suite.

Runs the REAL backend with the REAL speech models; only the LLM is replaced by
a scripted stand-in, so the tests need no API key and are deterministic.
Also renders the spoken test audio (with Piper) used as the fake microphone.

    python e2e/server.py --port 8799 --db /tmp/e2e.db --make-audio e2e/.cache
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from jarvis.config import Settings  # noqa: E402
from jarvis.main import create_app  # noqa: E402
from tests.fakes import FakeClient  # noqa: E402
from types import SimpleNamespace as NS  # noqa: E402

LONG_REPLY = " ".join(
    f"Point {i}: the archives describe this in considerable detail, and I could go on for some time."
    for i in range(1, 25)
)


class ScriptedLLM(FakeClient):
    """Short answer for the capital question; a long one for 'story' requests.

    With memory on (tools offered) it calls the memory tools the way a real
    model would for "remember that ...", an incidental preference ("I love
    ...") and "forget everything about ...". The backend decides what each
    call may do, exactly as with Claude.
    """

    def _say(self, reply: str, **params):
        words = [w + " " for w in reply.split(" ")]
        self.scripts.append(dict(chunks=words, stop_reason="end_turn", delay=0.01, error=None, final_text=reply))
        return super()._stream(**params)

    def _tool(self, name: str, inp: dict, **params):
        self.scripts.append(dict(chunks=(), stop_reason="tool_use", delay=0.0, error=None, final_text="",
                                 tool_calls=[(name, inp)]))
        return super()._stream(**params)

    async def _create(self, **params):
        """Session summaries (non-streaming, structured): a digest naming the
        first user message, so a test can see which session it came from."""
        self.created.append(params)
        content = params["messages"][0]["content"]
        m = re.search(r'<message role="user">(.*?)</message>', content)
        first = html.unescape(m.group(1)) if m else "the session"
        digest = {"title": f"About: {first[:40]}", "summary": f"The user said: {first[:100]}",
                  "decisions": [], "open_threads": [], "proposed_memories": []}
        return NS(content=[NS(type="text", text=json.dumps(digest))], stop_reason="end_turn",
                  model=params["model"], usage=NS(input_tokens=900, output_tokens=120))

    def _stream(self, **params):
        users = [m for m in params["messages"] if m["role"] == "user"]
        content = users[-1]["content"]
        if isinstance(content, list):          # tool results came back
            results = " ".join(str(r.get("content", "")) for r in content)
            if "confirmation card" in results:
                return self._say("I've put the full list on your screen.", **params)
            if "Saved as memory" in results:
                return self._say("Noted. I'll remember that.", **params)
            return self._say("Understood.", **params)
        original = content
        last = content.lower()
        if params.get("tools"):
            m = re.search(r"remember that (.+)", original, re.IGNORECASE)
            if m:
                fact = m.group(1).strip().rstrip(".!") + "."
                return self._tool("remember", {"content": fact[0].upper() + fact[1:], "kind": "fact",
                                               "subject": "", "sensitive": False, "user_asked": True}, **params)
            m = re.search(r"\bi love (\w+)", last)
            if m:
                return self._tool("remember", {"content": f"Loves {m.group(1)}.", "kind": "preference",
                                               "subject": m.group(1), "sensitive": False, "user_asked": False},
                                  **params)
            m = re.search(r"forget (?:everything )?about (?:my )?(\w+)", last)
            if m:
                return self._tool("forget", {"ids": [], "about": m.group(1)}, **params)
        if "coffee" in last:
            return self._say("You take it black, as I recall.", **params)
        if "story" in last or "history" in last:
            reply = LONG_REPLY
        elif "joke" in last:
            reply = "Why did the robot go on holiday? It needed to recharge its batteries."
        else:
            reply = "The capital of France is Paris, Administrator."
        words = [w + " " for w in reply.split(" ")]
        self.scripts.append(dict(chunks=words, stop_reason="end_turn", delay=0.01, error=None, final_text=reply))
        return super()._stream(**params)


def render(tts, voice, text: str) -> np.ndarray:
    rate = tts.sample_rate(voice)
    pcm = b"".join(tts.synthesize(text, voice))
    a = np.frombuffer(pcm, np.int16).astype(np.float32) / 32768
    n = int(len(a) * 48000 / rate)
    # Piper normalises to full scale; a real microphone sits far lower.
    return (0.3 * np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a)).astype(np.float32)


def write_wav(path: Path, audio: np.ndarray) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(48000)
        w.writeframes((np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes())


def make_audio(out: Path) -> None:
    from jarvis.voice.tts import TextToSpeech

    out.mkdir(parents=True, exist_ok=True)
    tts = TextToSpeech(ROOT / "models", "en_US-ryan-high")
    voice = tts.resolve("en_US-ryan-high")   # a different voice from JARVIS's
    sil = lambda s: np.zeros(int(48000 * s), np.float32)  # noqa: E731
    # 1) a single question, then a long silence (the fake device loops the file)
    write_wav(out / "question.wav", np.concatenate([sil(4.0), render(tts, voice, "What is the capital of France?"), sil(60)]))
    # 2) a request for a long answer, then (while JARVIS is talking) a barge-in
    write_wav(out / "barge_in.wav", np.concatenate([
        sil(4.0), render(tts, voice, "Tell me the history of the archives."), sil(9.0),
        render(tts, voice, "Stop. Tell me a joke instead."), sil(60)]))
    # Phase 4 (memory): a spoken "remember", and spoken input after a deletion
    # card opens. None of it may approve the deletion: only the button can.
    write_wav(out / "mem_remember.wav", np.concatenate([
        sil(4.0), render(tts, voice, "Remember that the boiler is serviced in March."), sil(60)]))
    forget = render(tts, voice, "Forget everything about my garden.")
    write_wav(out / "mem_yes.wav", np.concatenate([
        sil(4.0), forget, sil(16.0), render(tts, voice, "Yes, please."), sil(60)]))
    # several approvals in a row, and a voice command
    seq = [sil(4.0), forget, sil(16.0)]
    for said in ("Yes, delete them.", "Confirm.", "Hey Jarvis, confirm the deletion."):
        seq += [render(tts, voice, said), sil(16.0)]   # room for each reply on a slow CPU (Windows CI)
    write_wav(out / "mem_many_yes.wav", np.concatenate(seq + [sil(60)]))
    # you say "No" while a second voice says "Yes, delete them" on top
    other = TextToSpeech(ROOT / "models", "en_GB-northern_english_male-medium")
    ov = other.resolve("en_GB-northern_english_male-medium")
    no, yes = render(tts, voice, "No."), render(other, ov, "Yes, delete them.")
    both = np.zeros(max(len(no), len(yes)), np.float32)
    both[:len(no)] += no
    both[:len(yes)] += 0.9 * yes
    write_wav(out / "mem_overlap.wav", np.concatenate([sil(4.0), forget, sil(16.0), both, sil(60)]))
    # Phase 3 (wake word):
    # 3) talk without the wake word (must be ignored), then "Hey Jarvis" + question
    write_wav(out / "wake.wav", np.concatenate([
        sil(4.0), render(tts, voice, "Tell me the history of the archives."), sil(3.0),
        render(tts, voice, "Hey Jarvis, what is the capital of France?"), sil(60)]))
    # 4) a near-miss name, which must never become a request
    write_wav(out / "nearmiss.wav", np.concatenate([
        sil(3.0), render(tts, voice, "Hey Travis, what is the capital of France?"), sil(2.0),
        render(tts, voice, "Hey Travis, tell me the history of the archives."), sil(60)]))
    # 5) a question without the wake word, late enough to change settings first
    write_wav(out / "late_question.wav", np.concatenate([
        sil(9.0), render(tts, voice, "What is the capital of France?"), sil(60)]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8799)
    ap.add_argument("--db", required=True)
    ap.add_argument("--make-audio", type=Path)
    args = ap.parse_args()
    if args.make_audio:
        make_audio(args.make_audio)
        return
    import uvicorn

    settings = Settings(_env_file=None, anthropic_api_key="e2e", db_path=Path(args.db), port=args.port,
                        allowed_origins=[f"http://127.0.0.1:{args.port}", f"http://localhost:{args.port}"])
    uvicorn.run(create_app(settings, llm_client=ScriptedLLM()), host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
