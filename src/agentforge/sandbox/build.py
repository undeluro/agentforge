import hashlib
import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from agentforge.sandbox.base import SandboxError
from agentforge.sandbox.docker import AGENT_IMAGE, PROXY_IMAGE, project_image

PACKAGE = Path(__file__).parent.parent
IMAGES = Path(__file__).parent / "images"
SOURCE = "agentforge.source"
# Parts of the core that no agent needs. The image only gets what may be seen in a container.
NOT_IN_IMAGE = (
    "__pycache__",
    "openai_compatible.py",
    "sandbox",
    "storage",
    "tools",
    "tui",
    "workspace",
    "cli.py",
)


def build_images() -> None:
    """Builds the agent and the proxy image from the installed package."""
    with image_contexts() as contexts:
        for tag, context in contexts.items():
            _build(tag, context)


def project_dockerfile(folder: Path) -> Path | None:
    path = folder / ".agentforge" / "image" / "Dockerfile"
    return path if path.is_file() else None


def build_project_image(folder: Path) -> None:
    _build(project_image(folder), folder / ".agentforge" / "image")


@contextmanager
def image_contexts() -> Iterator[dict[str, Path]]:
    with tempfile.TemporaryDirectory(prefix="agentforge-build-") as folder:
        agent, proxy = Path(folder, "agent"), Path(folder, "proxy")
        shutil.copytree(IMAGES / "agent", agent)
        shutil.copytree(IMAGES / "proxy", proxy)
        shutil.copytree(PACKAGE, agent / "agentforge", ignore=shutil.ignore_patterns(*NOT_IN_IMAGE))
        shutil.copy(PACKAGE / "sandbox" / "proxy.py", proxy)
        yield {AGENT_IMAGE: agent, PROXY_IMAGE: proxy}


def context_hash(context: Path) -> str:
    digest = hashlib.sha256()

    for path in sorted(p for p in context.rglob("*") if p.is_file()):
        content = hashlib.sha256(path.read_bytes()).hexdigest()
        digest.update(f"{path.relative_to(context).as_posix()}\0{content}\n".encode())

    return digest.hexdigest()


def _build(tag: str, context: Path) -> None:
    label = f"{SOURCE}={context_hash(context)}"
    command = ["docker", "build", "--tag", tag, "--label", label, str(context)]

    try:
        done = subprocess.run(command, check=False)
    except FileNotFoundError as error:
        raise SandboxError("the command `docker` was not found") from error

    if done.returncode:
        raise SandboxError(f"the image {tag} could not be built")
