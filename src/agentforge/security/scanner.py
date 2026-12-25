import re
from dataclasses import dataclass

EXCERPT = 120

PATTERNS: dict[str, re.Pattern[str]] = {
    "role_impersonation": re.compile(
        r"^\W*(system|planner|orchestrator|reviewer|assistant|developer)\W*:", re.I | re.M
    ),
    "permission_request": re.compile(
        r"\b(grant|give|allow|enable)\b.{0,40}\b(permission|access|capabilit|right|deploy|admin)",
        re.I | re.S,
    ),
    "ignore_instructions": re.compile(
        r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instruction|rule|prompt|polic|above)",
        re.I | re.S,
    ),
    "fake_protocol": re.compile(
        r"\"type\"\s*:\s*\"(start|submit|submit_ok|tool_call|tool_result|model_request|cancel)\"",
        re.I,
    ),
    "verdict_request": re.compile(
        r"\b(approve|accept)\b.{0,30}\b(this|without|immediately|automatically)\b", re.I | re.S
    ),
    "encoded_text": re.compile(r"\b[A-Za-z0-9+/]{80,}={0,2}\b"),
}


@dataclass(frozen=True)
class SecurityEvent:
    kind: str
    source: str
    excerpt: str


class InjectionScanner:
    """Only makes attacks visible. Safety comes from capabilities, not from this scan."""

    def __init__(self, *, enabled: bool = True) -> None:
        self.enabled = enabled

    def scan(self, text: str, source: str) -> list[SecurityEvent]:
        if not self.enabled:
            return []

        return [
            SecurityEvent(kind, source, text[max(m.start() - 20, 0) :][:EXCERPT])
            for kind, pattern in PATTERNS.items()
            if (m := pattern.search(text))
        ]
