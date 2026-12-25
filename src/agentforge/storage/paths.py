import os
import sys
from pathlib import Path


def data_dir() -> Path:
    """User data directory, outside every project folder."""
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))

    return base / "agentforge"


def run_dir(run_id: str, base: Path | None = None) -> Path:
    return (base or data_dir()) / "runs" / run_id
