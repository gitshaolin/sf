"""Price discovery mechanisms for the market."""

from dataclasses import dataclass, field
from enum import Enum
from uuid import UUID

from src.core.types import AgentID, ProblemID


class PricingModel(Enum):
    POSTED = "posted"
    AUCTION = "auction"
    NEGOTIATION = "negotiation"


@dataclass
class Bid:
    """A bid on a problem."""

    problem_id: ProblemID
    bidder: AgentID
    amount: int
    timestamp: float = 0.0


@dataclass
class PriceRange:
    """Price range for negotiation."""

    minimum: int
    maximum: int


class PricingEngine:
    """Handles price discovery for problems."""

    def __init__(self):
        self._bids: dict[ProblemID, list[Bid]] = {}
        self._price_history: dict[str, list[int]] = {}

    def record_price(self, problem_type: str, price: int) -> None:
        """Record a settled price for market analysis."""
        if problem_type not in self._price_history:
            self._price_history[problem_type] = []
        self._price_history[problem_type].append(price)

    def get_market_price(self, problem_type: str) -> int | None:
        """Get average market price for a problem type."""
        history = self._price_history.get(problem_type, [])
        if not history:
            return None
        return sum(history) // len(history)

    def submit_bid(self, bid: Bid) -> None:
        """Submit a bid for an auctioned problem."""
        if bid.problem_id not in self._bids:
            self._bids[bid.problem_id] = []
        self._bids[bid.problem_id].append(bid)

    def get_bids(self, problem_id: ProblemID) -> list[Bid]:
        """Get all bids for a problem."""
        return self._bids.get(problem_id, [])

    def get_winning_bid(self, problem_id: ProblemID) -> Bid | None:
        """Get the lowest bid (most competitive)."""
        bids = self.get_bids(problem_id)
        if not bids:
            return None
        return min(bids, key=lambda b: b.amount)

    def clear_bids(self, problem_id: ProblemID) -> None:
        """Clear bids for a problem after resolution."""
        self._bids.pop(problem_id, None)

    def suggest_price(
        self, problem_type: str, complexity: float = 1.0, urgency: float = 1.0
    ) -> int:
        """Suggest a price based on market conditions."""
        base_price = self.get_market_price(problem_type)

        if base_price is None:
            base_price = 100

        adjusted = int(base_price * complexity * urgency)
        return max(1, adjusted)

    def is_price_competitive(
        self, problem_type: str, price: int, threshold: float = 1.2
    ) -> bool:
        """Check if a price is competitive with market rates."""
        market_price = self.get_market_price(problem_type)
        if market_price is None:
            return True
        return price <= market_price * threshold
