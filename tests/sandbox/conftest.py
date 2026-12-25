import subprocess
import uuid
from collections.abc import AsyncIterator, Iterator

import pytest

from agentforge.sandbox.build import SOURCE, build_images, context_hash, image_contexts
from agentforge.sandbox.docker import RUN, DockerSandbox


def ours(run_id: str) -> list[str]:
    """Everything Docker still holds for a run."""
    label = f"label={RUN}={run_id}"
    listings = (["ps", "-aq"], ["network", "ls", "-q"])
    return [
        line
        for command in listings
        for line in subprocess.run(
            ["docker", *command, "--filter", label], capture_output=True, text=True, check=True
        ).stdout.splitlines()
    ]


@pytest.fixture(scope="session")
def images() -> None:
    """Builds the images, unless they were already made from the present source."""
    with image_contexts() as contexts:
        if any(built_from(tag) != context_hash(path) for tag, path in contexts.items()):
            build_images()


def built_from(image: str) -> str:
    label = f'{{{{index .Config.Labels "{SOURCE}"}}}}'
    command = ["docker", "image", "inspect", "--format", label, image]
    return subprocess.run(command, capture_output=True, text=True, check=False).stdout.strip()


@pytest.fixture
def run_id() -> Iterator[str]:
    id = uuid.uuid4().hex[:12]
    yield id
    assert ours(id) == []


@pytest.fixture
async def docker(images: None, run_id: str) -> AsyncIterator[DockerSandbox]:
    sandbox = DockerSandbox(run_id, allow=["pypi.org", "files.pythonhosted.org"])
    yield sandbox
    await sandbox.close()
