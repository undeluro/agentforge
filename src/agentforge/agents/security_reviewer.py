from typing import ClassVar

from agentforge.agents.reviewer import ReviewerAgent


class SecurityReviewerAgent(ReviewerAgent):
    """The extension example: a new role is a subclass, a role file and one register() call."""

    role: ClassVar[str] = "security_reviewer"
    question = (
        "Is the candidate safe? Look for secrets, unsafe calls, wider permissions and code that "
        "runs on install or import. Reject only for a security problem, not for style."
    )
