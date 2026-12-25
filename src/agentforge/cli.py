import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import ValidationError

from agentforge.agents.registry import AgentRegistry, default_registry
from agentforge.core.assembly import RunParts, build_run
from agentforge.core.config import CONFIG_FILE, Limits, RunConfig
from agentforge.core.orchestrator import RunRequest
from agentforge.core.run import Run
from agentforge.providers.base import LLMProvider
from agentforge.providers.openai_compatible import OpenAICompatibleProvider
from agentforge.sandbox.base import SandboxError
from agentforge.sandbox.build import build_images, build_project_image, project_dockerfile
from agentforge.sandbox.docker import AGENT_IMAGE, DockerSandbox, project_image
from agentforge.security.keys import RoleKeys, load_hmac_key
from agentforge.storage.paths import data_dir
from agentforge.storage.sqlite import SqliteRunStorage
from agentforge.tui.app import AgentForgeApp
from agentforge.tui.sanitize import sanitize
from agentforge.tui.view import TuiView


class SetupError(Exception):
    """Something the user has to set up before a run."""


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agentforge")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="work on a task in a folder")
    run.add_argument("folder", type=Path)
    commands.add_parser("build-image", help="build the container images")
    arguments = parser.parse_args(argv)

    try:
        if arguments.command == "run":
            run_app(arguments.folder)
        else:
            build(Path.cwd())
    except (SetupError, SandboxError) as error:
        print(f"agentforge: {error}", file=sys.stderr)
        return 1

    return 0


def run_app(folder: Path) -> None:
    folder = folder.resolve()

    if not folder.is_dir():
        raise SetupError(f"{folder} is not a folder")

    try:
        config = RunConfig.load(folder)
    except (ValidationError, ValueError) as error:
        raise SetupError(f"{CONFIG_FILE} is not valid: {sanitize(str(error))}") from error

    registry = default_registry()
    providers, keys = connect(registry, config)

    base = data_dir()
    storage = SqliteRunStorage(base / "runs.db")
    hmac_key = load_hmac_key(base / "hmac.key")

    async def start(task: str, budget: float, view: TuiView) -> RunParts:
        run = Run(folder=folder, task=task)
        image = project_image(folder) if project_dockerfile(folder) else AGENT_IMAGE
        sandbox = DockerSandbox(run.id, config.network.allow, image)

        try:
            await sandbox.open()
            return build_run(
                RunRequest(folder, task, Limits(run_usd=budget), config),
                run=run,
                sandbox=sandbox,
                providers=providers,
                keys=keys,
                storage=storage,
                hmac_key=hmac_key,
                data_dir=base,
                view=view,
                registry=registry,
            )
        except BaseException:
            await sandbox.close()
            raise

    AgentForgeApp(folder, config, start, storage, hmac_key).run()


def connect(
    registry: AgentRegistry, config: RunConfig, env: Mapping[str, str] = os.environ
) -> tuple[dict[str, LLMProvider], RoleKeys]:
    """Provider addresses and keys of all roles this run can use, from the environment."""
    roles = ["planner", *(r.name for r in registry.worker_roles()), *config.review.roles]
    unknown = [r for r in roles if r not in registry.roles()]

    if unknown:
        raise SetupError(f"[review] roles: unknown role {', '.join(unknown)}")

    providers: dict[str, LLMProvider] = {}
    missing = []

    for name in sorted({registry.config(r).provider for r in roles}):
        variable = f"AGENTFORGE_{name.upper()}_BASE_URL"

        if not (url := env.get(variable)):
            missing.append(variable)
            continue

        try:
            providers[name] = OpenAICompatibleProvider(url)
        except ValueError as error:
            raise SetupError(f"{variable}: {error}") from error

    missing += [v for r in roles if not env.get(v := f"AGENTFORGE_KEY_{r.upper()}")]

    if missing:
        raise SetupError(f"set these environment variables: {', '.join(missing)}")

    return providers, RoleKeys.from_env(roles, env)


def build(folder: Path) -> None:
    build_images()

    if (dockerfile := project_dockerfile(folder)) is None:
        return

    print(f"\n{dockerfile}:\n\n{sanitize(dockerfile.read_text(encoding='utf-8'))}\n")

    if input("Build the project image from it? [y/N] ").strip().lower() == "y":
        build_project_image(folder)


if __name__ == "__main__":
    sys.exit(main())
