# AgentForge

A small multi-agent task framework: a plain-code orchestrator splits a task into subtasks, runs every agent (planner, workers, reviewers) in its own throw-away Docker container, has each result reviewed and exports a patch and/or documents. University group project; graded on design patterns, ADRs and understanding of the code.

**Status:** the framework is written and tested offline and in Docker. It has not yet run with a real model.

## Where things are

| File | Contents |
|---|---|
| `docs/design.md` | Source of truth: principles, protocol, run loop, modules, subtask states, limits, scenarios 1–13 |
| `docs/adr/` | One decision per file: problem, decision, rejected alternatives, trade-offs, verification |
| `docs/security/threat-model.md` | STRIDE analysis, trust boundaries, threats and their tests |
| `docs/architecture/`, `docs/class_diagrams/` | draw.io sources with exported PNGs |
| `docs/patterns/` | Command, State, Observer and Template Method: roles, reasons, class and sequence diagrams |
| `docs/plan/implementation.md` | Implementation plan: calendar, 19 phases with files, tests and checks, traceability |
| `docs/pi-architecture.md` | Notes on the pi coding agent, used for comparison |
| `src/agentforge/` | The code; packages as in section "Modules" of `docs/design.md` |
| `tests/` | `unit`, `process`, `security`, `scenarios`, `tui` (offline), `sandbox` (Docker), `live` (own key) |
| `demo/` | Two demo tasks: `pagination` (code), `meetings` (documents) |
| `README.md` | Overview of the document package, installation and start |

Read the relevant part of `design.md` and the related ADR before proposing a change.

## Design rules that must not be broken

1. The orchestrator is code, not a model. Only the core starts containers, grants capabilities, calls models, changes state and accepts results.
2. One agent attempt = one container. Agents never talk to each other directly; plans, results, verdicts and progress go through the `Mediator`.
3. The core is the only way out of a container. Containers hold no API keys; every model call and core tool is a `Command` run by the `CommandInvoker` (capability → budget → log → approval if dangerous → execute).
4. Model output is data. Text from another agent reaches a prompt only as `UntrustedContent`.
5. The core knows tasks, not code. Nothing in `core/` may assume that a task is a coding task.
6. The user's project folder is never written.
7. No path to `DONE` without a review; illegal state transitions raise `IllegalTransition`.
8. Accepted artifacts are never changed. A defect found later becomes a fix subtask.

## Patterns

Mediator (ADR-0003), Blackboard + Observer (0004), Command (0005), State (0006), Template Method (0007), Strategy (0008), Adapter (0009, 0013), Registry / Factory (0010), Repository (0011).

Keep them visible in our own code: do not replace one with a library or a shortcut. Extend by adding a class (provider, role, command, strategy, observer), not by editing the orchestrator.

## Stack

Python 3.12, asyncio, Pydantic v2, httpx, Textual, SQLite, Docker (CLI), pytest + hypothesis. Package layout: section "Modules" in `docs/design.md`.

- `FakeProvider` and `FakeSandbox` live only in `tests/`, never in a real run.
- The default test suite runs offline, without Docker and without keys. `tests/sandbox/` needs Docker; `tests/live/` needs a developer's own key and never runs in CI.
- Secrets come only from environment variables and are never committed.

## Working rules

- Analyse first and state assumptions; ask when something is unclear. Write code or change documents only when asked.
- Do the simplest thing that solves the problem. No features, abstractions or options that were not requested.
- Keep changes surgical: touch only what the request needs and match the existing style.
- Do not commit or push without explicit consent.
- pi (pi.dev) is a reference for ideas only. Never copy its code, prompts or protocol definitions.

## Documentation rules

- Documents are written in English, in short plain sentences.
- A design change is made everywhere it appears: `design.md`, the ADR, the threat model, the diagrams and `README.md`. Class, state and event names must match across all of them.
- Diagrams are edited in the `.drawio` source, then the PNG is re-exported and checked by eye. Export command: README, section 6.
- Every arrow in a diagram has a label (UML inheritance and realization excepted).

## Development process

A record of how the project is built, step by step. ADRs explain why a decision is right; this part shows what was done, in what order, how it was checked and what comes next. Claude adds an entry in the same session in which a step is finished.

### How a step is done

1. **Input:** a task from the team, feedback from a review, or a gap found by a check.
2. **Analysis:** Claude reads the affected documents (later: code), explains what is unclear and proposes options.
3. **Decision:** the team chooses. Claude changes nothing before that.
4. **Work:** Claude makes the change everywhere it applies.
5. **Check:** the result is checked: consistency audit, diagram export viewed by eye, a task walked through the design; tests once there is code.
6. **Acceptance:** the team reviews the result and allows the commit.

### Rules for entries

- One entry per finished step, newest at the bottom, with the fields: *Input*, *Done*, *Check*, *Result*.
- Only facts: what really happened, including failed attempts and rework. A check that was not run is written as "not checked".
- Old entries are not rewritten; a later change gets its own entry.
- No names, private data or secrets.

### Current state

| Stage | Status |
|---|---|
| 1. Requirements and design | Done, revised after a consultation and two audits |
| 2. Pattern documents (Command, State, Observer) | Done |
| 3. Implementation plan: milestones, owners, CI | Done |
| 4. Code and tests (phases 1 to 15 of the plan) | Done, not reviewed by the team yet |
| 5. Runs with real models and demo tasks (phase 16) | Tests written, not run: needs a key |
| 6. Documents match the code (phase 17) | Done, not reviewed by the team yet |

**Next:** review by the team, first runs with a real model, the instructor's change request (phase 18), the defence (phase 19). Delivery: 2027-01-21.

### Steps

Steps 1 to 7 were written down on 2026-12-25 from the git history and working notes; from step 8 on, entries are made as the work happens.

**1. First documents (2026-11-26, `4a00c24`)**
- *Input:* course requirements.
- *Done:* first plan with a client/server split and seven roles.
- *Result:* judged too large for the project, replaced in step 2.

**2. Redesign (2026-11-26, `81211e3`)**
- *Input:* the team asked for a smaller concept.
- *Done:* one Python program with a plain-code orchestrator; new README, `design.md`, ADR-0001 to 0011, architecture and class diagrams, threat model. Old plans removed.
- *Result:* first complete document package; feedback on it is step 3.

**3. Consultation feedback (2026-12-02, `9e14585`)**
- *Input:* feedback: the planner was unclear, agents should not share one process, the framework should not be only for code.
- *Done:* one process per agent, general tasks, results passed between subtasks (ADR-0012), planner and `LLMPlannerStrategy` explained separately, run-flow diagram added.
- *Result:* all documents and diagrams updated.

**4. Agents in containers (2026-12-06, `1434611`, `a04f682`)**
- *Input:* agents must be able to run commands and tests.
- *Done:* first version: only named commands run in Docker. Then the task "add pagination to an endpoint" was walked through the design on paper.
- *Check:* the walkthrough and an audit showed that the first version was not enough.
- *Result:* reworked the same day: every agent runs in its own container and the core is the only way out (ADR-0001, ADR-0013). A defect in accepted work becomes a fix subtask (ADR-0012).

**5. Diagram clean-up (2026-12-06, `9deff04`, `f6de16c`)**
- *Input:* the drawing quality of the diagrams was audited.
- *Done:* fixed overlapping labels, clipped text, unlabelled arrows and missing legends; described live tests against real models.
- *Result:* all PNGs exported again.

**6. Logic audit (2026-12-09, `5628ac1`)**
- *Input:* the team asked for a check of the whole design logic.
- *Done:* separate reviews of run logic, security, scenarios and diagrams found about 60 points, which were fixed in groups.
- *Check:* a second round after the fixes found 15 more security points, also fixed.
- *Result:* explicit end and stop of a run, exactly one final subtask, limits per attempt and per run, scenarios 10 to 13.

**7. Two demo tasks on paper (2026-12-09, `f473eca`)**
- *Input:* one code task (pagination) and one non-code task (summary of two meetings).
- *Done:* both were walked through all 13 steps of the logical diagram.
- *Check:* 13 gaps found.
- *Result:* gaps closed, e.g. snapshot limits, retries after provider errors, contents of `report.json`.

**8. Review feedback on patterns (2026-12-25)**
- *Input:* the review asked for a description and justification of the patterns, a class diagram and a dynamic diagram for each, and the project's `CLAUDE.md`.
- *Done:* the team chose Command, State and Observer. Each got a document in `docs/patterns/` with roles, reasons, cost, a class diagram and a sequence diagram; README section 2.6 links them. This file was created; its process part was rewritten once after the team's correction.
- *Found on the way:* no document said what happens when an observer fails. The team accepted this rule: an error in the TUI is logged, an error in the transcript or budget observer stops the run. Claude added the details: the flag `critical`, the stop reason `observer_failed`, a fixed order of observers. Changed in ADR-0004, ADR-0006, `design.md`, the threat model and class diagram 2.1.
- *Check:* names and signatures taken from the existing class diagrams; all six diagrams exported and viewed. The first export had a lost line of text in the State diagram and bent lines; the second showed overlapping dashed lines in the Observer diagram. All fixed.
- *Result:* checked in step 9.

**9. Independent check of the pattern documents (2026-12-25)**
- *Input:* the team asked for a second check of the new diagrams.
- *Done:* two separate read-only reviews by AI agents: one of the drawing, one of the content against the design documents.
- *Check:* the drawing review found 4 defects, the content review 9 errors. The main ones: a run stopped by a failing observer could still end as `DONE` and be exported; the sequence for a dangerous command skipped `invoke()`; `RunCheck` was connected to the wrong receiver; refusals were not logged.
- *Decisions of the team:* an unhandled error in the orchestrator loop ends the run as `CANCELLED`; every state change now has an event; `BudgetGuard` listens to count review rounds and to pause the run timer; `undo()` is removed from `Command`, because nothing used it.
- *Second check:* the earlier points were closed, but the fixes brought up 6 more, e.g. a used-up budget would have counted as a failed observer, and it was unclear who calls `approve()` and `reject()` (now the `Mediator` everywhere). Fixed; these last fixes were checked only by Claude.
- *Result:* all points fixed in the pattern documents, ADR-0003 to 0005, `design.md`, the threat model and class diagrams 2.1, 2.3 and 2.4.

**10. Implementation plan (2026-12-25)**
- *Input:* the team asked for the plan; the delivery is on 2027-01-21, earlier than the 16 February noted before.
- *Done:* `docs/plan/implementation.md` with a calendar, 19 phases (files, steps, tests, checks), traceability and risks.
- *Decisions of the team:* the whole design is built; the code is written mainly by one member with Claude; a stored run can only be opened and checked, not continued; model prices are written in the role files; two commands, `run` and `build-image`; Template Method is the fourth pattern for the defence.
- *Check:* a script compared the plan with the design: all 60 named tests and all 13 scenarios have a phase, class names match the diagrams. Two errors found while reading it again were fixed (a module with the name of a folder; input models placed outside the container's code). No separate review of the plan.
- *Result:* accepted by the team. The decisions are not yet in the design documents; that is the first step of phase 1.

**11. Core, security services, workspace, commands, agents (phases 1 to 6, 2026-12-25)**
- *Input:* the team asked to build all phases one after another, without stopping for acceptance after each.
- *Done:* project skeleton and CI file, subtask states, blackboard, event bus, budget, capabilities, transcript, storage, snapshot and change sets, `CommandInvoker`, the HTTP adapter, protocol, channel, `AgentSupervisor`, the three agents, registry, `FakeProvider` and `FakeSandbox`.
- *Check:* unit, process and security tests offline, `ruff`, `mypy --strict`. The CI file has never run on GitHub, because nothing was pushed.
- *Result:* tests green.

**12. Planning, orchestrator, failures, amendments, security scenarios (phases 7, 8, 11 to 13, 2026-12-25)**
- *Done:* the plan rules, `LLMPlannerStrategy`, `ContextBuilder`, `Mediator`, `Orchestrator`, export with `report.json`, retry, escalation, human decisions, run stop, fix subtasks, `SecurityReviewerAgent`, loading of a stored run.
- *Found on the way:* containers could outlive a cancelled run; now the supervisor waits for their removal. A new event `RUN_STATUS` was needed, so that the transcript and the TUI see a change of the run status.
- *Check:* scenarios 1 to 7 and 9 to 13 run offline with scripted answers.
- *Result:* tests green.

**13. Terminal interface (phases 10 and 15, 2026-12-25)**
- *Done:* start form, board, dialogs for decisions and approvals, final report, a screen for old runs (`F2`), the commands `run` and `build-image`.
- *Found on the way:* a dialog could open again for a question that was already answered; fixed. The screen for old runs was missing at first and was added after a comparison with the plan.
- *Check:* automated tests with a simulated terminal. No person has used the interface yet.
- *Result:* tests green. No role may use the dangerous example command `deploy`, so the approval dialog is only reached in tests.

**14. Docker sandbox and network (phases 9 and 14, 2026-12-25)**
- *Done:* `DockerSandbox`, both images, the package proxy, one internal network per container, removal of leftovers of a crashed run.
- *Check:* the container tests ran on a computer that was busy with other work, so many of the first runs failed by timeout. Run one at a time, they showed two errors in the code: two removals of the same container at once, and a time limit that was reported as a Docker error when the container had just ended. Both are fixed. Three tests were wrong themselves and now check facts: a public `GPG_KEY` of the base image was taken for a secret, unused tunnel devices were taken for a network, and a limit of 2 s was shorter than the start of a container.
- *Result:* all 26 container tests passed, each after its last change, but not in one single run. Among them are two whole runs on Docker with scripted answers (scenario 2 and a code task).

**15. Documents and code compared (phase 17, 2026-12-25)**
- *Done:* `docs/patterns/TemplateMethod.md` with two diagrams; all five class diagrams, `design.md`, ADR-0003, 0004, 0007, 0010 and 0013, the threat model, the plan and the README changed where the code differs from the plan; installation and start described in the README.
- *Check:* a script compared the test names in the documents with the code. Two tests named in the threat model did not exist. Writing them showed that rule 4 was broken in three places: the errors of a refused plan, the names of flagged files and the scope patterns reached a prompt without `UntrustedContent`. Fixed, four tests added. `bandit` found two points (one fixed: the HTTP client had no time limit; one accepted: `/tmp` inside the container). `pip-audit` and `gitleaks` found nothing.
- *Result:* 448 offline tests green. Not checked: runs with a real model, the CI on GitHub, an independent review of the code.

**16. First CI run on GitHub (2026-12-25)**
- *Input:* the team allowed the commit and the push of steps 11 to 15 (`2922e51`).
- *Check:* the jobs `test`, `sast`, `deps`, `secrets` and `image` were green. In `sandbox` 24 of 26 tests passed, two failed with a refused connection to the package proxy.
- *Found:* an error in the code. The core did not wait until the proxy listened, so on a fast computer the first request of a container came too early. The slow local Docker had hidden it.
- *Done:* the core waits for the line `ready` of the proxy. Two offline tests added; the first version of one of them also passed on the old code, so it was corrected until it failed there.
- *Result:* 450 offline tests green, three proxy tests green on local Docker. The CI has not run with the fix yet.
