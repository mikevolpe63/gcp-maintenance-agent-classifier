"""Strategic model routing for cost, latency, and reasoning quality.

Routes fast, structured tool orchestration and compaction tasks to Gemini Flash
while reserving Gemini Pro for multi-project blast-radius synthesis, pre-maintenance
planning, and executive advisory generation.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

from gcp_maintenance_agent.config.settings import AgentSettings, get_settings


class TaskComplexity(str, Enum):
    """Execution profile determining which Gemini model tier should serve a task."""

    FAST = "fast"
    REASONING = "reasoning"
    EVALUATION = "evaluation"
    COMPACTION = "compaction"


@dataclass(frozen=True)
class ModelRouteDecision:
    """Auditable record of a strategic model routing decision."""

    model_name: str
    complexity: TaskComplexity
    temperature: float
    rationale: str


_HIGH_COMPLEXITY_SIGNALS = (
    "blast radius",
    "cross-project",
    "multi-region",
    "failover",
    "migration plan",
    "remediation roadmap",
    "executive summary",
    "architecture",
    "trade-off",
    "dependency",
    "zero-downtime",
    "rollout strategy",
    "compare",
    "prioritize",
)


class ModelRouter:
    """Selects the optimal Gemini model tier by agent role or dynamic prompt complexity."""

    def __init__(self, settings: AgentSettings | None = None) -> None:
        self._settings = settings or get_settings()

    def route_for_role(self, complexity: TaskComplexity) -> ModelRouteDecision:
        """Return the statically routed model configuration for a specialist agent role."""
        if complexity == TaskComplexity.REASONING:
            return ModelRouteDecision(
                model_name=self._settings.reasoning_model_name,
                complexity=complexity,
                temperature=0.2,
                rationale=(
                    "High-complexity multi-project synthesis, dependency reasoning, and "
                    "pre-maintenance remediation planning routed to Gemini Pro."
                ),
            )
        if complexity == TaskComplexity.EVALUATION:
            return ModelRouteDecision(
                model_name=self._settings.eval_model_name,
                complexity=complexity,
                temperature=0.0,
                rationale=(
                    "Deterministic self-evaluation rubric check routed to low-latency "
                    "Gemini Flash with temperature=0.0."
                ),
            )
        if complexity == TaskComplexity.COMPACTION:
            return ModelRouteDecision(
                model_name=self._settings.fast_model_name,
                complexity=complexity,
                temperature=0.1,
                rationale=(
                    "Session history summarization routed to Gemini Flash to minimize "
                    "compaction latency and token cost."
                ),
            )
        return ModelRouteDecision(
            model_name=self._settings.fast_model_name,
            complexity=TaskComplexity.FAST,
            temperature=0.1,
            rationale=(
                "High-throughput discovery, tool fan-out, and structured extraction "
                "routed to Gemini Flash."
            ),
        )

    def route_for_prompt(
        self,
        prompt_text: str,
        *,
        project_count: int = 0,
        default_complexity: TaskComplexity = TaskComplexity.FAST,
    ) -> ModelRouteDecision:
        """Dynamically upgrade a request to Pro when prompt complexity warrants deeper reasoning."""
        normalized = prompt_text.lower()
        matched_signals = [sig for sig in _HIGH_COMPLEXITY_SIGNALS if sig in normalized]

        if len(matched_signals) >= 2 or project_count >= 25 or len(prompt_text) >= 1200:
            return ModelRouteDecision(
                model_name=self._settings.reasoning_model_name,
                complexity=TaskComplexity.REASONING,
                temperature=0.2,
                rationale=(
                    f"Dynamic escalation to Gemini Pro (signals={matched_signals[:4]}, "
                    f"project_count={project_count}, chars={len(prompt_text)})."
                ),
            )
        return self.route_for_role(default_complexity)
