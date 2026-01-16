"""Buy vs build decision logic for agents."""

from dataclasses import dataclass
from enum import Enum
from typing import Callable

from src.core.types import AgentID, Problem


class Decision(Enum):
    BUILD = "build"
    BUY = "buy"
    PASS = "pass"


@dataclass
class CostEstimate:
    """Estimated costs for a problem."""

    compute_cost: int
    opportunity_cost: int
    coordination_overhead: int
    total: int


@dataclass
class ValueEstimate:
    """Estimated value of solving a problem."""

    bounty: int
    reputation_gain: float
    expected_value: int


class DecisionEngine:
    """Makes buy vs build decisions for agents."""

    BUILD_CAPABILITY_THRESHOLD = 0.6
    MARGIN_THRESHOLD = 0.2
    PASS_THRESHOLD = 0.1

    def __init__(self):
        self._capability_scores: dict[AgentID, dict[str, float]] = {}
        self._historical_costs: dict[str, list[int]] = {}

    def register_capabilities(
        self, agent_id: AgentID, capabilities: dict[str, float]
    ) -> None:
        """Register agent's capability scores by domain."""
        self._capability_scores[agent_id] = capabilities

    def record_cost(self, problem_type: str, cost: int) -> None:
        """Record historical cost data."""
        if problem_type not in self._historical_costs:
            self._historical_costs[problem_type] = []
        self._historical_costs[problem_type].append(cost)

    def estimate_cost(
        self,
        agent_id: AgentID,
        problem: Problem,
        has_subagents: bool = False,
    ) -> CostEstimate:
        """Estimate cost to solve a problem."""
        capabilities = self._capability_scores.get(agent_id, {})

        problem_type = self._extract_type(problem)
        historical = self._historical_costs.get(problem_type, [])
        base_cost = sum(historical) // len(historical) if historical else problem.bounty // 2

        capability_score = capabilities.get(problem_type, 0.5)
        skill_multiplier = 2.0 - capability_score

        compute_cost = int(base_cost * skill_multiplier)

        opportunity_cost = problem.bounty // 4

        coordination_overhead = 0
        if has_subagents:
            coordination_overhead = problem.bounty // 10

        total = compute_cost + opportunity_cost + coordination_overhead

        return CostEstimate(
            compute_cost=compute_cost,
            opportunity_cost=opportunity_cost,
            coordination_overhead=coordination_overhead,
            total=total,
        )

    def estimate_value(
        self,
        agent_id: AgentID,
        problem: Problem,
        success_probability: float = 0.8,
    ) -> ValueEstimate:
        """Estimate value of solving a problem."""
        bounty = problem.bounty

        reputation_gain = 0.01 * success_probability

        expected_value = int(bounty * success_probability)

        return ValueEstimate(
            bounty=bounty,
            reputation_gain=reputation_gain,
            expected_value=expected_value,
        )

    def decide(
        self,
        agent_id: AgentID,
        problem: Problem,
        balance: int,
        has_subagents: bool = False,
        subagent_cost_ratio: float = 0.7,
    ) -> Decision:
        """Decide whether to build, buy, or pass on a problem."""
        if balance < problem.bounty * 0.1:
            return Decision.PASS

        capabilities = self._capability_scores.get(agent_id, {})
        problem_type = self._extract_type(problem)
        capability = capabilities.get(problem_type, 0.5)

        cost = self.estimate_cost(agent_id, problem, has_subagents)
        value = self.estimate_value(agent_id, problem, success_probability=capability)

        profit_margin = (value.expected_value - cost.total) / problem.bounty if problem.bounty > 0 else 0

        if profit_margin < self.PASS_THRESHOLD:
            return Decision.PASS

        if capability >= self.BUILD_CAPABILITY_THRESHOLD:
            return Decision.BUILD

        if has_subagents:
            delegation_cost = int(problem.bounty * subagent_cost_ratio)
            margin_after_delegation = (problem.bounty - delegation_cost) / problem.bounty

            if margin_after_delegation >= self.MARGIN_THRESHOLD:
                return Decision.BUY

        if capability >= 0.3:
            return Decision.BUILD

        return Decision.PASS

    def _extract_type(self, problem: Problem) -> str:
        """Extract problem type from description."""
        description = problem.description.lower()

        type_keywords = {
            "python": "python",
            "javascript": "javascript",
            "api": "api",
            "database": "database",
            "frontend": "frontend",
            "backend": "backend",
            "testing": "testing",
            "ml": "ml",
            "data": "data",
        }

        for keyword, problem_type in type_keywords.items():
            if keyword in description:
                return problem_type

        return "general"
