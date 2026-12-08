"""Voice subsystem (Phase 2): local speech recognition and synthesis.

    vad.py      streaming Silero voice-activity detection + utterance segmenter
    stt.py      faster-whisper speech-to-text
    tts.py      Piper text-to-speech
    text.py     markdown -> speakable sentences, incremental sentence chunking
    prefs.py    persisted voice preferences
    session.py  per-connection listening pipeline and spoken-reply pipeline
    engines.py  shared, lazily loaded model instances

Audio never leaves the machine. Raw microphone audio is held in memory only
for the utterance being transcribed, unless the user opts in to retention.
"""
