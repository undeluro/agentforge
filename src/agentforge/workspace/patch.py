"""Writes a diff that `git apply` accepts."""

import difflib
import hashlib
import zlib
from base64 import b85encode

from agentforge.workspace.files import Files, FileVersion

MAX_DIFF_LINES = 20_000
CONTEXT = 3


def make_patch(old: Files, new: Files) -> str:
    changed = [p for p in sorted({*old, *new}) if old.get(p) != new.get(p)]
    return "".join(_file_patch(p, old.get(p), new.get(p)) for p in changed)


def _file_patch(path: str, old: FileVersion | None, new: FileVersion | None) -> str:
    a, b = _quote(f"a/{path}"), _quote(f"b/{path}")
    head = f"diff --git {a} {b}\n"

    if old is None:
        head += f"new file mode {_mode(new)}\n"
    elif new is None:
        head += f"deleted file mode {_mode(old)}\n"
    elif _mode(old) != _mode(new):
        head += f"old mode {_mode(old)}\nnew mode {_mode(new)}\n"

    before, after = _content(old), _content(new)

    if before == after:
        return head

    old_lines, new_lines = _lines(before), _lines(after)

    if old_lines is None or new_lines is None:
        head += f"index {_blob(old)}..{_blob(new)}\nGIT binary patch\n"
        return head + _binary(after) + _binary(before)

    tab_a, tab_b = "\t" if " " in a else "", "\t" if " " in b else ""
    head += f"--- {a + tab_a if old else '/dev/null'}\n+++ {b + tab_b if new else '/dev/null'}\n"
    return head + _hunks(old_lines, new_lines)


def _hunks(old: list[str], new: list[str]) -> str:
    if len(old) + len(new) > MAX_DIFF_LINES:
        # difflib is too slow for text this long: replace the whole file.
        body = [f"-{line}" for line in old] + [f"+{line}" for line in new]
        ranges = f"@@ -{1 if old else 0},{len(old)} +{1 if new else 0},{len(new)} @@\n"
        return ranges + "".join(map(_ended, body))

    diff = list(difflib.unified_diff(old, new, n=CONTEXT))[2:]
    return "".join(map(_ended, diff))


def _ended(line: str) -> str:
    return line if line.endswith("\n") else f"{line}\n\\ No newline at end of file\n"


def _lines(data: bytes) -> list[str] | None:
    """Lines split on \\n only, or None for binary data."""
    if b"\0" in data:
        return None

    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return None

    parts = text.split("\n")
    return [p + "\n" for p in parts[:-1]] + ([parts[-1]] if parts[-1] else [])


def _binary(data: bytes) -> str:
    packed = zlib.compress(data)
    rows = []

    for i in range(0, len(packed), 52):
        chunk = packed[i : i + 52]
        size = len(chunk)
        mark = chr(ord("A") + size - 1) if size <= 26 else chr(ord("a") + size - 27)
        rows.append(mark + b85encode(chunk, pad=True).decode())

    return f"literal {len(data)}\n" + "\n".join(rows) + "\n\n"


def _content(v: FileVersion | None) -> bytes:
    if v is None:
        return b""

    return v.content if v.link is None else v.link.encode()


def _mode(v: FileVersion | None) -> str:
    if v is not None and v.link is not None:
        return "120000"

    return "100755" if v is not None and v.executable else "100644"


def _blob(v: FileVersion | None) -> str:
    if v is None:
        return "0" * 40

    data = _content(v)
    header = f"blob {len(data)}\0".encode()
    return hashlib.sha1(header + data, usedforsecurity=False).hexdigest()


def _quote(name: str) -> str:
    if all(c not in '"\\' and ord(c) >= 32 and ord(c) != 127 for c in name):
        return name

    escaped = "".join(
        f"\\{c}" if c in '"\\' else f"\\{ord(c):03o}" if ord(c) < 32 or ord(c) == 127 else c
        for c in name
    )
    return f'"{escaped}"'
