"""The plan rules of docs/design.md. Plain code: a model never decides if a plan is valid."""

import re
from collections.abc import Callable, Collection, Iterable, Mapping
from dataclasses import dataclass

from pydantic import ValidationError

from agentforge.core.results import ArtifactKind
from agentforge.planning.plan import Plan, PlanDraft, SubtaskSpec
from agentforge.workspace.paths import Globs, WriteMax, is_clean, is_literal, literal_prefix

ID = re.compile(r"[a-z0-9_-]{1,32}")
PLAN_TOOLSETS = {"files", "shell", "artifacts"}


@dataclass(frozen=True)
class PlanError:
    rule: int
    message: str

    def __str__(self) -> str:
        return f"rule {self.rule}: {self.message}"


@dataclass(frozen=True)
class PlanRules:
    """What a plan is checked against."""

    max_subtasks: int
    worker_roles: Mapping[str, Collection[str]]
    files: Collection[str]
    is_denied: Callable[[str], bool]
    write_max: WriteMax


def read_draft(draft: PlanDraft) -> tuple[Plan | None, list[PlanError]]:
    """Rule 1, first half: the draft has the right fields."""
    specs: list[SubtaskSpec] = []
    errors: list[PlanError] = []

    for position, raw in enumerate(draft.subtasks, 1):
        try:
            specs.append(SubtaskSpec.model_validate(raw))
        except ValidationError as error:
            errors += [
                PlanError(1, f"subtask {position}, {'.'.join(map(str, e['loc']))}: {e['msg']}")
                for e in error.errors()
            ]

    return (None, errors) if errors else (Plan(goal=draft.goal, subtasks=specs), [])


def check_plan(plan: Plan, rules: PlanRules, fixes: int = 0) -> list[PlanError]:
    """Rules 1 to 6 and 8. `fixes` subtasks were added by amendments and are not counted."""
    if errors := _check_ids(plan) or _check_acyclic(plan):
        # The other rules need a correct graph.
        return errors

    return [
        *_check_roles(plan, rules),
        *_check_scopes(plan, rules),
        *_check_overlap(plan),
        *_check_count(plan, rules.max_subtasks + fixes),
        *_check_sink(plan),
    ]


def check_fix(
    plan: Plan,
    fix: SubtaskSpec,
    blocked: Iterable[str],
    blocked_by: str,
    rules: PlanRules,
    fixes: int,
) -> list[PlanError]:
    """Rule 7, and then all other rules for the plan with the fix in it."""
    target = next(s for s in plan.subtasks if s.id == blocked_by)
    waiting = set(blocked)
    errors = []

    if fix.role != "worker":
        errors.append(PlanError(7, "the fix must have the role worker"))

    if blocked_by not in fix.depends_on:
        errors.append(PlanError(7, f"the fix must depend on {blocked_by}"))

    if outside := [w for w in fix.scope.write if not _inside_any(w, target.scope.write)]:
        errors.append(PlanError(7, f"scope.write is wider than that of {blocked_by}: {outside}"))

    readable = (*target.scope.read, *target.scope.write)

    if outside := [r for r in fix.scope.read if not _inside_any(r, readable)]:
        errors.append(PlanError(7, f"scope.read is wider than that of {blocked_by}: {outside}"))

    amended = Plan(
        goal=plan.goal,
        subtasks=[
            s.model_copy(update={"depends_on": (*s.depends_on, fix.id)}) if s.id in waiting else s
            for s in plan.subtasks
        ]
        + [fix],
    )
    return errors + check_plan(amended, rules, fixes + 1)


def ancestors(plan: Plan) -> dict[str, set[str]]:
    """All direct and indirect dependencies of every subtask of an acyclic plan."""
    direct = {s.id: set(s.depends_on) for s in plan.subtasks}
    found: dict[str, set[str]] = {}

    def visit(id: str) -> set[str]:
        if id not in found:
            found[id] = direct[id].union(*(visit(d) for d in direct[id]))

        return found[id]

    for id in direct:
        visit(id)

    return found


def sinks(plan: Plan) -> list[str]:
    needed = {d for s in plan.subtasks for d in s.depends_on}
    return [s.id for s in plan.subtasks if s.id not in needed]


def _check_ids(plan: Plan) -> list[PlanError]:
    ids = [s.id for s in plan.subtasks]
    errors = [PlanError(1, f"bad id {i!r}") for i in ids if not ID.fullmatch(i)]
    errors += [PlanError(1, f"id {i!r} is used twice") for i in sorted({*ids}) if ids.count(i) > 1]
    errors += [
        PlanError(1, f"{s.id} depends on the unknown subtask {d!r}")
        for s in plan.subtasks
        for d in s.depends_on
        if d not in ids
    ]
    return errors


def _check_acyclic(plan: Plan) -> list[PlanError]:
    open_ = {s.id: set(s.depends_on) for s in plan.subtasks}

    while free := [i for i, deps in open_.items() if not deps & open_.keys()]:
        for i in free:
            del open_[i]

    return [PlanError(2, f"dependency cycle: {', '.join(sorted(open_))}")] if open_ else []


def _check_roles(plan: Plan, rules: PlanRules) -> list[PlanError]:
    errors = []

    for s in plan.subtasks:
        if s.role not in rules.worker_roles:
            errors.append(PlanError(3, f"{s.id}: {s.role!r} is not a worker role"))
            continue

        allowed = PLAN_TOOLSETS & {*rules.worker_roles[s.role]}

        if bad := sorted({*s.toolsets} - allowed):
            errors.append(PlanError(3, f"{s.id}: toolsets not allowed for {s.role}: {bad}"))

        if s.expected_output.kind is ArtifactKind.CHANGESET:
            if not s.scope.write or not {"files", "shell"} & {*s.toolsets}:
                errors.append(PlanError(3, f"{s.id}: a changeset needs scope.write and files"))
        elif "artifacts" not in s.toolsets:
            kind = s.expected_output.kind
            errors.append(PlanError(3, f"{s.id}: a {kind} needs the toolset artifacts"))

    return errors


def _check_scopes(plan: Plan, rules: PlanRules) -> list[PlanError]:
    errors = []

    for s in plan.subtasks:
        for pattern in (*s.scope.read, *s.scope.write):
            if not is_clean(pattern.rstrip("/")) or pattern.startswith("!"):
                errors.append(PlanError(4, f"{s.id}: {pattern!r} is not a path in the folder"))
            elif rules.is_denied(literal_prefix(pattern) or "x"):
                errors.append(PlanError(4, f"{s.id}: {pattern!r} is on the deny-list"))

        for pattern in s.scope.write:
            probe = pattern if is_literal(pattern) else literal_prefix(pattern) + "x"

            if not rules.write_max.allows(probe):
                errors.append(PlanError(4, f"{s.id}: {pattern!r} is outside [scope] write_max"))

            if not _inside_any(pattern, s.scope.read) and not _is_new_file(pattern, s, plan, rules):
                errors.append(PlanError(4, f"{s.id}: {pattern!r} is not covered by scope.read"))

    return errors


def _check_overlap(plan: Plan) -> list[PlanError]:
    before = ancestors(plan)
    errors = []

    for i, a in enumerate(plan.subtasks):
        for b in plan.subtasks[i + 1 :]:
            if a.id in before[b.id] or b.id in before[a.id]:
                continue

            errors += [
                PlanError(5, f"{a.id} and {b.id} run in parallel and both may write {x!r} / {y!r}")
                for x in a.scope.write
                for y in b.scope.write
                if _overlap(x, y)
            ]

    return errors


def _check_count(plan: Plan, limit: int) -> list[PlanError]:
    count = len(plan.subtasks)

    if 1 <= count <= limit:
        return []

    return [PlanError(6, f"{count} subtasks, allowed are 1 to {limit}")]


def _check_sink(plan: Plan) -> list[PlanError]:
    last = sinks(plan)

    if len(last) == 1:
        return []

    return [PlanError(8, f"exactly one subtask must be the last one, found: {', '.join(last)}")]


def _is_new_file(pattern: str, s: SubtaskSpec, plan: Plan, rules: PlanRules) -> bool:
    return (
        is_literal(pattern)
        and pattern not in rules.files
        and not any(
            Globs(other.scope.write).match(pattern) for other in plan.subtasks if other is not s
        )
    )


def _inside_any(pattern: str, outer: Iterable[str]) -> bool:
    return any(_inside(pattern, o) for o in outer)


def _inside(pattern: str, outer: str) -> bool:
    if is_literal(outer):
        return pattern == outer or pattern.startswith(outer.rstrip("/") + "/")

    return literal_prefix(pattern).startswith(literal_prefix(outer))


def _overlap(x: str, y: str) -> bool:
    if is_literal(x) and is_literal(y):
        return _inside(x, y) or _inside(y, x)

    a, b = literal_prefix(x), literal_prefix(y)
    return a.startswith(b) or b.startswith(a)
