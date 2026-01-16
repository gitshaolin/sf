"""LLM proxy for routing and metering."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from src.llm.providers import LLMProvider, LLMResponse, LLMMessage, create_provider
from src.llm.metering import LLMMetering

logger = logging.getLogger(__name__)


@dataclass
class ProxyConfig:
    """Configuration for the LLM proxy."""
    default_provider: str = "anthropic"
    anthropic_api_key: str = ""
    fireworks_api_key: str = ""
    edenai_api_key: str = ""
    max_concurrent_requests: int = 50
    request_timeout: float = 120.0


@dataclass
class ProxyRequest:
    """A request through the proxy."""
    id: str
    agent_id: UUID
    provider: str
    model: str
    messages: List[LLMMessage]
    max_tokens: int
    temperature: float
    timestamp: datetime = field(default_factory=datetime.utcnow)


@dataclass
class ProxyResponse:
    """Response from the proxy."""
    request_id: str
    success: bool
    response: Optional[LLMResponse] = None
    error: Optional[str] = None
    cost_credits: float = 0.0


class LLMProxy:
    """Proxy for routing LLM requests and tracking usage."""

    def __init__(self, config: ProxyConfig):
        self.config = config
        self._metering = LLMMetering()
        self._providers: Dict[str, LLMProvider] = {}
        self._semaphore = asyncio.Semaphore(config.max_concurrent_requests)
        self._request_count = 0
        self._total_tokens = 0
        self._total_cost = 0.0

        # Initialize providers
        self._init_providers()

    def _init_providers(self) -> None:
        """Initialize LLM providers."""
        if self.config.anthropic_api_key:
            try:
                self._providers["anthropic"] = create_provider(
                    provider_name="anthropic",
                    api_key=self.config.anthropic_api_key,
                    model="claude-sonnet-4-20250514",
                )
                logger.info("Initialized Anthropic provider")
            except Exception as e:
                logger.error(f"Failed to init Anthropic: {e}")

        if self.config.fireworks_api_key:
            try:
                self._providers["fireworks"] = create_provider(
                    provider_name="fireworks",
                    api_key=self.config.fireworks_api_key,
                    model="accounts/fireworks/models/llama-v3p1-70b-instruct",
                )
                logger.info("Initialized Fireworks provider")
            except Exception as e:
                logger.error(f"Failed to init Fireworks: {e}")

        if self.config.edenai_api_key:
            try:
                self._providers["edenai"] = create_provider(
                    provider_name="edenai",
                    api_key=self.config.edenai_api_key,
                    model="gpt-4-turbo",
                )
                logger.info("Initialized Eden AI provider")
            except Exception as e:
                logger.error(f"Failed to init Eden AI: {e}")

    def get_available_providers(self) -> List[str]:
        """Get list of available providers."""
        return list(self._providers.keys())

    async def complete(
        self,
        agent_id: UUID,
        messages: List[LLMMessage],
        provider: str | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        **kwargs,
    ) -> ProxyResponse:
        """Route a completion request through the proxy."""
        async with self._semaphore:
            return await self._complete_internal(
                agent_id=agent_id,
                messages=messages,
                provider=provider,
                model=model,
                max_tokens=max_tokens,
                temperature=temperature,
                **kwargs,
            )

    async def _complete_internal(
        self,
        agent_id: UUID,
        messages: List[LLMMessage],
        provider: str | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        **kwargs,
    ) -> ProxyResponse:
        """Internal completion handler."""
        request_id = f"req_{datetime.utcnow().timestamp()}"
        provider_name = provider or self.config.default_provider

        # Get provider
        llm_provider = self._providers.get(provider_name)
        if llm_provider is None:
            # Fallback to any available provider
            if self._providers:
                provider_name = list(self._providers.keys())[0]
                llm_provider = self._providers[provider_name]
            else:
                return ProxyResponse(
                    request_id=request_id,
                    success=False,
                    error="No LLM providers available",
                )

        try:
            # Make request
            response = await asyncio.wait_for(
                llm_provider.complete(
                    messages=messages,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    **kwargs,
                ),
                timeout=self.config.request_timeout,
            )

            # Record usage
            usage_record = self._metering.record_usage(
                agent_id=agent_id,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                context="proxy_request",
                request_id=request_id,
            )

            # Update stats
            self._request_count += 1
            self._total_tokens += response.total_tokens
            self._total_cost += usage_record.cost_credits

            return ProxyResponse(
                request_id=request_id,
                success=True,
                response=response,
                cost_credits=usage_record.cost_credits,
            )

        except asyncio.TimeoutError:
            return ProxyResponse(
                request_id=request_id,
                success=False,
                error="Request timed out",
            )
        except Exception as e:
            logger.error(f"LLM request failed: {e}")
            return ProxyResponse(
                request_id=request_id,
                success=False,
                error=str(e),
            )

    def get_agent_usage(
        self,
        agent_id: UUID,
        since: datetime | None = None,
    ) -> Dict[str, Any]:
        """Get usage stats for an agent."""
        records = self._metering.get_agent_usage(agent_id, since=since)
        summary = self._metering.get_agent_summary(agent_id)

        return {
            "total_requests": summary.total_requests,
            "total_input_tokens": summary.total_input_tokens,
            "total_output_tokens": summary.total_output_tokens,
            "total_cost": summary.total_cost,
            "by_provider": summary.by_provider,
            "recent_requests": len(records),
        }

    def get_stats(self) -> Dict[str, Any]:
        """Get proxy statistics."""
        return {
            "available_providers": self.get_available_providers(),
            "default_provider": self.config.default_provider,
            "total_requests": self._request_count,
            "total_tokens": self._total_tokens,
            "total_cost": self._total_cost,
            "max_concurrent": self.config.max_concurrent_requests,
        }

    async def close(self) -> None:
        """Close all providers."""
        for provider in self._providers.values():
            if hasattr(provider, "close"):
                await provider.close()
        self._providers.clear()
