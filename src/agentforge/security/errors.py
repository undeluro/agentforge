class AgentForgeError(Exception):
    """Base of every error the core raises on purpose."""


class CapabilityDenied(AgentForgeError):
    pass


class BudgetExceeded(AgentForgeError):
    def __init__(self, reason: str, *, run_level: bool) -> None:
        super().__init__(reason)
        self.run_level = run_level


class IllegalTransition(AgentForgeError):
    pass


class ProtocolViolation(AgentForgeError):
    pass


class ScopeViolation(AgentForgeError):
    pass


class RunStopped(AgentForgeError):
    """The run is being stopped, so the current command is not carried out."""
