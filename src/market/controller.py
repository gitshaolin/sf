"""Market controller for problem lifecycle management."""

from datetime import datetime
from threading import Lock
from uuid import uuid4

from src.core.types import (
    Agent,
    AgentID,
    CreditTransfer,
    Problem,
    ProblemClaimed,
    ProblemCreated,
    ProblemID,
    ProblemStatus,
    Solution,
    SolutionAccepted,
    SolutionID,
    SolutionRejected,
    SolutionStatus,
    SolutionSubmitted,
)
from src.core.ledger import Ledger
from src.core.escrow import EscrowManager
from src.bank.bank import Bank

from .matching import ProblemMatcher
from .pricing import PricingEngine


class MarketController:
    """Orchestrates the problem marketplace."""

    def __init__(
        self,
        ledger: Ledger,
        bank: Bank,
        escrow: EscrowManager | None = None,
        matcher: ProblemMatcher | None = None,
        pricing: PricingEngine | None = None,
    ):
        self._ledger = ledger
        self._bank = bank
        self._escrow = escrow or EscrowManager()
        self._matcher = matcher or ProblemMatcher()
        self._pricing = pricing or PricingEngine()

        self._problems: dict[ProblemID, Problem] = {}
        self._solutions: dict[SolutionID, Solution] = {}
        self._agents: dict[AgentID, Agent] = {}
        self._lock = Lock()

    def register_agent(self, agent: Agent, initial_balance: int = 0) -> None:
        """Register an agent with the market."""
        with self._lock:
            self._agents[agent.id] = agent

        self._bank.register_agent(agent.id, initial_balance, agent.reputation)
        self._ledger.register_agent(agent.id, agent.tier, agent.parent)

    def get_agent(self, agent_id: AgentID) -> Agent | None:
        """Get an agent by ID."""
        with self._lock:
            return self._agents.get(agent_id)

    def post_problem(
        self,
        creator_id: AgentID,
        description: str,
        bounty: int,
        deadline: datetime | None = None,
        acceptance_criteria: str = "",
    ) -> Problem | None:
        """Post a new problem to the market."""
        with self._lock:
            creator = self._agents.get(creator_id)
            if creator is None:
                return None

            problem = Problem(
                id=uuid4(),
                creator=creator_id,
                description=description,
                bounty=bounty,
                escrow=bounty,
                status=ProblemStatus.OPEN,
                deadline=deadline,
                tier=creator.tier,
                acceptance_criteria=acceptance_criteria,
            )

            locked = self._escrow.lock_escrow(
                problem.id,
                creator_id,
                bounty,
                self._bank.get_balance,
                self._bank.set_balance,
            )

            if not locked:
                return None

            self._problems[problem.id] = problem

        self._ledger.append(
            ProblemCreated(
                problem=problem.id,
                creator=creator_id,
                bounty=bounty,
                description=description,
            ),
            tier=problem.tier,
        )

        return problem

    def get_problem(self, problem_id: ProblemID) -> Problem | None:
        """Get a problem by ID."""
        with self._lock:
            return self._problems.get(problem_id)

    def get_open_problems(self, tier: int | None = None) -> list[Problem]:
        """Get all open problems, optionally filtered by tier."""
        with self._lock:
            problems = [
                p
                for p in self._problems.values()
                if p.status == ProblemStatus.OPEN
            ]
            if tier is not None:
                problems = [p for p in problems if p.tier == tier]
            return problems

    def claim_problem(
        self, problem_id: ProblemID, claimant_id: AgentID
    ) -> bool:
        """Claim a problem for solving."""
        with self._lock:
            problem = self._problems.get(problem_id)
            claimant = self._agents.get(claimant_id)

            if problem is None or claimant is None:
                return False

            if problem.status != ProblemStatus.OPEN:
                return False

            if problem.tier != claimant.tier:
                return False

            if problem.creator == claimant_id:
                return False

            problem.status = ProblemStatus.CLAIMED
            problem.claimant = claimant_id

        self._ledger.append(
            ProblemClaimed(problem=problem_id, claimant=claimant_id),
            tier=problem.tier,
        )

        return True

    def submit_solution(
        self, problem_id: ProblemID, submitter_id: AgentID, artifact: any
    ) -> Solution | None:
        """Submit a solution to a claimed problem."""
        with self._lock:
            problem = self._problems.get(problem_id)

            if problem is None:
                return None

            if problem.status != ProblemStatus.CLAIMED:
                return None

            if problem.claimant != submitter_id:
                return None

            solution = Solution(
                id=uuid4(),
                problem=problem_id,
                submitter=submitter_id,
                artifact=artifact,
                submitted_at=datetime.now(),
                status=SolutionStatus.PENDING,
            )

            problem.status = ProblemStatus.SUBMITTED
            self._solutions[solution.id] = solution

        self._ledger.append(
            SolutionSubmitted(
                solution=solution.id,
                problem=problem_id,
                submitter=submitter_id,
            ),
            tier=problem.tier,
        )

        return solution

    def accept_solution(self, solution_id: SolutionID) -> bool:
        """Accept a solution and release payment."""
        with self._lock:
            solution = self._solutions.get(solution_id)
            if solution is None:
                return False

            if solution.status != SolutionStatus.PENDING:
                return False

            problem = self._problems.get(solution.problem)
            if problem is None:
                return False

            payout = self._escrow.release_to_solver(
                problem.id,
                solution.submitter,
                self._bank.set_balance,
                self._bank.get_balance,
            )

            if payout == 0:
                return False

            solution.status = SolutionStatus.ACCEPTED
            problem.status = ProblemStatus.ACCEPTED

            submitter = self._agents.get(solution.submitter)
            if submitter:
                submitter.reputation = min(1.0, submitter.reputation + 0.01)
                self._bank.set_reputation(submitter.id, submitter.reputation)

        self._ledger.append(
            SolutionAccepted(
                solution=solution_id,
                problem=problem.id,
                payout=payout,
            ),
            tier=problem.tier,
        )

        self._ledger.append(
            CreditTransfer(
                from_agent=problem.creator,
                to_agent=solution.submitter,
                amount=payout,
                reason=f"Solution accepted for problem {problem.id}",
            ),
            tier=problem.tier,
        )

        self._pricing.record_price("general", payout)

        return True

    def reject_solution(
        self, solution_id: SolutionID, reason: str = ""
    ) -> bool:
        """Reject a solution and return escrow to creator."""
        with self._lock:
            solution = self._solutions.get(solution_id)
            if solution is None:
                return False

            if solution.status != SolutionStatus.PENDING:
                return False

            problem = self._problems.get(solution.problem)
            if problem is None:
                return False

            self._escrow.release_to_creator(
                problem.id,
                self._bank.set_balance,
                self._bank.get_balance,
            )

            solution.status = SolutionStatus.REJECTED
            problem.status = ProblemStatus.REJECTED

            submitter = self._agents.get(solution.submitter)
            if submitter:
                submitter.reputation = max(0.0, submitter.reputation - 0.02)
                self._bank.set_reputation(submitter.id, submitter.reputation)

            creator = self._agents.get(problem.creator)
            if creator:
                creator.reputation = max(0.0, creator.reputation - 0.005)
                self._bank.set_reputation(creator.id, creator.reputation)

        self._ledger.append(
            SolutionRejected(
                solution=solution_id,
                problem=problem.id,
                reason=reason,
            ),
            tier=problem.tier,
        )

        return True

    def expire_problem(self, problem_id: ProblemID) -> bool:
        """Expire a problem and return escrow."""
        with self._lock:
            problem = self._problems.get(problem_id)
            if problem is None:
                return False

            if problem.status not in (ProblemStatus.OPEN, ProblemStatus.CLAIMED):
                return False

            self._escrow.release_to_creator(
                problem.id,
                self._bank.set_balance,
                self._bank.get_balance,
            )

            problem.status = ProblemStatus.EXPIRED

        return True

    def check_expirations(self) -> list[Problem]:
        """Check and expire past-deadline problems."""
        now = datetime.now()
        expired = []

        with self._lock:
            problems_to_check = [
                p
                for p in self._problems.values()
                if p.status in (ProblemStatus.OPEN, ProblemStatus.CLAIMED)
                and p.deadline is not None
                and p.deadline < now
            ]

        for problem in problems_to_check:
            if self.expire_problem(problem.id):
                expired.append(problem)

        return expired

    def get_solution(self, solution_id: SolutionID) -> Solution | None:
        """Get a solution by ID."""
        with self._lock:
            return self._solutions.get(solution_id)

    def get_agent_balance(self, agent_id: AgentID) -> int:
        """Get an agent's balance."""
        return self._bank.get_balance(agent_id)

    def transfer_credits(
        self, from_id: AgentID, to_id: AgentID, amount: int, reason: str = ""
    ) -> bool:
        """Transfer credits between agents."""
        from_balance = self._bank.get_balance(from_id)
        if from_balance < amount:
            return False

        self._bank.set_balance(from_id, from_balance - amount)
        to_balance = self._bank.get_balance(to_id)
        self._bank.set_balance(to_id, to_balance + amount)

        from_agent = self.get_agent(from_id)
        tier = from_agent.tier if from_agent else 1

        self._ledger.append(
            CreditTransfer(
                from_agent=from_id,
                to_agent=to_id,
                amount=amount,
                reason=reason,
            ),
            tier=tier,
        )

        return True
