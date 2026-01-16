"""Base LLM provider abstraction."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, List, Optional
import time


class MessageRole(str, Enum):
    """Message role in conversation."""
    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"
    TOOL = "tool"


@dataclass
class LLMMessage:
    """A message in the LLM conversation."""
    role: MessageRole
    content: str
    name: Optional[str] = None
    tool_call_id: Optional[str] = None
    tool_calls: Optional[List[Dict[str, Any]]] = None


@dataclass
class ToolDefinition:
    """Tool/function definition for the LLM."""
    name: str
    description: str
    input_schema: Dict[str, Any]


@dataclass
class ToolCall:
    """A tool call made by the LLM."""
    id: str
    name: str
    arguments: Dict[str, Any]


@dataclass
class LLMResponse:
    """Response from an LLM provider."""
    content: str
    input_tokens: int
    output_tokens: int
    model: str
    provider: str
    tool_calls: List[ToolCall] = field(default_factory=list)
    finish_reason: str = "stop"
    latency_ms: float = 0.0
    request_id: Optional[str] = None

    @property
    def total_tokens(self) -> int:
        """Total tokens used."""
        return self.input_tokens + self.output_tokens

    def calculate_cost(self, input_price: float, output_price: float) -> float:
        """Calculate cost based on token pricing."""
        return (
            self.input_tokens * input_price +
            self.output_tokens * output_price
        )


class LLMProvider(ABC):
    """Abstract base class for LLM providers."""

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: Optional[str] = None,
        timeout: float = 60.0,
        max_retries: int = 3,
    ):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url
        self.timeout = timeout
        self.max_retries = max_retries

    @property
    @abstractmethod
    def provider_name(self) -> str:
        """Name of the provider."""
        pass

    @abstractmethod
    async def complete(
        self,
        messages: List[LLMMessage],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: Optional[List[ToolDefinition]] = None,
        tool_choice: Optional[str] = None,
        stop_sequences: Optional[List[str]] = None,
        **kwargs,
    ) -> LLMResponse:
        """Generate a completion."""
        pass

    @abstractmethod
    async def stream(
        self,
        messages: List[LLMMessage],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: Optional[List[ToolDefinition]] = None,
        **kwargs,
    ):
        """Stream a completion."""
        pass

    async def complete_with_retry(
        self,
        messages: List[LLMMessage],
        **kwargs,
    ) -> LLMResponse:
        """Complete with automatic retry on failure."""
        last_error = None
        for attempt in range(self.max_retries):
            try:
                return await self.complete(messages, **kwargs)
            except Exception as e:
                last_error = e
                if attempt < self.max_retries - 1:
                    await self._backoff(attempt)
        raise last_error

    async def _backoff(self, attempt: int) -> None:
        """Exponential backoff between retries."""
        import asyncio
        wait_time = min(2 ** attempt, 30)
        await asyncio.sleep(wait_time)


def create_provider(
    provider_name: str,
    api_key: str,
    model: str,
    **kwargs,
) -> LLMProvider:
    """Factory function to create an LLM provider."""
    from .anthropic import AnthropicProvider
    from .fireworks import FireworksProvider
    from .edenai import EdenAIProvider

    providers = {
        "anthropic": AnthropicProvider,
        "fireworks": FireworksProvider,
        "edenai": EdenAIProvider,
    }

    provider_class = providers.get(provider_name.lower())
    if provider_class is None:
        raise ValueError(f"Unknown provider: {provider_name}. Available: {list(providers.keys())}")

    return provider_class(api_key=api_key, model=model, **kwargs)
