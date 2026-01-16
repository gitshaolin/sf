"""Credit scoring for loan decisions."""

from dataclasses import dataclass, field

from src.core.types import AgentID, LoanStatus


@dataclass
class CreditHistory:
    """Track an agent's credit history."""

    loans_taken: int = 0
    loans_repaid: int = 0
    loans_defaulted: int = 0
    total_borrowed: int = 0
    total_repaid: int = 0
    problems_completed: int = 0
    problems_failed: int = 0


class CreditScorer:
    """Assesses agent creditworthiness."""

    MINIMUM_SCORE = 0.3
    BASE_SCORE = 0.5

    def __init__(self):
        self._histories: dict[AgentID, CreditHistory] = {}

    def get_history(self, agent_id: AgentID) -> CreditHistory:
        """Get or create credit history for an agent."""
        if agent_id not in self._histories:
            self._histories[agent_id] = CreditHistory()
        return self._histories[agent_id]

    def record_loan_taken(self, agent_id: AgentID, amount: int) -> None:
        """Record that an agent took a loan."""
        history = self.get_history(agent_id)
        history.loans_taken += 1
        history.total_borrowed += amount

    def record_loan_repaid(self, agent_id: AgentID, amount: int) -> None:
        """Record that an agent repaid a loan."""
        history = self.get_history(agent_id)
        history.loans_repaid += 1
        history.total_repaid += amount

    def record_loan_defaulted(self, agent_id: AgentID) -> None:
        """Record that an agent defaulted on a loan."""
        history = self.get_history(agent_id)
        history.loans_defaulted += 1

    def record_problem_completed(self, agent_id: AgentID) -> None:
        """Record that an agent completed a problem."""
        history = self.get_history(agent_id)
        history.problems_completed += 1

    def record_problem_failed(self, agent_id: AgentID) -> None:
        """Record that an agent failed a problem."""
        history = self.get_history(agent_id)
        history.problems_failed += 1

    def calculate_score(self, agent_id: AgentID, reputation: float) -> float:
        """Calculate credit score for an agent.

        Score is between 0 and 1, higher is better.
        """
        history = self.get_history(agent_id)

        if history.loans_taken == 0:
            return self.BASE_SCORE * reputation

        repayment_ratio = (
            history.loans_repaid / history.loans_taken
            if history.loans_taken > 0
            else 0.5
        )

        default_penalty = history.loans_defaulted * 0.15

        problem_bonus = 0.0
        total_problems = history.problems_completed + history.problems_failed
        if total_problems > 0:
            success_rate = history.problems_completed / total_problems
            problem_bonus = success_rate * 0.2

        score = (
            self.BASE_SCORE * reputation
            + repayment_ratio * 0.3
            + problem_bonus
            - default_penalty
        )

        return max(0.0, min(1.0, score))

    def is_creditworthy(self, agent_id: AgentID, reputation: float) -> bool:
        """Check if an agent meets minimum creditworthiness."""
        return self.calculate_score(agent_id, reputation) >= self.MINIMUM_SCORE
