"""Tests for the market module."""

import pytest
from uuid import uuid4

from src.core.types import Agent, ProblemStatus, SolutionStatus
from src.core.ledger import Ledger
from src.core.escrow import EscrowManager
from src.bank.bank import Bank
from src.market.controller import MarketController
from src.market.matching import ProblemMatcher
from src.market.pricing import PricingEngine, Bid


class TestEscrowManager:
    def test_lock_escrow(self):
        escrow = EscrowManager()
        problem_id = uuid4()
        creator_id = uuid4()

        balances = {creator_id: 100}

        locked = escrow.lock_escrow(
            problem_id,
            creator_id,
            50,
            lambda aid: balances[aid],
            lambda aid, bal: balances.__setitem__(aid, bal),
        )

        assert locked
        assert balances[creator_id] == 50

        record = escrow.get_escrow(problem_id)
        assert record is not None
        assert record.amount == 50

    def test_lock_escrow_insufficient_balance(self):
        escrow = EscrowManager()
        problem_id = uuid4()
        creator_id = uuid4()

        balances = {creator_id: 30}

        locked = escrow.lock_escrow(
            problem_id,
            creator_id,
            50,
            lambda aid: balances[aid],
            lambda aid, bal: balances.__setitem__(aid, bal),
        )

        assert not locked
        assert balances[creator_id] == 30

    def test_release_to_solver(self):
        escrow = EscrowManager()
        problem_id = uuid4()
        creator_id = uuid4()
        solver_id = uuid4()

        balances = {creator_id: 100, solver_id: 0}

        escrow.lock_escrow(
            problem_id,
            creator_id,
            50,
            lambda aid: balances[aid],
            lambda aid, bal: balances.__setitem__(aid, bal),
        )

        released = escrow.release_to_solver(
            problem_id,
            solver_id,
            lambda aid, bal: balances.__setitem__(aid, bal),
            lambda aid: balances[aid],
        )

        assert released == 50
        assert balances[solver_id] == 50

    def test_release_to_creator(self):
        escrow = EscrowManager()
        problem_id = uuid4()
        creator_id = uuid4()

        balances = {creator_id: 100}

        escrow.lock_escrow(
            problem_id,
            creator_id,
            50,
            lambda aid: balances[aid],
            lambda aid, bal: balances.__setitem__(aid, bal),
        )

        released = escrow.release_to_creator(
            problem_id,
            lambda aid, bal: balances.__setitem__(aid, bal),
            lambda aid: balances[aid],
        )

        assert released == 50
        assert balances[creator_id] == 100


class TestPricingEngine:
    def test_record_and_get_market_price(self):
        pricing = PricingEngine()

        pricing.record_price("python", 100)
        pricing.record_price("python", 120)
        pricing.record_price("python", 80)

        avg = pricing.get_market_price("python")
        assert avg == 100

    def test_submit_and_get_winning_bid(self):
        pricing = PricingEngine()
        problem_id = uuid4()

        pricing.submit_bid(Bid(problem_id, uuid4(), 100))
        pricing.submit_bid(Bid(problem_id, uuid4(), 80))
        pricing.submit_bid(Bid(problem_id, uuid4(), 120))

        winner = pricing.get_winning_bid(problem_id)
        assert winner.amount == 80

    def test_suggest_price(self):
        pricing = PricingEngine()

        pricing.record_price("api", 100)
        pricing.record_price("api", 100)

        suggested = pricing.suggest_price("api", complexity=1.5)
        assert suggested == 150

    def test_is_price_competitive(self):
        pricing = PricingEngine()

        pricing.record_price("frontend", 100)

        assert pricing.is_price_competitive("frontend", 100)
        assert pricing.is_price_competitive("frontend", 110)
        assert not pricing.is_price_competitive("frontend", 200)


class TestProblemMatcher:
    def test_register_and_extract_requirements(self):
        matcher = ProblemMatcher()
        from src.core.types import Problem

        problem = Problem(
            description="Build a Python API with database integration",
            bounty=100,
        )

        reqs = matcher.extract_requirements(problem)
        assert "python" in reqs
        assert "api" in reqs
        assert "database" in reqs

    def test_calculate_match_score(self):
        matcher = ProblemMatcher()
        agent = Agent(id=uuid4(), name="Test", tier=1, reputation=0.9)
        from src.core.types import Problem

        matcher.register_capabilities(agent.id, {"python", "api"})

        problem = Problem(
            description="Build a Python API",
            bounty=100,
            tier=1,
        )

        score = matcher.calculate_match_score(agent, problem)
        assert score.score > 0.5
        assert len(score.reasons) > 0


class TestMarketController:
    def setup_method(self):
        self.ledger = Ledger()
        self.bank = Bank(self.ledger)
        self.market = MarketController(self.ledger, self.bank)

    def test_register_agent(self):
        agent = Agent(id=uuid4(), name="Test", tier=1)
        self.market.register_agent(agent, initial_balance=100)

        retrieved = self.market.get_agent(agent.id)
        assert retrieved is not None
        assert retrieved.name == "Test"
        assert self.market.get_agent_balance(agent.id) == 100

    def test_post_problem(self):
        agent = Agent(id=uuid4(), name="Creator", tier=1)
        self.market.register_agent(agent, initial_balance=200)

        problem = self.market.post_problem(
            creator_id=agent.id,
            description="Test problem",
            bounty=100,
        )

        assert problem is not None
        assert problem.bounty == 100
        assert problem.status == ProblemStatus.OPEN
        assert self.market.get_agent_balance(agent.id) == 100

    def test_post_problem_insufficient_funds(self):
        agent = Agent(id=uuid4(), name="Poor", tier=1)
        self.market.register_agent(agent, initial_balance=50)

        problem = self.market.post_problem(
            creator_id=agent.id,
            description="Expensive problem",
            bounty=100,
        )

        assert problem is None

    def test_claim_problem(self):
        creator = Agent(id=uuid4(), name="Creator", tier=1)
        solver = Agent(id=uuid4(), name="Solver", tier=1)

        self.market.register_agent(creator, initial_balance=200)
        self.market.register_agent(solver, initial_balance=100)

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Test problem",
            bounty=100,
        )

        claimed = self.market.claim_problem(problem.id, solver.id)
        assert claimed

        problem = self.market.get_problem(problem.id)
        assert problem.status == ProblemStatus.CLAIMED
        assert problem.claimant == solver.id

    def test_cannot_claim_own_problem(self):
        agent = Agent(id=uuid4(), name="Self", tier=1)
        self.market.register_agent(agent, initial_balance=200)

        problem = self.market.post_problem(
            creator_id=agent.id,
            description="My problem",
            bounty=100,
        )

        claimed = self.market.claim_problem(problem.id, agent.id)
        assert not claimed

    def test_submit_solution(self):
        creator = Agent(id=uuid4(), name="Creator", tier=1)
        solver = Agent(id=uuid4(), name="Solver", tier=1)

        self.market.register_agent(creator, initial_balance=200)
        self.market.register_agent(solver, initial_balance=100)

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Test problem",
            bounty=100,
        )

        self.market.claim_problem(problem.id, solver.id)

        solution = self.market.submit_solution(
            problem.id,
            solver.id,
            "My solution artifact",
        )

        assert solution is not None
        assert solution.artifact == "My solution artifact"
        assert solution.status == SolutionStatus.PENDING

    def test_accept_solution(self):
        creator = Agent(id=uuid4(), name="Creator", tier=1)
        solver = Agent(id=uuid4(), name="Solver", tier=1)

        self.market.register_agent(creator, initial_balance=200)
        self.market.register_agent(solver, initial_balance=0)

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Test problem",
            bounty=100,
        )

        self.market.claim_problem(problem.id, solver.id)
        solution = self.market.submit_solution(problem.id, solver.id, "Solution")

        accepted = self.market.accept_solution(solution.id)
        assert accepted

        assert self.market.get_agent_balance(solver.id) == 100

        solution = self.market.get_solution(solution.id)
        assert solution.status == SolutionStatus.ACCEPTED

    def test_reject_solution(self):
        creator = Agent(id=uuid4(), name="Creator", tier=1)
        solver = Agent(id=uuid4(), name="Solver", tier=1)

        self.market.register_agent(creator, initial_balance=200)
        self.market.register_agent(solver, initial_balance=0)

        problem = self.market.post_problem(
            creator_id=creator.id,
            description="Test problem",
            bounty=100,
        )

        self.market.claim_problem(problem.id, solver.id)
        solution = self.market.submit_solution(problem.id, solver.id, "Bad solution")

        rejected = self.market.reject_solution(solution.id, reason="Not good enough")
        assert rejected

        assert self.market.get_agent_balance(creator.id) == 200
        assert self.market.get_agent_balance(solver.id) == 0

    def test_get_open_problems(self):
        agent = Agent(id=uuid4(), name="Creator", tier=1)
        self.market.register_agent(agent, initial_balance=500)

        for i in range(3):
            self.market.post_problem(
                creator_id=agent.id,
                description=f"Problem {i}",
                bounty=100,
            )

        open_problems = self.market.get_open_problems()
        assert len(open_problems) == 3

    def test_transfer_credits(self):
        agent1 = Agent(id=uuid4(), name="Agent1", tier=1)
        agent2 = Agent(id=uuid4(), name="Agent2", tier=1)

        self.market.register_agent(agent1, initial_balance=100)
        self.market.register_agent(agent2, initial_balance=0)

        transferred = self.market.transfer_credits(agent1.id, agent2.id, 50)
        assert transferred

        assert self.market.get_agent_balance(agent1.id) == 50
        assert self.market.get_agent_balance(agent2.id) == 50
