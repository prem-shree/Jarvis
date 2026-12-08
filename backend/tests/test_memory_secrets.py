import pytest

from jarvis.memory.secrets import REDACTED, check, find, redact

POSITIVE = [
    ("my password is swordfish", "credential"),
    ("the password for my bank is hunter", "credential"),
    ("PIN: 4821", "credential"),
    ("my pin number is 1234", "credential"),
    ("the wifi password is Tr0ub4dor&3", "credential"),
    ("recovery code = ABCD-1234", "credential"),
    ("token: 9f8e7d6c5b4a39281706aBcD", "credential"),
    ("my api key is sk-ant-api03-abcdefghijklmnop", "anthropic_key"),
    ("sk-proj1234567890abcdefghijkl", "api_key"),
    ("AKIAIOSFODNN7EXAMPLE", "aws_key"),
    ("ghp_abcdefghijklmnopqrstuvwxyz0123", "github_token"),
    ("xoxb-1234567890-abcdefghij", "slack_token"),
    ("AIzaSyA1234567890abcdefghijklmnopqrstu", "google_key"),
    ("eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U", "jwt"),
    ("-----BEGIN RSA PRIVATE KEY-----", "private_key"),
    ("card 4111 1111 1111 1111", "card_number"),
    ("IBAN GB82 WEST 1234 5698 7654 32", "iban"),
    ("sort code 12-34-56 account 12345678", "bank_account"),
    ("xK9#mQ2$vL8@pR5!wN3^zT7&", "high_entropy"),
]
NEGATIVE = [
    "my wifi is called Skynet", "call me on 07700 900123", "meeting on 2026-12-14 at 10:30",
    "the password policy is strict", "the password policy at work is strict",
    "the secret to good coffee is fresh beans", "I logged in at 9", "my sister Priya lives in Leeds",
    "I take coffee black, no sugar", "flight BA0123 departs 14:05", "my postcode is LS1 4AP",
    "the token ring network is old", "https://example.com/docs/getting-started", "it costs 1,234,567 pounds",
    "my password is stored in 1Password", "phone +44 20 7946 0958", "version 2.18.0",
    "card ending 1234", "order number 4111111111111112", "see C:/Users/me/Documents/Reports/2026",
    "email me at someone.name@example.com tomorrow",
]


@pytest.mark.parametrize("text,kind", POSITIVE)
def test_detects_credentials(text, kind):
    kinds = [f.kind for f in find(text)]
    assert kind in kinds, kinds
    assert check(text) is not None
    assert REDACTED in redact(text)


@pytest.mark.parametrize("text", NEGATIVE)
def test_leaves_ordinary_facts_alone(text):
    assert find(text) == [], [f.kind for f in find(text)]
    assert check(text) is None and redact(text) == text


def test_redaction_keeps_the_rest_of_a_summary():
    s = "We set up the router; the admin password is Tr0ub4dor&3 and the guest network is Skynet."
    out = redact(s)
    assert "Tr0ub4dor" not in out and "guest network is Skynet" in out and REDACTED in out
