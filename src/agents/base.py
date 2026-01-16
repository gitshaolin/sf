"""Base agent implementation."""

import time
from abc import ABC, abstractmethod
from typing import Any, Callable
from uuid import UUID

from src.core.types import Agent, AgentID, Problem, ProblemID, Solution
from src.market.controller import MarketController

from .decision import Decision, DecisionEngine


class BaseAgent(ABC):
    """Base class for autonomous agents."""

    def __init__(
        self,
        agent: Agent,
        market: MarketController,
        decision_engine: DecisionEngine | None = None,
    ):
        self.agent = agent
        self.market = market
        self.decision_engine = decision_engine or DecisionEngine()
        self._active = True
        self._subagents: list["BaseAgent"] = []
        self._pending_work: dict[ProblemID, Any] = {}

    @property
    def id(self) -> AgentID:
        return self.agent.id

    @property
    def balance(self) -> int:
        return self.market.get_agent_balance(self.id)

    @property
    def tier(self) -> int:
        return self.agent.tier

    @property
    def active(self) -> bool:
        return self._active

    def stop(self) -> None:
        """Stop the agent."""
        self._active = False
        for subagent in self._subagents:
            subagent.stop()

    @abstractmethod
    def solve(self, problem: Problem) -> Any:
        """Solve a problem and return the artifact."""
        pass

    @abstractmethod
    def evaluate_problem(self, problem: Problem) -> float:
        """Evaluate a problem's attractiveness (0-1)."""
        pass

    def run_once(self) -> None:
        """Run one iteration of the agent loop."""
        problems = self.market.get_open_problems(tier=self.tier)

        for problem in problems:
            if problem.creator == self.id:
                continue

            attractiveness = self.evaluate_problem(problem)
            if attractiveness < 0.3:
                continue

            decision = self.decision_engine.decide(
                self.id,
                problem,
                self.balance,
                has_subagents=len(self._subagents) > 0,
            )

            if decision == Decision.BUILD:
                self._claim_and_solve(problem)
            elif decision == Decision.BUY:
                self._delegate_to_subagent(problem)

        self._collect_completed_subwork()
        self._check_own_problems()

    def run(self, max_iterations: int | None = None, sleep_seconds: float = 0.1) -> None:
        """Run the agent loop."""
        iterations = 0

        while self._active:
            self.run_once()

            iterations += 1
            if max_iterations and iterations >= max_iterations:
                break

            time.sleep(sleep_seconds)

    def _claim_and_solve(self, problem: Problem) -> bool:
        """Claim a problem and solve it."""
        if not self.market.claim_problem(problem.id, self.id):
            return False

        try:
            artifact = self.solve(problem)
            solution = self.market.submit_solution(problem.id, self.id, artifact)
            return solution is not None
        except Exception:
            return False

    def _delegate_to_subagent(self, problem: Problem) -> bool:
        """Delegate a problem to a subagent."""
        if not self._subagents:
            return False

        best_subagent = None
        best_score = 0.0

        for subagent in self._subagents:
            if not subagent.active:
                continue
            score = subagent.evaluate_problem(problem)
            if score > best_score:
                best_score = score
                best_subagent = subagent

        if best_subagent is None:
            return False

        sub_bounty = int(problem.bounty * 0.7)

        sub_problem = self.market.post_problem(
            creator_id=self.id,
            description=problem.description,
            bounty=sub_bounty,
            deadline=problem.deadline,
            acceptance_criteria=problem.acceptance_criteria,
        )

        if sub_problem is None:
            return False

        self._pending_work[sub_problem.id] = problem.id

        return True

    def _collect_completed_subwork(self) -> None:
        """Collect completed work from subagents."""
        for sub_problem_id, parent_problem_id in list(self._pending_work.items()):
            sub_problem = self.market.get_problem(sub_problem_id)

            if sub_problem is None:
                del self._pending_work[sub_problem_id]
                continue

            if sub_problem.status.value == "accepted":
                parent_problem = self.market.get_problem(parent_problem_id)
                if parent_problem and parent_problem.claimant == self.id:
                    pass
                del self._pending_work[sub_problem_id]

    def _check_own_problems(self) -> None:
        """Check on problems we've posted."""
        pass

    def add_subagent(self, subagent: "BaseAgent") -> None:
        """Add a subagent."""
        self._subagents.append(subagent)

    def remove_subagent(self, subagent: "BaseAgent") -> None:
        """Remove a subagent."""
        if subagent in self._subagents:
            self._subagents.remove(subagent)


class SimpleAgent(BaseAgent):
    """A simple agent implementation for testing."""

    def __init__(
        self,
        agent: Agent,
        market: MarketController,
        solver: Callable[[Problem], Any] | None = None,
        evaluator: Callable[[Problem], float] | None = None,
        decision_engine: DecisionEngine | None = None,
    ):
        super().__init__(agent, market, decision_engine)
        self._solver = solver or (lambda p: f"Solution to: {p.description}")
        self._evaluator = evaluator or (lambda p: 0.5)

    def solve(self, problem: Problem) -> Any:
        return self._solver(problem)

    def evaluate_problem(self, problem: Problem) -> float:
        return self._evaluator(problem)
