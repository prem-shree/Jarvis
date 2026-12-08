from jarvis.voice.text import SentenceChunker, speakable


def chunk_all(text, step=1):
    c = SentenceChunker()
    out = []
    for i in range(0, len(text), step):
        out += c.feed(text[i:i + step])
    return out + c.flush()


MD = (
    "Good evening, **sir**. Dr. Smith said it's 3.5 degrees!\n\n## Plan\n"
    "1. Check [the docs](https://x.y).\n2. Run it\n\n```python\nprint('hi')\n```\n"
    "| a | b |\n|---|---|\n| 1 | 2 |\n\nSee https://example.com for more. Done"
)
EXPECTED = [
    "Good evening, sir.", "Dr. Smith said it's 3.5 degrees!", "Plan", "Check the docs.", "Run it",
    "I've put the code on screen.", "The table is on screen.", "See the link on screen for more.", "Done",
]


def test_chunker_char_by_char_matches_expected():
    assert chunk_all(MD, 1) == EXPECTED


def test_chunker_any_split_size_is_stable():
    for step in (2, 3, 7, 50, len(MD)):
        assert chunk_all(MD, step) == EXPECTED


def test_first_sentence_is_released_before_reply_ends():
    c = SentenceChunker()
    assert c.feed("Certainly. ") == ["Certainly."]
    assert c.feed("Working on it") == []
    assert c.flush() == ["Working on it"]


def test_code_and_table_notes_only_once():
    text = "```\na\n```\n```\nb\n```\n|x|\n|y|\nok."
    assert chunk_all(text) == ["I've put the code on screen.", "The table is on screen.", "ok."]


def test_unterminated_code_block_is_not_spoken():
    assert chunk_all("Here:\n```\nsecret = 1\nmore") == ["Here:", "I've put the code on screen."]


def test_speakable():
    assert speakable("**Bold** and `code` and _it_.") == "Bold and code and it."
    assert speakable("") == ""


def test_early_first_clause_starts_speech_sooner():
    c = SentenceChunker(early_first=True)
    assert c.feed("Certainly, Administrator, the forecast for tomorrow looks dry, ") == [
        "Certainly, Administrator, the forecast for tomorrow looks dry,"]
    # Only the first piece is cut at a clause; the rest waits for sentences.
    assert c.feed("with a light wind, and a high of twelve. Next") == ["with a light wind, and a high of twelve."]
    assert c.flush() == ["Next"]


def test_early_first_waits_for_enough_words_and_ignores_numbers():
    c = SentenceChunker(early_first=True)
    assert c.feed("Yes, of course, ") == []                  # too short to cut
    assert c.feed("it costs about 1,000 pounds or so") == []  # "1,000" is not a clause break
    assert c.feed(". Then") == ["Yes, of course, it costs about 1,000 pounds or so."]


def test_early_first_off_by_default_keeps_phase2_behaviour():
    c = SentenceChunker()
    assert c.feed("Certainly, Administrator, the forecast for tomorrow looks dry, ") == []
