# ADR-0013: Commands (tests, linters, builds) run in a Docker sandbox

**Status:** Proposed · **Date:** 2026-12-06 · **Patterns:** Adapter (`Sandbox`), Strategy (`DependencyInstaller`) · **Related:** ADR-0002, ADR-0005, [Class diagram 2.3](../class_diagrams/ClassDiagram_OrchestrationCommands.png), threats T-S5, T-T7, T-T8, T-I7, T-I8, T-D5, T-E7, T-E8

## Context / Problem

Without commands, agents cannot run tests, linters or builds: a worker cannot check its own code, and review by another model is the only quality gate. Running commands is risky, because the code being run was written by an agent (untrusted model output): it can delete or read files, use the network to send data out, start endless processes or print text meant to manipulate the next prompt. Installing packages is worse still: it needs the network and runs foreign install scripts. The solution must work the same on Linux, Windows and macOS and must not need root.

## Decision

- **Toolset `commands`** (ADR-0005) with two commands:
  - `run_command(name)` — runs a command that the **user** listed by name in the run config (`agentforge.toml`, e.g. `run_tests = "pytest -q"`, `lint = "ruff check ."`). The agent passes only the name, never a command line. The run config is never part of the snapshot, so agents cannot read or change it.
  - `install_deps()` — dangerous, always goes to the `ApprovalQueue` (see below).
- **`Sandbox` interface** (Adapter) with `DockerSandbox` (calls the `docker` CLI) and `FakeSandbox` (tests and CI without Docker). The core holds the only access to Docker; agent processes never do.
- **One throw-away container per command:**
  - the subtask's view of the snapshot (approved version + its own change set) is streamed into the container as a tar archive on stdin and unpacked into a `tmpfs` at `/work`; no host directory is mounted, so host paths and the host OS do not matter;
  - `--network none`, `--read-only` root filesystem, `--cap-drop ALL`, `--security-opt no-new-privileges`, non-root user `agent` (uid 10001), `--memory 1g`, `--cpus 2`, `--pids-limit 256`, empty environment (no API keys);
  - wall-clock timeout 120 s, then `docker kill`; output capped at 64 KiB (the tail is kept);
  - the container and its files are removed afterwards: **file changes made by a command are discarded**. Files change only through `write_file`, so every change is in the change set and reviewed.
- **Result:** exit code + output, returned to the agent as `UntrustedContent` and stored as a `data` artifact (`command-log`) of the subtask, so the reviewer can read it with `read_artifact`.
- **Image:** `agentforge-sandbox`, built from `sandbox/Dockerfile` in this repository (Python 3.12 slim base pinned by digest, user `agent`, no package manager cache). Built locally, so it works on amd64 and arm64.
- **Packages — a separate, approved phase** (`DependencyInstaller`, Strategy; baseline: `PipInstaller`):
  1. A worker adds a package to the dependency lockfile named in the run config (e.g. `requirements.lock`, with hashes) using `write_file` — an ordinary, reviewed change.
  2. It calls `install_deps()`. The core computes the **difference** to the previous lockfile and puts it into the `ApprovalQueue`; the TUI shows only the new or changed packages.
  3. After approval the core builds the run image `agentforge-run-<run_id>` (`FROM agentforge-sandbox`, `pip install --require-hashes -r requirements.lock`). The network is available **only during this build**.
  4. All later `run_command` calls use the run image, without network. The image is deleted at the end of the run.
- **Platforms:** Linux — Docker Engine in rootless mode (recommended; then no part of AgentForge runs as root); Windows and macOS — Docker Desktop (or any Docker-compatible engine such as Colima), where the engine runs inside a VM. The core uses only `docker build`, `run`, `kill` and `rm`.
- **Without Docker** the toolset `commands` is not available: the plan validation rejects subtasks that need it, everything else works.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| No commands (previous baseline) | Agents cannot check their code; review by a model is the only quality gate |
| Run commands directly on the host | Agent-written code would run with the user's rights, network and files |
| Any shell command, each approved by a human | Many approvals per run; safety depends on attention; the command still runs on the host |
| Podman | Equally suitable and rootless by default, but the team chose Docker; the `Sandbox` interface allows a `PodmanSandbox` later without core changes |
| bubblewrap / nsjail | Linux only; no images, so dependencies would have to be installed on each machine |
| Bind-mount the snapshot into the container | Host paths differ between Windows, macOS and Linux and VM-based engines share only some folders; a tar stream works everywhere |
| Network on during commands, or `pip install` inside `run_command` | Agent-written code could download anything and send data out |
| Also containerise every agent process | Bigger change of ADR-0001 and the physical setup; commands are where agent-written code runs, so they are isolated first. Kept as an extension |

## Trade-offs

- ✅ Workers can run tests and linters; the reviewer sees the command log, not only the diff.
- ✅ The same Linux environment on every OS; runs are reproducible from the image and the lockfile.
- ✅ No root needed (rootless Docker on Linux); no host files or keys inside the container; no network while agent code runs.
- ✅ New engine or package manager = new `Sandbox` or `DependencyInstaller` implementation.
- ❌ Docker is a new requirement for users of the `commands` toolset; container start adds about 0.5–1 s per command.
- ❌ Commands cannot change files (e.g. a formatter); the agent must apply such changes with `write_file`.
- ❌ A kernel or container-engine bug could still allow an escape (residual risk); Docker in non-rootless mode on Linux has a root daemon.

## Verification

Tests in `tests/sandbox/` (need Docker; run in CI on `ubuntu-latest`): no network inside the container, timeout kills the container, output is truncated at 64 KiB, the process runs as uid 10001, the environment has no keys, only snapshot files are visible, file changes are discarded, an unknown command name is rejected, `install_deps` without approval builds nothing, a lockfile line without a hash is rejected. Unit tests of `CommandInvoker` and the scenarios use `FakeSandbox`. Scenario 8 in the design.
