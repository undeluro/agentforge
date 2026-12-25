"""Puts the parts of one run together. The only place that knows every concrete class."""

from dataclasses import dataclass
from pathlib import Path

from agentforge.agents.registry import AgentRegistry, default_registry
from agentforge.core.blackboard import Blackboard
from agentforge.core.context import ContextBuilder
from agentforge.core.events import EventBus, Observer
from agentforge.core.launcher import AgentLauncher
from agentforge.core.mediator import Mediator
from agentforge.core.orchestrator import Orchestrator, RunRequest
from agentforge.core.run import Run
from agentforge.planning.llm import LLMPlannerStrategy
from agentforge.planning.plan import Plan
from agentforge.planning.strategy import DecompositionStrategy
from agentforge.planning.template import FixedTemplateStrategy
from agentforge.planning.validation import PlanRules
from agentforge.process.supervisor import AgentSupervisor
from agentforge.providers.base import LLMProvider
from agentforge.sandbox.base import Sandbox
from agentforge.security.budget import BudgetGuard, Metric
from agentforge.security.capabilities import CapabilityManager
from agentforge.security.keys import RoleKeys
from agentforge.security.scanner import InjectionScanner
from agentforge.security.transcript import TranscriptRecorder, TranscriptStore
from agentforge.storage.base import RunStorage
from agentforge.tools.approvals import ApprovalQueue
from agentforge.tools.invoker import CommandInvoker
from agentforge.workspace.paths import WriteMax
from agentforge.workspace.workspace import Workspace


@dataclass(frozen=True)
class RunParts:
    orchestrator: Orchestrator
    approvals: ApprovalQueue
    budget: BudgetGuard
    workspace: Workspace
    transcript: TranscriptStore
    bus: EventBus


def build_run(
    request: RunRequest,
    *,
    run: Run,
    sandbox: Sandbox,
    providers: dict[str, LLMProvider],
    keys: RoleKeys,
    storage: RunStorage,
    hmac_key: bytes,
    data_dir: Path,
    view: Observer | None = None,
    registry: AgentRegistry | None = None,
    template: Plan | None = None,
    scanner: InjectionScanner | None = None,
) -> RunParts:
    """Reads the folder and connects everything. The run itself starts with start_run()."""
    limits, registry = request.limits, registry or default_registry()
    unknown = {*request.config.review.roles} - {*registry.reviewer_roles()}

    if unknown:
        raise ValueError(f"[review] roles: not a reviewer role: {', '.join(sorted(unknown))}")

    workspace = Workspace(request.config)
    workspace.snapshot(request.folder, data_dir)

    bus = EventBus()
    board = Blackboard(
        bus, run.id, max_review_rounds=limits.max_review_rounds, max_retries=limits.max_retries
    )
    budget = BudgetGuard(
        {
            Metric.MODEL_CALLS: limits.run_model_calls,
            Metric.TOKENS: limits.run_tokens,
            Metric.COST_USD: limits.run_usd,
            Metric.WALL_TIME: limits.run_seconds,
        },
        {
            Metric.MODEL_CALLS: limits.attempt_model_calls,
            Metric.TOKENS: limits.attempt_tokens,
        },
    )
    transcript = TranscriptStore(storage, run.id, hmac_key)
    approvals = ApprovalQueue()
    caps = CapabilityManager(run.id)
    supervisor = AgentSupervisor(sandbox, limits, run.id)
    context = ContextBuilder(request.task, board, workspace, registry)
    invoker = CommandInvoker(
        run_id=run.id,
        bus=bus,
        caps=caps,
        budget=budget,
        transcript=transcript,
        approvals=approvals,
        workspace=workspace,
        containers=supervisor,
        providers=providers,
        keys=keys,
        limits=limits,
    )
    mediator = Mediator(
        run_id=run.id,
        bus=bus,
        board=board,
        workspace=workspace,
        work=supervisor,
        scanner=scanner or InjectionScanner(),
        transcript=transcript,
    )
    launcher = AgentLauncher(
        registry=registry,
        board=board,
        workspace=workspace,
        context=context,
        caps=caps,
        invoker=invoker,
        mediator=mediator,
        supervisor=supervisor,
    )
    write_max = WriteMax(request.config.scope.write_max)
    worker_roles = {r.name: r.toolsets for r in registry.worker_roles()}

    def rules() -> PlanRules:
        return PlanRules(
            limits.max_subtasks, worker_roles, workspace.paths(), workspace.is_denied, write_max
        )

    strategy: DecompositionStrategy = (
        FixedTemplateStrategy(template, rules)
        if template
        else LLMPlannerStrategy(launcher, context, rules, limits.max_replans)
    )
    orchestrator = Orchestrator(
        run=run,
        request=request,
        bus=bus,
        board=board,
        strategy=strategy,
        rules=rules,
        launcher=launcher,
        supervisor=supervisor,
        mediator=mediator,
        workspace=workspace,
        budget=budget,
        transcript=transcript,
        storage=storage,
        out=data_dir / "runs" / run.id / "out",
    )

    for observer in (TranscriptRecorder(transcript), budget, orchestrator, view):
        if observer is not None:
            bus.subscribe(observer)

    return RunParts(orchestrator, approvals, budget, workspace, transcript, bus)
