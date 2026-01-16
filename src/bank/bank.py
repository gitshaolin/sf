"""Central bank for credit creation and management."""

from datetime import datetime, timedelta
from threading import Lock
from uuid import uuid4

from src.core.types import (
    AgentID,
    Loan,
    LoanDefaulted,
    LoanID,
    LoanIssued,
    LoanRepaid,
    LoanStatus,
)
from src.core.ledger import Ledger

from .credit_score import CreditScorer


class Bank:
    """Central bank that manages the money supply via loans."""

    DEFAULT_LOAN_TERM_DAYS = 30
    BASE_INTEREST_RATE = 0.05
    MINIMUM_CREDIT_SCORE = 0.3

    def __init__(self, ledger: Ledger, scorer: CreditScorer | None = None):
        self._ledger = ledger
        self._scorer = scorer or CreditScorer()
        self._loans: dict[LoanID, Loan] = {}
        self._agent_loans: dict[AgentID, list[LoanID]] = {}
        self._total_outstanding: int = 0
        self._lock = Lock()

        self._agent_balances: dict[AgentID, int] = {}
        self._agent_reputations: dict[AgentID, float] = {}

    def register_agent(
        self, agent_id: AgentID, initial_balance: int = 0, reputation: float = 1.0
    ) -> None:
        """Register an agent with the bank."""
        with self._lock:
            self._agent_balances[agent_id] = initial_balance
            self._agent_reputations[agent_id] = reputation
            self._agent_loans[agent_id] = []

    def get_balance(self, agent_id: AgentID) -> int:
        """Get agent's current balance."""
        with self._lock:
            return self._agent_balances.get(agent_id, 0)

    def set_balance(self, agent_id: AgentID, balance: int) -> None:
        """Set agent's balance."""
        with self._lock:
            self._agent_balances[agent_id] = balance

    def adjust_balance(self, agent_id: AgentID, delta: int) -> int:
        """Adjust agent's balance by delta. Returns new balance."""
        with self._lock:
            current = self._agent_balances.get(agent_id, 0)
            new_balance = current + delta
            self._agent_balances[agent_id] = new_balance
            return new_balance

    def get_reputation(self, agent_id: AgentID) -> float:
        """Get agent's reputation."""
        with self._lock:
            return self._agent_reputations.get(agent_id, 1.0)

    def set_reputation(self, agent_id: AgentID, reputation: float) -> None:
        """Set agent's reputation."""
        with self._lock:
            self._agent_reputations[agent_id] = max(0.0, min(1.0, reputation))

    def request_loan(
        self, agent_id: AgentID, amount: int, term_days: int | None = None
    ) -> Loan | None:
        """Request a loan. Creates new credits if approved."""
        with self._lock:
            reputation = self._agent_reputations.get(agent_id, 1.0)
            credit_score = self._scorer.calculate_score(agent_id, reputation)

            if credit_score < self.MINIMUM_CREDIT_SCORE:
                return None

            risk_premium = (1 - credit_score) * 0.1
            interest_rate = self.BASE_INTEREST_RATE + risk_premium

            term = term_days or self.DEFAULT_LOAN_TERM_DAYS
            due_date = datetime.now() + timedelta(days=term)

            loan = Loan(
                id=uuid4(),
                borrower=agent_id,
                principal=amount,
                interest_rate=interest_rate,
                outstanding=amount,
                due_date=due_date,
                status=LoanStatus.ACTIVE,
            )

            current_balance = self._agent_balances.get(agent_id, 0)
            self._agent_balances[agent_id] = current_balance + amount
            self._total_outstanding += amount

            self._loans[loan.id] = loan
            if agent_id not in self._agent_loans:
                self._agent_loans[agent_id] = []
            self._agent_loans[agent_id].append(loan.id)

            self._scorer.record_loan_taken(agent_id, amount)

        self._ledger.append(
            LoanIssued(
                loan=loan.id,
                borrower=agent_id,
                principal=amount,
                interest_rate=interest_rate,
            ),
            tier=1,
        )

        return loan

    def repay(self, loan_id: LoanID, amount: int) -> bool:
        """Repay a loan. Destroys credits."""
        with self._lock:
            loan = self._loans.get(loan_id)
            if loan is None or loan.status != LoanStatus.ACTIVE:
                return False

            borrower = loan.borrower
            current_balance = self._agent_balances.get(borrower, 0)

            if current_balance < amount:
                return False

            payment = min(amount, loan.outstanding)
            self._agent_balances[borrower] = current_balance - payment
            loan.outstanding -= payment
            self._total_outstanding -= payment

            if loan.outstanding <= 0:
                loan.status = LoanStatus.REPAID
                self._scorer.record_loan_repaid(borrower, loan.principal)

        self._ledger.append(
            LoanRepaid(loan=loan_id, amount=payment, remaining=loan.outstanding),
            tier=1,
        )

        return True

    def repay_full(self, loan_id: LoanID) -> bool:
        """Repay a loan in full including interest."""
        loan = self._loans.get(loan_id)
        if loan is None:
            return False

        total_owed = int(loan.outstanding * (1 + loan.interest_rate))
        return self.repay(loan_id, total_owed)

    def process_defaults(self) -> list[Loan]:
        """Process defaulted loans. Returns list of defaulted loans."""
        now = datetime.now()
        defaulted = []

        with self._lock:
            for loan in list(self._loans.values()):
                if (
                    loan.status == LoanStatus.ACTIVE
                    and loan.due_date is not None
                    and loan.due_date < now
                    and loan.outstanding > 0
                ):
                    borrower = loan.borrower
                    balance = self._agent_balances.get(borrower, 0)

                    if balance < loan.outstanding:
                        seized = balance
                        self._agent_balances[borrower] = 0

                        reputation = self._agent_reputations.get(borrower, 1.0)
                        self._agent_reputations[borrower] = reputation * 0.5

                        written_off = loan.outstanding - seized
                        loan.status = LoanStatus.DEFAULTED
                        self._total_outstanding -= loan.outstanding

                        self._scorer.record_loan_defaulted(borrower)
                        defaulted.append(loan)

                        self._ledger.append(
                            LoanDefaulted(
                                loan=loan.id,
                                borrower=borrower,
                                amount_seized=seized,
                                amount_written_off=written_off,
                            ),
                            tier=1,
                        )

        return defaulted

    def get_loan(self, loan_id: LoanID) -> Loan | None:
        """Get a loan by ID."""
        with self._lock:
            return self._loans.get(loan_id)

    def get_agent_loans(self, agent_id: AgentID) -> list[Loan]:
        """Get all loans for an agent."""
        with self._lock:
            loan_ids = self._agent_loans.get(agent_id, [])
            return [self._loans[lid] for lid in loan_ids if lid in self._loans]

    def get_active_loans(self, agent_id: AgentID) -> list[Loan]:
        """Get active loans for an agent."""
        return [
            loan
            for loan in self.get_agent_loans(agent_id)
            if loan.status == LoanStatus.ACTIVE
        ]

    def get_total_outstanding(self) -> int:
        """Get total outstanding credit in the system."""
        with self._lock:
            return self._total_outstanding

    def get_money_supply(self) -> int:
        """Get total money supply (all agent balances)."""
        with self._lock:
            return sum(self._agent_balances.values())
