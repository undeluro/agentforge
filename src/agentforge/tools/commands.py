import asyncio
from typing import ClassVar, Literal

from pydantic import Field

from agentforge.core.results import ArtifactKind, ToolResult, UntrustedContent
from agentforge.providers.base import ChatMessage, ChatRequest, ChatResponse, ProviderError
from agentforge.security.capabilities import Action
from agentforge.tools.command import Command, CommandContext

BACKOFF = (1.0, 4.0)
CHARS_PER_TOKEN = 3


class CallModel(Command[ChatResponse]):
    name = "call_model"
    description = "One turn of the role's model."

    model: str
    request: ChatRequest

    @classmethod
    def for_role(
        cls, model: str, system_prompt: str, req: ChatRequest, max_tokens: int
    ) -> "CallModel":
        """Model, system prompt and reply limit are set here, whatever the container sent."""
        messages = [ChatMessage(role="system", content=system_prompt)]
        messages += [m for m in req.messages if m.role != "system"]
        request = ChatRequest(
            model=model,
            messages=messages,
            tools=req.tools,
            max_tokens=max(1, min(req.max_tokens, max_tokens)),
        )
        return cls(model=model, request=request)

    def required_action(self) -> Action:
        return Action.CALL_MODEL

    def target(self) -> str:
        return self.model

    def estimated_input(self) -> int:
        return len(self.request.model_dump_json()) // CHARS_PER_TOKEN

    async def execute(self, ctx: CommandContext) -> ChatResponse:
        role = ctx.session.role
        provider = ctx.providers.get(role.provider)

        if provider is None:
            raise ProviderError(f"provider {role.provider!r} is not configured", retryable=False)

        key = ctx.keys.for_role(role.name)

        for pause in (*BACKOFF, None):
            try:
                async with asyncio.timeout(ctx.limits.model_timeout):
                    return await provider.chat(self.request, key)
            except (ProviderError, TimeoutError) as error:
                failure = (
                    error
                    if isinstance(error, ProviderError)
                    else ProviderError("the model did not answer in time", retryable=True)
                )

                if pause is None or not failure.retryable:
                    raise failure from None

                await asyncio.sleep(pause)

        raise AssertionError("unreachable")


class ReadArtifact(Command[ToolResult]):
    name = "read_artifact"
    description = "Read the full text of an artifact named in your input."

    id: str

    def required_action(self) -> Action:
        return Action.READ_ARTIFACT

    def target(self) -> str:
        return self.id

    async def execute(self, ctx: CommandContext) -> ToolResult:
        artifact = ctx.workspace.get_artifact(self.id)
        content = UntrustedContent.wrap(artifact.content, "artifact", artifact.subtask_id)
        return ToolResult(ok=True, content=content)


class WriteArtifact(Command[ToolResult]):
    name = "write_artifact"
    description = (
        "Store a document or data as a result of your subtask. "
        "Writing the same title again replaces it. At most 512 KiB."
    )

    kind: Literal["document", "data"]
    title: str = Field(min_length=1, max_length=200)
    content: str

    def required_action(self) -> Action:
        return Action.WRITE_ARTIFACT

    def target(self) -> str:
        return self.title

    async def execute(self, ctx: CommandContext) -> ToolResult:
        assert ctx.session.subtask_id is not None  # only workers may write artifacts
        ref = ctx.workspace.put_artifact(
            ctx.session.subtask_id, ArtifactKind(self.kind), self.title, self.content
        )
        return ToolResult(ok=True, content=UntrustedContent.wrap(ref.model_dump_json(), "core"))


class RunCheck(Command[ToolResult]):
    name = "run_check"
    description = (
        "Run a shell command, e.g. the tests, on the candidate in a separate container. "
        "Returns the exit code and the output."
    )

    command: str = Field(min_length=1, max_length=4000)

    def required_action(self) -> Action:
        return Action.RUN_CHECK

    def target(self) -> str:
        return self.command

    async def execute(self, ctx: CommandContext) -> ToolResult:
        view = ctx.workspace.full_view(ctx.session.subtask_id)
        return await ctx.containers.run_check(view, self.command)


class Deploy(Command[ToolResult]):
    """The dangerous example: it needs an approval and has no real effect."""

    name = "deploy"
    description = "Deploy the result to an environment."
    dangerous: ClassVar[bool] = True

    environment: str

    def required_action(self) -> Action:
        return Action.DEPLOY

    def target(self) -> str:
        return self.environment

    async def execute(self, ctx: CommandContext) -> ToolResult:
        text = f"deployed to {self.environment} (example)"
        return ToolResult(ok=True, content=UntrustedContent.wrap(text, "core"))
