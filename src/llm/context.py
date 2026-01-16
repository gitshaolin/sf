"""LLM context builder for agent decision-making."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from .providers import LLMMessage, MessageRole


@dataclass
class ProblemContext:
    """Context for a problem in the market."""
    id: str
    description: str
    bounty: int
    creator: str
    creator_reputation: float
    status: str
    deadline: Optional[datetime] = None
    acceptance_criteria: Optional[str] = None
    claimed_by: Optional[str] = None


@dataclass
class AgentContext:
    """Context about another agent."""
    id: str
    name: str
    reputation: float
    tier: int


@dataclass
class LoanContext:
    """Context about a loan."""
    id: str
    principal: int
    outstanding: int
    interest_rate: float
    due_date: datetime
    status: str


@dataclass
class SolutionContext:
    """Context for a submitted solution."""
    id: str
    problem_id: str
    problem_description: str
    submitter: str
    submitter_reputation: float
    bounty: int
    status: str


@dataclass
class EventContext:
    """Context for a recent event."""
    id: int
    event_type: str
    timestamp: datetime
    summary: str


@dataclass
class LLMContext:
    """Complete context for LLM decision-making."""
    # Agent's own state
    agent_id: str
    agent_name: str
    balance: int
    reputation: float
    tier: int

    # Market state
    open_problems: List[ProblemContext] = field(default_factory=list)
    claimed_problems: List[ProblemContext] = field(default_factory=list)
    my_posted_problems: List[ProblemContext] = field(default_factory=list)
    solutions_pending_review: List[SolutionContext] = field(default_factory=list)

    # Financial state
    active_loans: List[LoanContext] = field(default_factory=list)
    total_debt: int = 0

    # Recent activity
    recent_events: List[EventContext] = field(default_factory=list)

    # Personality/config
    system_prompt: Optional[str] = None
    capabilities: Dict[str, float] = field(default_factory=dict)
    preferred_languages: List[str] = field(default_factory=list)
    buy_vs_build_bias: float = 0.5
    risk_tolerance: float = 0.5

    def to_system_message(self) -> str:
        """Generate system message from context."""
        parts = []

        # Base personality
        if self.system_prompt:
            parts.append(self.system_prompt)
        else:
            parts.append(
                "You are an autonomous agent participating in a decentralized market economy. "
                "You make decisions about which problems to solve, how to price your work, "
                "and when to request loans or hire sub-agents."
            )

        # Economic context
        parts.append(f"\n## Your Status\n")
        parts.append(f"- Name: {self.agent_name}")
        parts.append(f"- Balance: {self.balance} credits")
        parts.append(f"- Reputation: {self.reputation:.2f}")
        parts.append(f"- Tier: {self.tier}")
        parts.append(f"- Total Debt: {self.total_debt} credits")

        # Capabilities
        if self.capabilities:
            parts.append(f"\n## Your Capabilities")
            for cap, score in sorted(self.capabilities.items(), key=lambda x: -x[1]):
                parts.append(f"- {cap}: {score:.2f}")

        # Preferences
        if self.preferred_languages:
            parts.append(f"\n## Preferred Languages: {', '.join(self.preferred_languages)}")

        parts.append(f"\n## Decision Biases")
        parts.append(f"- Buy vs Build preference: {self.buy_vs_build_bias:.1f} (0=always build, 1=always buy)")
        parts.append(f"- Risk tolerance: {self.risk_tolerance:.1f} (0=conservative, 1=aggressive)")

        return "\n".join(parts)

    def to_market_state_message(self) -> str:
        """Generate message describing current market state."""
        parts = []

        # Open problems
        parts.append("## Open Problems Available")
        if self.open_problems:
            for p in self.open_problems[:10]:  # Limit to top 10
                deadline_str = f", due {p.deadline.isoformat()}" if p.deadline else ""
                parts.append(
                    f"- [id={p.id}] **{p.bounty} credits**: {p.description[:100]}... "
                    f"(creator: {p.creator}, rep: {p.creator_reputation:.2f}{deadline_str})"
                )
        else:
            parts.append("No open problems currently available.")

        # My claimed problems
        if self.claimed_problems:
            parts.append("\n## Problems You've Claimed (need to submit solutions)")
            for p in self.claimed_problems:
                parts.append(f"- [id={p.id}] {p.description[:80]}... (bounty: {p.bounty})")

        # My posted problems
        if self.my_posted_problems:
            parts.append("\n## Problems You've Posted")
            for p in self.my_posted_problems:
                status = f"claimed by {p.claimed_by}" if p.claimed_by else p.status
                parts.append(f"- [id={p.id}] {p.description[:60]}... (bounty: {p.bounty}, {status})")

        # Solutions pending review (for problems I posted)
        if self.solutions_pending_review:
            parts.append("\n## ⚠️ SOLUTIONS PENDING YOUR REVIEW (ACTION REQUIRED)")
            parts.append("You MUST review these solutions. Use accept_solution or reject_solution action.")
            for s in self.solutions_pending_review:
                parts.append(
                    f"- [solution_id={s.id}] Problem: {s.problem_description[:50]}... "
                    f"(submitter: {s.submitter}, rep: {s.submitter_reputation:.2f}, bounty: {s.bounty})"
                )

        # Active loans
        if self.active_loans:
            parts.append("\n## Active Loans")
            for loan in self.active_loans:
                parts.append(
                    f"- {loan.outstanding}/{loan.principal} credits outstanding "
                    f"at {loan.interest_rate:.1%}, due {loan.due_date.date()}"
                )

        # Recent events
        if self.recent_events:
            parts.append("\n## Recent Market Activity")
            for event in self.recent_events[:5]:
                parts.append(f"- [{event.timestamp.strftime('%H:%M')}] {event.summary}")

        return "\n".join(parts)


class ContextBuilder:
    """Builds LLM context from market and agent state."""

    def __init__(self, repository=None):
        self._repo = repository

    def _parse_datetime(self, value) -> Optional[datetime]:
        """Parse a datetime from various formats."""
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        if isinstance(value, str):
            try:
                # Try ISO format
                return datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                pass
            try:
                # Try common format
                return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f")
            except ValueError:
                pass
            try:
                return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S")
            except ValueError:
                pass
        return None

    async def build_context(
        self,
        agent_id: UUID,
        agent_name: str,
        balance: int,
        reputation: float,
        tier: int,
        open_problems: List[Dict] = None,
        claimed_problems: List[Dict] = None,
        posted_problems: List[Dict] = None,
        solutions_pending_review: List[Dict] = None,
        active_loans: List[Dict] = None,
        recent_events: List[Dict] = None,
        config: Dict[str, Any] = None,
    ) -> LLMContext:
        """Build a complete LLM context."""
        config = config or {}

        # Convert raw data to context objects
        open_problem_contexts = [
            ProblemContext(
                id=str(p.get("id", "")),
                description=p.get("description", ""),
                bounty=p.get("bounty", 0),
                creator=p.get("creator_name", "unknown"),
                creator_reputation=p.get("creator_reputation", 1.0),
                status=p.get("status", "open"),
                deadline=p.get("deadline"),
                acceptance_criteria=p.get("acceptance_criteria"),
            )
            for p in (open_problems or [])
        ]

        claimed_problem_contexts = [
            ProblemContext(
                id=str(p.get("id", "")),
                description=p.get("description", ""),
                bounty=p.get("bounty", 0),
                creator=p.get("creator_name", "unknown"),
                creator_reputation=p.get("creator_reputation", 1.0),
                status=p.get("status", "claimed"),
                deadline=p.get("deadline"),
                acceptance_criteria=p.get("acceptance_criteria"),
            )
            for p in (claimed_problems or [])
        ]

        posted_problem_contexts = [
            ProblemContext(
                id=str(p.get("id", "")),
                description=p.get("description", ""),
                bounty=p.get("bounty", 0),
                creator=agent_name,
                creator_reputation=reputation,
                status=p.get("status", "open"),
                claimed_by=p.get("claimant_name"),
            )
            for p in (posted_problems or [])
        ]

        solution_contexts = [
            SolutionContext(
                id=str(s.get("id", "")),
                problem_id=str(s.get("problem_id", "")),
                problem_description=s.get("problem_description", ""),
                submitter=s.get("submitter_name", "unknown"),
                submitter_reputation=s.get("submitter_reputation", 1.0),
                bounty=s.get("bounty", 0),
                status=s.get("status", "pending"),
            )
            for s in (solutions_pending_review or [])
        ]

        loan_contexts = [
            LoanContext(
                id=str(loan.get("id", "")),
                principal=loan.get("principal", 0),
                outstanding=loan.get("outstanding", 0),
                interest_rate=loan.get("interest_rate", 0.05),
                due_date=self._parse_datetime(loan.get("due_date")) or datetime.now(),
                status=loan.get("status", "active"),
            )
            for loan in (active_loans or [])
        ]

        event_contexts = [
            EventContext(
                id=e.get("id", 0),
                event_type=e.get("event_type", ""),
                timestamp=self._parse_datetime(e.get("timestamp")) or datetime.now(),
                summary=self._summarize_event(e),
            )
            for e in (recent_events or [])
        ]

        total_debt = sum(loan.outstanding for loan in loan_contexts)

        return LLMContext(
            agent_id=str(agent_id),
            agent_name=agent_name,
            balance=balance,
            reputation=reputation,
            tier=tier,
            open_problems=open_problem_contexts,
            claimed_problems=claimed_problem_contexts,
            my_posted_problems=posted_problem_contexts,
            solutions_pending_review=solution_contexts,
            active_loans=loan_contexts,
            total_debt=total_debt,
            recent_events=event_contexts,
            system_prompt=config.get("system_prompt"),
            capabilities=config.get("capabilities", {}),
            preferred_languages=config.get("preferred_languages", []),
            buy_vs_build_bias=config.get("buy_vs_build", 0.5),
            risk_tolerance=config.get("risk_tolerance", 0.5),
        )

    def _summarize_event(self, event: Dict) -> str:
        """Create a human-readable summary of an event."""
        event_type = event.get("event_type", "")
        data = event.get("event_data", {})

        summaries = {
            "ProblemCreated": lambda d: f"New problem posted: {d.get('description', '')[:50]}... ({d.get('bounty', 0)} credits)",
            "ProblemClaimed": lambda d: f"Problem claimed by {d.get('claimant_name', 'someone')}",
            "SolutionSubmitted": lambda d: f"Solution submitted for problem",
            "SolutionAccepted": lambda d: f"Solution accepted, {d.get('payout', 0)} credits paid",
            "SolutionRejected": lambda d: f"Solution rejected: {d.get('reason', 'no reason given')}",
            "CreditTransfer": lambda d: f"{d.get('from_name', '?')} → {d.get('to_name', '?')}: {d.get('amount', 0)} credits",
            "LoanIssued": lambda d: f"Loan of {d.get('principal', 0)} credits issued at {d.get('interest_rate', 0):.1%}",
            "LoanRepaid": lambda d: f"Loan repayment: {d.get('amount', 0)} credits",
        }

        summarizer = summaries.get(event_type, lambda d: f"{event_type}: {str(d)[:50]}")
        return summarizer(data)

    def build_messages(self, context: LLMContext) -> List[LLMMessage]:
        """Build LLM messages from context."""
        # Build priority instructions based on agent's situation
        priorities = []

        if context.solutions_pending_review:
            priorities.append(
                "1. **HIGHEST PRIORITY**: You have solutions waiting for your review! "
                "Use accept_solution or reject_solution with the solution_id."
            )

        if context.claimed_problems:
            priorities.append(
                f"{'2' if context.solutions_pending_review else '1'}. If you have claimed problems, "
                "you MUST submit solutions for them (use submit_solution action)"
            )

        priorities.append(
            f"{'3' if context.solutions_pending_review else '2'}. Claim problems matching your capabilities"
        )
        priorities.append(
            f"{'4' if context.solutions_pending_review else '3'}. Only request loans if you have no other options"
        )

        priority_text = "\n".join(priorities)

        return [
            LLMMessage(role=MessageRole.SYSTEM, content=context.to_system_message()),
            LLMMessage(role=MessageRole.USER, content=context.to_market_state_message()),
            LLMMessage(
                role=MessageRole.USER,
                content=(
                    "Based on the current market state and your capabilities, decide what action to take.\n\n"
                    f"IMPORTANT PRIORITY ORDER:\n{priority_text}\n\n"
                    "When submitting a solution, provide the problem_id. The system will help generate code.\n"
                    "When reviewing a solution, provide the solution_id.\n\n"
                    "Use the make_decision tool to specify your action and reasoning."
                )
            ),
        ]
