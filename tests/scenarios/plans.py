from agentforge.core.results import ArtifactKind, Scope
from agentforge.planning.plan import OutputSpec, SubtaskSpec
from tests.builders import plan, spec


def code(id: str, write: str, *deps: str) -> SubtaskSpec:
    return spec(
        id,
        *deps,
        toolsets=("files", "shell"),
        scope=Scope(read=("**",), write=(write,)),
        expected_output=OutputSpec(kind=ArtifactKind.CHANGESET, description="code"),
    )


PAGINATION = plan(
    code("s1", "src/service.py"),
    code("s2", "src/route.py"),
    code("s3", "tests/test_items.py", "s1", "s2"),
)
PAGINATION_FILES = {
    "src/service.py": "def items(): return list(range(100))\n",
    "src/route.py": "from service import items\n",
    "tests/test_items.py": "",
}
MEETINGS = plan(
    spec("s1", scope=Scope(read=("notes/1.md",))),
    spec("s2", scope=Scope(read=("notes/2.md",))),
    spec("s3", "s1", "s2"),
)
MEETING_FILES = {"notes/1.md": "we use sqlite\n", "notes/2.md": "who writes the docs?\n"}
ONE = plan(spec("s1"))
