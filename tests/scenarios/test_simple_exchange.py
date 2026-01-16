"""Integration tests for simple agent exchange."""

import pytest
from uuid import uuid4

from src.core.types import Agent, ProblemStatus, SolutionStatus
from src.core.ledger import Ledger
from src.core.escrow import EscrowManager
from src.bank.bank import Bank
from src.bank.credit_score import CreditScorer
from src.market.controller import MarketController
from src.agents.base import SimpleAgent
from src.agents.decision import DecisionEngine


class TestSimpleExchange:
    def setup_method(self):
        self.ledger = Ledger()
        self.scorer = CreditScorer()
        self.bank = Bank(self.ledger, self.scorer)
        self.escrow = EscrowManager()
        self.market = MarketController(self.ledger, self.bank, self.escrow)

    def _create_agent(self, name: str, initial_balance: int = 0) -> SimpleAgent:
        agent = Agent(id=uuid4(), name=name, tier=1, reputation=1.0)
        self.market.register_agent(agent, initial_balance)
        return SimpleAgent(
            agent=agent,
            market=self.market,
            solver=lambda p: f"Solution by {name}",
            evaluator=lambda p: 0.8,
        )

    def test_full_problem_lifecycle(self):
        """Test complete flow: post -> claim -> solve -> accept."""
        alice = self._create_agent("Alice", initial_balance=500)
        bob = self._create_agent("Bob", initial_balance=100)

        problem = self.market.post_problem(
            creator_id=alice.id,
            description="Build a feature",
            bounty=100,
            acceptance_criteria="Working feature",
        )

        assert problem is not None
        assert alice.balance == 400

        claimed = self.market.claim_problem(problem.id, bob.id)
        assert claimed

        solution = self.market.submit_solution(
            problem.id,
            bob.id,
            "Feature implementation",
        )
        assert solution is not None

        accepted = self.market.accept_solution(solution.id)
        assert accepted

        assert bob.balance == 200
        assert alice.balance == 400

    def test_loan_funded_exchange(self):
        """Test agents using loans to fund activity."""
        creator = self._create_agent("Creator", initial_balance=0)
        solver = self._create_agent("Solver", initial_balance=0)

        creator_loan = self.bank.request_loan(creator.id, 500)
        assert creator_loan is not None
        assert creator.balance == 500

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Loan-funded task",
            bounty=200,
        )

        self.market.claim_problem(problem.id, solver.id)
        solution = self.market.submit_solution(problem.id, solver.id, "Done")
        self.market.accept_solution(solution.id)

        assert solver.balance == 200

        repaid = self.bank.repay(creator_loan.id, 300)
        assert repaid
        assert creator.balance == 0

    def test_rejection_returns_escrow(self):
        """Test that rejection returns escrow to creator."""
        creator = self._create_agent("Creator", initial_balance=500)
        solver = self._create_agent("Solver", initial_balance=100)

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Test task",
            bounty=200,
        )

        assert creator.balance == 300

        self.market.claim_problem(problem.id, solver.id)
        solution = self.market.submit_solution(problem.id, solver.id, "Bad work")

        rejected = self.market.reject_solution(solution.id, "Not acceptable")
        assert rejected

        assert creator.balance == 500
        assert solver.balance == 100

    def test_multiple_sequential_exchanges(self):
        """Test multiple problems being solved in sequence."""
        client = self._create_agent("Client", initial_balance=1000)
        worker = self._create_agent("Worker", initial_balance=0)

        for i in range(3):
            problem = self.market.post_problem(
                creator_id=client.id,
                description=f"Task {i}",
                bounty=100,
            )

            self.market.claim_problem(problem.id, worker.id)
            solution = self.market.submit_solution(
                problem.id, worker.id, f"Solution {i}"
            )
            self.market.accept_solution(solution.id)

        assert worker.balance == 300
        assert client.balance == 700

    def test_reputation_changes_on_outcome(self):
        """Test that reputation changes based on solution outcome."""
        creator = self._create_agent("Creator", initial_balance=500)

        # Create solver with lower initial reputation so increase is visible
        solver_agent = Agent(id=uuid4(), name="Solver", tier=1, reputation=0.8)
        self.market.register_agent(solver_agent, initial_balance=100)
        solver = SimpleAgent(
            agent=solver_agent,
            market=self.market,
            solver=lambda p: "Solution by Solver",
            evaluator=lambda p: 0.8,
        )

        solver_initial_rep = self.bank.get_reputation(solver.id)
        assert solver_initial_rep == 0.8

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Rep test",
            bounty=100,
        )
        self.market.claim_problem(problem.id, solver.id)
        solution = self.market.submit_solution(problem.id, solver.id, "Good work")
        self.market.accept_solution(solution.id)

        solver_final_rep = self.bank.get_reputation(solver.id)
        assert solver_final_rep > solver_initial_rep
