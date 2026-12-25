from pathlib import Path

import agentforge


def test_package_has_no_fakes() -> None:
    root = Path(agentforge.__file__).parent
    offenders = [
        p.name
        for p in root.rglob("*.py")
        if "fake" in p.name.lower() or "class Fake" in p.read_text()
    ]

    assert offenders == []
