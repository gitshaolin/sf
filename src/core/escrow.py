"""Escrow management for problem bounties."""

from dataclasses import dataclass, field
from threading import Lock
from uuid import UUID

from .types import AgentID, ProblemID


@dataclass
class EscrowRecord:
    """Record of credits held in escrow."""

    problem_id: ProblemID
    creator: AgentID
    amount: int
    released: bool = False


class EscrowManager:
    """Manages escrow for problem bounties."""

    def __init__(self):
        self._escrows: dict[ProblemID, EscrowRecord] = {}
        self._lock = Lock()

    def lock_escrow(
        self,
        problem_id: ProblemID,
        creator: AgentID,
        amount: int,
        agent_balance_getter: callable,
        agent_balance_setter: callable,
    ) -> bool:
        """Lock credits in escrow for a problem.

        Returns True if successful, False if insufficient balance.
        """
        with self._lock:
            current_balance = agent_balance_getter(creator)
            if current_balance < amount:
                return False

            agent_balance_setter(creator, current_balance - amount)

            self._escrows[problem_id] = EscrowRecord(
                problem_id=problem_id,
                creator=creator,
                amount=amount,
            )
            return True

    def release_to_solver(
        self,
        problem_id: ProblemID,
        solver: AgentID,
        agent_balance_setter: callable,
        agent_balance_getter: callable,
    ) -> int:
        """Release escrow to the solver on solution acceptance.

        Returns the amount released.
        """
        with self._lock:
            record = self._escrows.get(problem_id)
            if record is None or record.released:
                return 0

            current_balance = agent_balance_getter(solver)
            agent_balance_setter(solver, current_balance + record.amount)
            record.released = True

            return record.amount

    def release_to_creator(
        self,
        problem_id: ProblemID,
        agent_balance_setter: callable,
        agent_balance_getter: callable,
    ) -> int:
        """Release escrow back to creator on rejection/expiry.

        Returns the amount released.
        """
        with self._lock:
            record = self._escrows.get(problem_id)
            if record is None or record.released:
                return 0

            current_balance = agent_balance_getter(record.creator)
            agent_balance_setter(record.creator, current_balance + record.amount)
            record.released = True

            return record.amount

    def get_escrow(self, problem_id: ProblemID) -> EscrowRecord | None:
        """Get escrow record for a problem."""
        with self._lock:
            return self._escrows.get(problem_id)

    def get_locked_amount(self, creator: AgentID) -> int:
        """Get total credits locked by an agent."""
        with self._lock:
            total = 0
            for record in self._escrows.values():
                if record.creator == creator and not record.released:
                    total += record.amount
            return total
