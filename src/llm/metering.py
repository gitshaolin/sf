"""Token metering and credit charging for LLM usage."""

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Dict, List, Optional
from uuid import UUID


@dataclass
class TokenPricing:
    """Pricing configuration for LLM tokens."""
    provider: str
    model: str
    input_price_per_token: float  # Credits per input token
    output_price_per_token: float  # Credits per output token

    def calculate_cost(self, input_tokens: int, output_tokens: int) -> float:
        """Calculate total cost in credits."""
        return (
            input_tokens * self.input_price_per_token +
            output_tokens * self.output_price_per_token
        )


# Default pricing for various providers/models
DEFAULT_PRICING: Dict[str, TokenPricing] = {
    # Anthropic Claude models
    "anthropic:claude-opus-4-20250514": TokenPricing(
        provider="anthropic",
        model="claude-opus-4-20250514",
        input_price_per_token=0.015,  # $15/MTok → 0.015 credits/token
        output_price_per_token=0.075,  # $75/MTok
    ),
    "anthropic:claude-sonnet-4-20250514": TokenPricing(
        provider="anthropic",
        model="claude-sonnet-4-20250514",
        input_price_per_token=0.003,  # $3/MTok
        output_price_per_token=0.015,  # $15/MTok
    ),
    "anthropic:claude-3-haiku-20240307": TokenPricing(
        provider="anthropic",
        model="claude-3-haiku-20240307",
        input_price_per_token=0.00025,  # $0.25/MTok
        output_price_per_token=0.00125,  # $1.25/MTok
    ),

    # Fireworks models (much cheaper)
    "fireworks:llama-v3p1-70b-instruct": TokenPricing(
        provider="fireworks",
        model="accounts/fireworks/models/llama-v3p1-70b-instruct",
        input_price_per_token=0.0009,  # $0.90/MTok
        output_price_per_token=0.0009,
    ),
    "fireworks:llama-v3p1-8b-instruct": TokenPricing(
        provider="fireworks",
        model="accounts/fireworks/models/llama-v3p1-8b-instruct",
        input_price_per_token=0.0002,  # $0.20/MTok
        output_price_per_token=0.0002,
    ),
    "fireworks:mixtral-8x7b-instruct": TokenPricing(
        provider="fireworks",
        model="accounts/fireworks/models/mixtral-8x7b-instruct",
        input_price_per_token=0.0005,  # $0.50/MTok
        output_price_per_token=0.0005,
    ),

    # Eden AI (varies by backend, using approximate averages)
    "edenai:gpt-4-turbo": TokenPricing(
        provider="edenai",
        model="gpt-4-turbo",
        input_price_per_token=0.01,  # $10/MTok
        output_price_per_token=0.03,  # $30/MTok
    ),
    "edenai:gpt-3.5-turbo": TokenPricing(
        provider="edenai",
        model="gpt-3.5-turbo",
        input_price_per_token=0.0005,
        output_price_per_token=0.0015,
    ),
}


@dataclass
class UsageRecord:
    """Record of LLM usage."""
    agent_id: UUID
    provider: str
    model: str
    input_tokens: int
    output_tokens: int
    cost_credits: float
    timestamp: datetime = field(default_factory=datetime.utcnow)
    context: Optional[str] = None  # decision, code_generation, etc.
    request_id: Optional[str] = None


@dataclass
class AgentUsageSummary:
    """Summary of an agent's LLM usage."""
    agent_id: UUID
    total_requests: int
    total_input_tokens: int
    total_output_tokens: int
    total_cost: float
    period_start: datetime
    period_end: datetime
    by_provider: Dict[str, float] = field(default_factory=dict)
    by_context: Dict[str, float] = field(default_factory=dict)


class LLMMetering:
    """Tracks and charges for LLM usage."""

    def __init__(
        self,
        pricing: Dict[str, TokenPricing] | None = None,
        default_input_price: float = 0.001,
        default_output_price: float = 0.003,
    ):
        self._pricing = pricing or DEFAULT_PRICING
        self._default_input_price = default_input_price
        self._default_output_price = default_output_price
        self._usage_records: List[UsageRecord] = []

    def get_pricing(self, provider: str, model: str) -> TokenPricing:
        """Get pricing for a provider/model combination."""
        key = f"{provider}:{model}"

        if key in self._pricing:
            return self._pricing[key]

        # Try partial match
        for pricing_key, pricing in self._pricing.items():
            if pricing_key.startswith(f"{provider}:") and model in pricing_key:
                return pricing

        # Return default pricing
        return TokenPricing(
            provider=provider,
            model=model,
            input_price_per_token=self._default_input_price,
            output_price_per_token=self._default_output_price,
        )

    def calculate_cost(
        self,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
    ) -> float:
        """Calculate cost for a request."""
        pricing = self.get_pricing(provider, model)
        return pricing.calculate_cost(input_tokens, output_tokens)

    def record_usage(
        self,
        agent_id: UUID,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        context: str | None = None,
        request_id: str | None = None,
    ) -> UsageRecord:
        """Record LLM usage and calculate cost."""
        cost = self.calculate_cost(provider, model, input_tokens, output_tokens)

        record = UsageRecord(
            agent_id=agent_id,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_credits=cost,
            context=context,
            request_id=request_id,
        )

        self._usage_records.append(record)
        return record

    def get_agent_usage(
        self,
        agent_id: UUID,
        since: datetime | None = None,
        until: datetime | None = None,
    ) -> List[UsageRecord]:
        """Get usage records for an agent."""
        records = [r for r in self._usage_records if r.agent_id == agent_id]

        if since:
            records = [r for r in records if r.timestamp >= since]
        if until:
            records = [r for r in records if r.timestamp <= until]

        return records

    def get_agent_summary(
        self,
        agent_id: UUID,
        period_days: int = 30,
    ) -> AgentUsageSummary:
        """Get usage summary for an agent."""
        now = datetime.utcnow()
        since = now - timedelta(days=period_days)

        records = self.get_agent_usage(agent_id, since=since)

        by_provider: Dict[str, float] = {}
        by_context: Dict[str, float] = {}

        for r in records:
            by_provider[r.provider] = by_provider.get(r.provider, 0) + r.cost_credits
            ctx = r.context or "unknown"
            by_context[ctx] = by_context.get(ctx, 0) + r.cost_credits

        return AgentUsageSummary(
            agent_id=agent_id,
            total_requests=len(records),
            total_input_tokens=sum(r.input_tokens for r in records),
            total_output_tokens=sum(r.output_tokens for r in records),
            total_cost=sum(r.cost_credits for r in records),
            period_start=since,
            period_end=now,
            by_provider=by_provider,
            by_context=by_context,
        )

    def get_total_cost(self, agent_id: UUID) -> float:
        """Get total cost for an agent."""
        return sum(
            r.cost_credits
            for r in self._usage_records
            if r.agent_id == agent_id
        )

    def set_custom_pricing(
        self,
        provider: str,
        model: str,
        input_price: float,
        output_price: float,
    ) -> None:
        """Set custom pricing for a provider/model."""
        key = f"{provider}:{model}"
        self._pricing[key] = TokenPricing(
            provider=provider,
            model=model,
            input_price_per_token=input_price,
            output_price_per_token=output_price,
        )

    def clear_records(self, before: datetime | None = None) -> int:
        """Clear usage records, optionally before a date."""
        if before is None:
            count = len(self._usage_records)
            self._usage_records.clear()
            return count

        original_count = len(self._usage_records)
        self._usage_records = [r for r in self._usage_records if r.timestamp >= before]
        return original_count - len(self._usage_records)
