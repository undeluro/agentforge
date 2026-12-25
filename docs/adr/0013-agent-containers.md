# ADR-0013: Agents run in throw-away Docker containers behind the core

**Status:** Proposed · **Date:** 2026-12-06 (replaces the first version of the same day: only named commands in Docker, packages after approval) · **Pattern:** Adapter (`Sandbox`) · **Related:** ADR-0001, ADR-0002, ADR-0005, ADR-0009, [Physical architecture](../architecture/Architecture_Physical.png), threats T-S6, T-T10, T-I7, T-I8, T-D5, T-E6, T-E7, T-E8

## Context / Problem

Agents must be able to check their own work: run tests and linters, use the project's toolchain, install the packages a test needs. That means running code the agent wrote, and package install scripts, on a copy of the user's files. This code is untrusted: it may delete or read files, send data out, use the machine for something else or loop forever. The first version of this ADR ran only named commands in a container and installed packages after human approval; a walkthrough showed it needs file lists for every command, an approval for every package set, and lockfile hashes the agent cannot know. The solution must work the same on Linux, Windows and macOS and must not need root.

## Decision

- **Every agent attempt runs in its own container** from the image `agentforge-agent` (Python 3.12 + the agent runtime; a project can extend it with its own `Dockerfile` `FROM agentforge-agent` in the build context `.agentforge/image/`, inside the deny-listed `.agentforge/`, built only by the user's `agentforge build-image`, from that directory only). `docker create` always sets `--user 10001:10001`, the agent runtime's entrypoint and the security options below, whatever the project image says. The container is removed afterwards.
- **`Sandbox` interface** (Adapter) with `DockerSandbox` (calls the `docker` CLI) and `FakeSandbox` (a local process in a temporary directory; in `tests/`, not in the installed package). Only the core's `AgentSupervisor` uses it; agents never see Docker. The CLI builds only `DockerSandbox`; without Docker, or with Docker Engine older than 26.0.0 (CVE-2024-29018), the run is refused. Every container start (planner, worker, rework, retry, reviewer) goes through one supervisor queue limited by `max_parallel_agents` (3); check containers have their own limit `max_parallel_checks` (2).
- **Container rules:**
  - non-root user `agent` (uid 10001), `--cap-drop ALL`, `--security-opt no-new-privileges`, Docker's default seccomp profile;
  - read-only root filesystem; `/work` is a writable volume, `HOME` and `/tmp` are `--tmpfs` with `size=512m`;
  - `--cpus 2`, `--memory 2g`, `--pids-limit 512`, `/work` 1 GiB (the supervisor measures it every 2 s as the length of a `docker cp` stream, over it `docker kill`; a burst between two polls is a residual risk), wall-clock limit per attempt (5 min), then `docker kill`; a container waiting for a human approval is `docker pause`d, its timer paused, and unpaused after the decision;
  - environment without keys or Docker variables, only the proxy settings;
  - no host folder is mounted: the subtask's view of the snapshot is copied in with `docker cp` (a tar stream) before the agent starts, and `/work` is copied out the same way at submit. The core reads the copy-out stream in memory and never extracts it to disk; deny-list and original `.gitignore` paths are skipped unread and count toward no limit; for every other path it accepts only regular files, directories and symlinks equal to the attempt base (a new or changed symlink, a hardlink, FIFO or device → `submit_rejected`), normalises modes to 0644/0755 and paths as on input, and aborts over 10 MiB per file or 100 MiB per change set (`submit_rejected`).
- **Network:** each container is attached only to its own internal Docker network, which only the proxy also joins, so containers cannot reach each other. It gets no external DNS resolver; only the proxy resolves names (CONNECT by host name to port 443 only, IP literals refused, a name resolving to a private, loopback, link-local or Docker address refused). The network is removed with its container; containers and networks left by a crashed run are removed at start (found by label; the label also names the process that made them, so a second run at the same time is not touched). A container whose agent has no `shell` toolset (planner, reviewers, non-code workers) gets no network at all (`--network none`); check containers keep the proxy. The bridge of the network has no address of its own (`inhibit_ipv4`), so the host is not reachable through it either. Its single exit is `agentforge-proxy`, an HTTPS forward proxy that allows only the hosts in the run config (default `pypi.org`, `files.pythonhosted.org`; `[]` means no network). The model is never reached from the container: the core calls it (ADR-0001, ADR-0009).
- **Inside the container the agent is free:** `shell` runs any command (tests, linters, `pip install`), limited to 120 s and 64 KiB of output per call. Packages go to `HOME` (`PIP_USER=1`), not to `/work`. Installed packages stay in that container; a project dependency reaches the result only if the agent edits the dependency file, which the reviewer sees and `report.json` lists as a change to a flagged path (design.md, Run configuration).
- **What leaves the container:** `model_request`, core tools and `submit`. At submit the core compares `/work` with the attempt's base (the files copied in + the subtask's own previous change set), ignoring deny-list paths and matches of the original snapshot's `.gitignore` (caches, build output); a changed or deleted base file outside `scope.write`, or a change not matching `[scope] write_max`, is refused with `submit_rejected` so the agent can undo it (a deletion counts only for a file that was copied in); a new file outside `scope.write` is dropped unread and listed as a warning in `submit_ok`; the change set is every file inside `scope.write` that differs from the current accepted view. Planner and reviewer changes are discarded.
- **Reviewers** get the accepted view plus the candidate's change set, but no `shell`: code under review would run as the same user as the reviewer runtime and could write a forged approving `Verdict` to its channel. The agent runtime starts with `python -I` from `/opt/agentforge` and never imports or runs anything from `/work`. A reviewer runs tests with the core tool `run_check(command)`; the core starts a separate **check container** (same image and rules, no channel, no agent runtime) and returns the exit code (set by the core, outside the text) and the output as `UntrustedContent`.
- **Platforms:** Linux — Docker Engine in rootless mode (recommended; then no part of AgentForge runs as root); Windows and macOS — Docker Desktop or another Docker-compatible engine, where the engine runs inside a VM. The core uses only `docker version`, `network`, `create`, `cp`, `start`, `pause`, `unpause`, `kill`, `rm` and `ps` (to find containers of ours by label); `docker build` runs only in `agentforge build-image`.

## Rejected alternatives

| Alternative | Why rejected |
|---|---|
| Agents on the host, only named commands in containers (first version) | Needs file lists per command, approval of every package set and hashes the agent cannot know; the agent process itself stays unisolated |
| Run commands directly on the host | Agent-written code would run with the user's rights, network and files |
| Full network access in the container | Agent-written code or a malicious package could send the user's files out or attack other hosts |
| No network at all | No package installs; every project would need a hand-made image |
| Bind-mount the project folder | Host paths differ between Windows, macOS and Linux; a VM-based engine shares only some folders; a mistake would expose the real files. `docker cp` works everywhere |
| Podman | Equally suitable and rootless by default, but the team chose Docker; a `PodmanSandbox` is possible later behind the same interface |
| bubblewrap / nsjail | Linux only; no images |

## Trade-offs

- ✅ Agents can do real work; no approvals or command lists for ordinary development steps.
- ✅ The same Linux environment on every OS; nothing of the host is visible inside.
- ✅ No root needed (rootless Docker on Linux); no keys and no free network inside the container.
- ❌ Docker is required for real runs; a container start adds about a second per attempt; packages are installed again in each attempt (the proxy can cache them).
- ❌ A malicious package can still run inside the container and influence that agent's work; it can send data out only to the allowed hosts (or, through its agent, in model requests the core logs), and its effect reaches the user only through a reviewed change.
- ❌ A check container per `run_check` adds another container start for reviewers.
- ❌ A kernel or container-engine bug could allow an escape (residual risk); Docker in non-rootless mode on Linux has a root daemon.

## Verification

Tests in `tests/sandbox/` (need Docker; run in CI on `ubuntu-latest`): a host outside the allow-list is unreachable, two agent containers cannot reach each other (`test_containers_cannot_reach_each_other`), a new symlink in `/work` is refused at submit, PyPI is reachable through the proxy, the process runs as uid 10001, the environment has no keys and no Docker variables, only the subtask's view is visible, a hung agent is killed at the time limit, a fork bomb stops at the process limit, changes outside `scope.write` are refused at submit and new files outside it dropped, a container without `shell` has no network, caches and `.gitignore` matches are not counted as changes, a reviewer has no `shell`, a check container has no channel. Unit and scenario tests use `FakeSandbox`. Scenario 8 in the design.
