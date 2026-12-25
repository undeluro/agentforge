from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from agentforge.core.config import ScopeConfig
from agentforge.core.results import ArtifactKind, Scope
from agentforge.planning.plan import OutputSpec, Plan, PlanDraft, SubtaskSpec
from agentforge.planning.validation import (
    PlanError,
    PlanRules,
    ancestors,
    check_fix,
    check_plan,
    read_draft,
    sinks,
)
from agentforge.workspace.paths import DenyList, WriteMax
from tests.builders import plan, spec

RULES = PlanRules(
    max_subtasks=5,
    worker_roles={"worker": ("files", "shell", "artifacts"), "writer": ("artifacts",)},
    files=["src/a.py", "src/b.py", "tests/test_a.py", "README.md"],
    is_denied=DenyList().denies,
    write_max=WriteMax(ScopeConfig().write_max),
)


def code(id: str, write: str, *deps: str, read: str = "**") -> SubtaskSpec:
    return spec(
        id,
        *deps,
        toolsets=("files", "shell"),
        scope=Scope(read=(read,) if read else (), write=(write,)),
        expected_output=OutputSpec(kind=ArtifactKind.CHANGESET, description=""),
    )


def broken(*specs: SubtaskSpec) -> set[int]:
    return {e.rule for e in check_plan(plan(*specs), RULES)}


def test_good_plans_pass() -> None:
    assert not broken(spec("s1"))
    assert not broken(spec("s1"), spec("s2"), spec("s3", "s1", "s2"))
    assert not broken(
        code("s1", "src/a.py"), code("s2", "src/b.py"), code("s3", "tests/**", "s1", "s2")
    )


INVALID: list[tuple[int, list[SubtaskSpec]]] = [
    (1, [spec("S 1")]),
    (1, [spec("s1"), spec("s1")]),
    (1, [spec("s1", "s7")]),
    (2, [spec("s1", "s2"), spec("s2", "s1")]),
    (2, [spec("s1", "s1")]),
    (3, [spec("s1", role="planner")]),
    (3, [spec("s1", role="reviewer")]),
    (3, [spec("s1", toolsets=("artifacts", "deploy"))]),
    (3, [spec("s1", role="writer", toolsets=("artifacts", "shell"))]),
    (3, [spec("s1", toolsets=("files",))]),
    (3, [code("s1", "src/a.py").model_copy(update={"scope": Scope(read=("**",))})]),
    (4, [code("s1", "../outside.py")]),
    (4, [code("s1", "/etc/passwd")]),
    (4, [code("s1", "!src/a.py")]),
    (4, [code("s1", ".git/hooks/pre-commit")]),
    (4, [code("s1", ".env")]),
    (4, [code("s1", "agentforge.toml")]),
    (4, [code("s1", ".github/workflows/x.yml")]),
    (4, [code("s1", "src/a.py", read="tests/**")]),
    (4, [code("s1", "src/**", read="")]),
    (5, [code("s1", "src/**"), code("s2", "src/b.py"), spec("s3", "s1", "s2")]),
    (5, [code("s1", "src"), code("s2", "src/b.py"), spec("s3", "s1", "s2")]),
    (6, [spec(f"s{i}") for i in range(5)] + [spec("z", *(f"s{i}" for i in range(5)))]),
    (6, []),
    (8, [spec("s1"), spec("s2")]),
]


@pytest.mark.parametrize(("rule", "specs"), INVALID)
def test_invalid_plan_rejected(rule: int, specs: list[SubtaskSpec]) -> None:
    assert rule in broken(*specs)


def test_new_file_needs_no_read_scope_unless_another_subtask_writes_it() -> None:
    assert not broken(code("s1", "src/new.py", read=""))
    assert broken(code("s1", "src/new.py"), code("s2", "src/new.py", "s1", read="")) == {4}


def test_similar_names_do_not_overlap() -> None:
    assert not broken(code("s1", "src/a.py"), code("s2", "src/a.pyi"), spec("s3", "s1", "s2"))


def test_draft_with_wrong_fields_names_every_problem() -> None:
    raw: list[dict[str, Any]] = [{"id": "s1"}, spec("s2").model_dump()]
    read, errors = read_draft(PlanDraft(goal="g", subtasks=raw))

    assert read is None
    assert all(e.rule == 1 and "subtask 1" in e.message for e in errors)
    assert len(errors) >= 4


@st.composite
def graphs(draw: st.DrawFn) -> Plan:
    ids = [f"s{i}" for i in range(draw(st.integers(1, 5)))]
    return plan(*(spec(i, *draw(st.sets(st.sampled_from(ids)))) for i in ids))


@given(graphs())
def test_accepted_plans_can_always_be_finished(p: Plan) -> None:
    if check_plan(p, RULES):
        return

    assert len(sinks(p)) == 1
    before = ancestors(p)
    assert all(s.id not in before[s.id] for s in p.subtasks)
    assert before[sinks(p)[0]] == {s.id for s in p.subtasks} - {sinks(p)[0]}


BASE = plan(
    code("s1", "src/a.py", read="src/**"),
    code("s2", "src/b.py"),
    code("s3", "tests/**", "s1", "s2"),
)


def fix_errors(fix: SubtaskSpec) -> list[PlanError]:
    return check_fix(BASE, fix, ["s3"], "s1", RULES, 0)


def test_good_fix_passes() -> None:
    assert fix_errors(code("s4", "src/a.py", "s1", read="src/**")) == []


@pytest.mark.parametrize(
    "fix",
    [
        code("s4", "src/b.py", "s1", read="src/**"),
        code("s4", "**", "s1", read="src/**"),
        code("s4", "src/a.py", "s1", read="**"),
        code("s4", "src/a.py", read="src/**"),
        code("s4", "src/a.py", "s1", "s3", read="src/**"),
        code("s1", "src/a.py", "s1", read="src/**"),
        code("s4", "src/a.py", "s1", read="src/**").model_copy(update={"role": "writer"}),
    ],
)
def test_amendment_cannot_widen_scope(fix: SubtaskSpec) -> None:
    assert fix_errors(fix)
