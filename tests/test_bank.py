"""Tests for the bank module."""

import pytest
from datetime import datetime, timedelta
from uuid import uuid4

from src.core.ledger import Ledger
from src.core.types import LoanStatus
from src.bank.bank import Bank
from src.bank.credit_score import CreditScorer


class TestCreditScorer:
    def test_new_agent_gets_base_score(self):
        scorer = CreditScorer()
        agent_id = uuid4()

        score = scorer.calculate_score(agent_id, reputation=1.0)
        assert score == CreditScorer.BASE_SCORE

    def test_reputation_affects_score(self):
        scorer = CreditScorer()
        agent_id = uuid4()

        high_rep = scorer.calculate_score(agent_id, reputation=1.0)
        low_rep = scorer.calculate_score(agent_id, reputation=0.5)

        assert high_rep > low_rep

    def test_repayment_improves_score(self):
        scorer = CreditScorer()
        agent_id = uuid4()

        scorer.record_loan_taken(agent_id, 100)
        scorer.record_loan_repaid(agent_id, 100)

        score = scorer.calculate_score(agent_id, reputation=1.0)
        assert score > CreditScorer.BASE_SCORE

    def test_default_hurts_score(self):
        scorer = CreditScorer()
        agent_id = uuid4()

        scorer.record_loan_taken(agent_id, 100)
        scorer.record_loan_defaulted(agent_id)

        score = scorer.calculate_score(agent_id, reputation=1.0)
        assert score < CreditScorer.BASE_SCORE

    def test_is_creditworthy(self):
        scorer = CreditScorer()
        good_agent = uuid4()
        bad_agent = uuid4()

        scorer.record_loan_taken(good_agent, 100)
        scorer.record_loan_repaid(good_agent, 100)

        for _ in range(5):
            scorer.record_loan_taken(bad_agent, 100)
            scorer.record_loan_defaulted(bad_agent)

        assert scorer.is_creditworthy(good_agent, reputation=1.0)
        assert not scorer.is_creditworthy(bad_agent, reputation=0.3)


class TestBank:
    def test_register_agent(self):
        ledger = Ledger()
        bank = Bank(ledger)

        agent_id = uuid4()
        bank.register_agent(agent_id, initial_balance=100)

        assert bank.get_balance(agent_id) == 100

    def test_request_loan_creates_credits(self):
        ledger = Ledger()
        bank = Bank(ledger)

        agent_id = uuid4()
        bank.register_agent(agent_id, initial_balance=0, reputation=1.0)

        initial_supply = bank.get_money_supply()

        loan = bank.request_loan(agent_id, 500)

        assert loan is not None
        assert loan.principal == 500
        assert loan.status == LoanStatus.ACTIVE
        assert bank.get_balance(agent_id) == 500
        assert bank.get_money_supply() == initial_supply + 500

    def test_loan_denied_for_bad_credit(self):
        ledger = Ledger()
        scorer = CreditScorer()
        bank = Bank(ledger, scorer)

        agent_id = uuid4()
        bank.register_agent(agent_id, reputation=0.1)

        for _ in range(5):
            scorer.record_loan_taken(agent_id, 100)
            scorer.record_loan_defaulted(agent_id)

        loan = bank.request_loan(agent_id, 100)
        assert loan is None

    def test_repay_destroys_credits(self):
        ledger = Ledger()
        bank = Bank(ledger)

        agent_id = uuid4()
        bank.register_agent(agent_id, reputation=1.0)

        loan = bank.request_loan(agent_id, 500)

        supply_before = bank.get_money_supply()
        bank.repay(loan.id, 200)
        supply_after = bank.get_money_supply()

        assert supply_after == supply_before - 200
        assert loan.outstanding == 300

    def test_repay_full_closes_loan(self):
        ledger = Ledger()
        bank = Bank(ledger)

        agent_id = uuid4()
        bank.register_agent(agent_id, reputation=1.0)

        loan = bank.request_loan(agent_id, 100)

        bank.set_balance(agent_id, 200)

        bank.repay_full(loan.id)

        assert loan.status == LoanStatus.REPAID

    def test_interest_rate_based_on_risk(self):
        ledger = Ledger()
        scorer = CreditScorer()
        bank = Bank(ledger, scorer)

        good_agent = uuid4()
        risky_agent = uuid4()

        # Both agents need high enough reputation to get loans
        bank.register_agent(good_agent, reputation=1.0)
        bank.register_agent(risky_agent, reputation=0.7)  # Lower but still creditworthy

        # Give good agent an excellent history
        scorer.record_loan_taken(good_agent, 100)
        scorer.record_loan_repaid(good_agent, 100)
        scorer.record_problem_completed(good_agent)
        scorer.record_problem_completed(good_agent)

        good_loan = bank.request_loan(good_agent, 100)
        risky_loan = bank.request_loan(risky_agent, 100)

        assert good_loan is not None
        assert risky_loan is not None
        assert risky_loan.interest_rate > good_loan.interest_rate

    def test_adjust_balance(self):
        ledger = Ledger()
        bank = Bank(ledger)

        agent_id = uuid4()
        bank.register_agent(agent_id, initial_balance=100)

        new_balance = bank.adjust_balance(agent_id, 50)
        assert new_balance == 150

        new_balance = bank.adjust_balance(agent_id, -30)
        assert new_balance == 120

    def test_get_active_loans(self):
        ledger = Ledger()
        bank = Bank(ledger)

        agent_id = uuid4()
        bank.register_agent(agent_id, reputation=1.0)

        loan1 = bank.request_loan(agent_id, 100)
        loan2 = bank.request_loan(agent_id, 200)

        active = bank.get_active_loans(agent_id)
        assert len(active) == 2

        bank.set_balance(agent_id, 500)
        bank.repay_full(loan1.id)

        active = bank.get_active_loans(agent_id)
        assert len(active) == 1
        assert active[0].id == loan2.id
