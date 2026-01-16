"""Core type definitions for the agent market economy."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any
from uuid import UUID, uuid4


class CreditStatus(Enum):
    GENESIS = "genesis"
    REWARD = "reward"
    TRANSFER = "transfer"


class ProblemStatus(Enum):
    OPEN = "open"
    CLAIMED = "claimed"
    SUBMITTED = "submitted"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"


class SolutionStatus(Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class LoanStatus(Enum):
    ACTIVE = "active"
    REPAID = "repaid"
    DEFAULTED = "defaulted"


AgentID = UUID
ProblemID = UUID
SolutionID = UUID
LoanID = UUID
TierID = int


@dataclass
class Credit:
    """The universal currency unit."""

    id: UUID = field(default_factory=uuid4)
    amount: int = 0
    owner: AgentID | None = None
    minted_at: datetime = field(default_factory=datetime.now)
    source: CreditStatus = CreditStatus.GENESIS


@dataclass
class Loan:
    """A loan from the bank to an agent."""

    id: LoanID = field(default_factory=uuid4)
    borrower: AgentID | None = None
    principal: int = 0
    interest_rate: float = 0.05
    outstanding: int = 0
    due_date: datetime | None = None
    status: LoanStatus = LoanStatus.ACTIVE

    def __post_init__(self):
        if self.outstanding == 0:
            self.outstanding = self.principal


@dataclass
class Agent:
    """An autonomous entity in the market."""

    id: AgentID = field(default_factory=uuid4)
    name: str = ""
    tier: int = 1
    balance: int = 0
    parent: AgentID | None = None
    reputation: float = 1.0
    ledger_access: list[TierID] = field(default_factory=list)
    active: bool = True

    def __post_init__(self):
        if not self.ledger_access:
            self.ledger_access = [self.tier]


@dataclass
class Problem:
    """A work item posted to the market."""

    id: ProblemID = field(default_factory=uuid4)
    creator: AgentID | None = None
    description: str = ""
    bounty: int = 0
    escrow: int = 0
    status: ProblemStatus = ProblemStatus.OPEN
    claimant: AgentID | None = None
    deadline: datetime | None = None
    tier: int = 1
    acceptance_criteria: str = ""

    def __post_init__(self):
        if self.escrow == 0:
            self.escrow = self.bounty


@dataclass
class Solution:
    """A deliverable submitted against a problem."""

    id: SolutionID = field(default_factory=uuid4)
    problem: ProblemID | None = None
    submitter: AgentID | None = None
    artifact: Any = None
    submitted_at: datetime = field(default_factory=datetime.now)
    status: SolutionStatus = SolutionStatus.PENDING


# Event types for the ledger


@dataclass
class CreditTransfer:
    """Credit transfer between agents."""

    from_agent: AgentID | None
    to_agent: AgentID
    amount: int
    reason: str = ""


@dataclass
class ProblemCreated:
    """A new problem was posted."""

    problem: ProblemID
    creator: AgentID
    bounty: int
    description: str = ""


@dataclass
class ProblemClaimed:
    """A problem was claimed by an agent."""

    problem: ProblemID
    claimant: AgentID


@dataclass
class SolutionSubmitted:
    """A solution was submitted."""

    solution: SolutionID
    problem: ProblemID
    submitter: AgentID


@dataclass
class SolutionAccepted:
    """A solution was accepted."""

    solution: SolutionID
    problem: ProblemID
    payout: int


@dataclass
class SolutionRejected:
    """A solution was rejected."""

    solution: SolutionID
    problem: ProblemID
    reason: str = ""


@dataclass
class AgentSpawned:
    """A new agent was created."""

    parent: AgentID
    child: AgentID
    allocation: int = 0


@dataclass
class LoanIssued:
    """A loan was issued by the bank."""

    loan: LoanID
    borrower: AgentID
    principal: int
    interest_rate: float


@dataclass
class LoanRepaid:
    """A loan was repaid."""

    loan: LoanID
    amount: int
    remaining: int


@dataclass
class LoanDefaulted:
    """A loan defaulted."""

    loan: LoanID
    borrower: AgentID
    amount_seized: int
    amount_written_off: int


Event = (
    CreditTransfer
    | ProblemCreated
    | ProblemClaimed
    | SolutionSubmitted
    | SolutionAccepted
    | SolutionRejected
    | AgentSpawned
    | LoanIssued
    | LoanRepaid
    | LoanDefaulted
)


@dataclass
class LedgerEntry:
    """An entry in the append-only ledger."""

    id: int = 0
    timestamp: datetime = field(default_factory=datetime.now)
    tier: int = 1
    event: Event | None = None
