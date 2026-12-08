import anthropic
import httpx2
import pytest

from jarvis.brain.llm import FALLBACK_BETA, LLMService, LLMUnavailable, build_messages
from jarvis.config import Settings
from tests.fakes import FakeClient


def make(fake, **kw):
    return LLMService(Settings(_env_file=None, anthropic_api_key="k", **kw), client=fake)


def test_build_messages_drops_leading_assistant_and_empty():
    rows = [
        {"role": "assistant", "content": "orphan"},
        {"role": "user", "content": "hi"},
        {"role": "assistant", "content": "  "},
        {"role": "user", "content": "again"},
    ]
    assert build_messages(rows) == [
        {"role": "user", "content": "hi"},
        {"role": "user", "content": "again"},
    ]


def test_request_params_shape():
    svc = make(FakeClient(), effort="low")
    p = svc.request_params([{"role": "user", "content": "hello"}])
    assert p["model"] == "claude-opus-5-5"
    assert p["output_config"] == {"effort": "low"}
    assert p["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "JARVIS" in p["system"][0]["text"] and "Administrator" in p["system"][0]["text"]
    assert p["messages"][0] == {"role": "user", "content": "hello"}
    assert p["messages"][-1]["role"] == "system" and "local time" in p["messages"][-1]["content"]
    assert p["betas"] == [FALLBACK_BETA] and p["fallbacks"] == "default"
    assert "thinking" not in p and "temperature" not in p


def test_request_params_without_fallback():
    p = make(FakeClient(), refusal_fallback=False).request_params([{"role": "user", "content": "x"}])
    assert "betas" not in p and "fallbacks" not in p


def test_request_params_requires_user_message():
    with pytest.raises(ValueError):
        make(FakeClient()).request_params([{"role": "assistant", "content": "x"}])


async def collect(svc, history):
    return [e async for e in svc.stream_reply(history)]


async def test_stream_yields_thinking_deltas_and_done():
    fake = FakeClient().script("Good ", "evening.")
    events = await collect(make(fake), [{"role": "user", "content": "hi"}])
    assert [e.type for e in events] == ["thinking", "delta", "delta", "done"]
    done = events[-1]
    assert done.text == "Good evening."
    assert done.info["stop_reason"] == "end_turn" and done.info["output_tokens"] == 5
    assert fake.streams[0].closed


async def test_final_text_is_authoritative():
    # e.g. a fallback model took over mid-stream: the final message wins
    fake = FakeClient().script("partial", final_text="Complete answer.")
    events = await collect(make(fake), [{"role": "user", "content": "hi"}])
    assert events[-1].text == "Complete answer."


async def test_refusal_and_truncation_messages():
    fake = FakeClient().script(stop_reason="refusal", final_text="").script(
        "long", stop_reason="max_tokens")
    svc = make(fake)
    refusal = await collect(svc, [{"role": "user", "content": "x"}])
    assert "can't help" in refusal[-1].text
    trunc = await collect(svc, [{"role": "user", "content": "x"}])
    assert "truncated" in trunc[-1].text


async def test_api_errors_become_friendly():
    err = anthropic.APIConnectionError(request=httpx2.Request("POST", "https://api.anthropic.com"))
    fake = FakeClient().script(error=err)
    with pytest.raises(LLMUnavailable, match="can't reach"):
        await collect(make(fake), [{"role": "user", "content": "x"}])


async def test_missing_credentials_with_real_sdk(monkeypatch):
    # Real SDK client, no credentials anywhere: must fail with a clear message.
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_PROFILE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("HOME", "/nonexistent")
    monkeypatch.setenv("XDG_CONFIG_HOME", "/nonexistent")
    svc = LLMService(Settings(_env_file=None, anthropic_api_key=None))
    with pytest.raises(LLMUnavailable, match="ANTHROPIC_API_KEY"):
        await collect(svc, [{"role": "user", "content": "x"}])


def test_spoken_turn_asks_for_speech_friendly_reply():
    svc = make(FakeClient())
    typed = svc.request_params([{"role": "user", "content": "hi"}])["messages"][-1]["content"]
    spoken = svc.request_params([{"role": "user", "content": "hi"}], spoken=True)["messages"][-1]["content"]
    assert "spoken" not in typed
    assert "spoken" in spoken and "no markdown" in spoken
    # The persona (cached prefix) is identical either way.
    assert svc.request_params([{"role": "user", "content": "x"}])["system"] == svc.request_params(
        [{"role": "user", "content": "x"}], spoken=True)["system"]
    assert "Voice conversation" in svc.persona
