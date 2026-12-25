import unicodedata

KEEP = "\n\t"


def sanitize(text: str) -> str:
    """Text from a model or a project, safe to print: no escape codes, no invisible characters."""
    return "".join(c for c in text if c in KEEP or unicodedata.category(c)[0] != "C")
