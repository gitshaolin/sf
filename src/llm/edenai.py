"""Eden AI multi-model gateway provider."""

import json
import time
from typing import Any, AsyncIterator, Dict, List, Optional

import httpx

from .providers import (
    LLMMessage,
    LLMProvider,
    LLMResponse,
    MessageRole,
    ToolCall,
    ToolDefinition,
)


class EdenAIProvider(LLMProvider):
    """Eden AI multi-model gateway provider."""

    BASE_URL = "https://api.edenai.run/v2"

    # Model mapping for Eden AI
    MODEL_PROVIDERS = {
        "gpt-4": "openai",
        "gpt-4-turbo": "openai",
        "gpt-3.5-turbo": "openai",
        "claude-3-opus": "anthropic",
        "claude-3-sonnet": "anthropic",
        "claude-3-haiku": "anthropic",
        "llama-3-70b": "meta",
        "llama-3-8b": "meta",
        "mistral-large": "mistralai",
        "mistral-medium": "mistralai",
        "gemini-pro": "google",
    }

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4-turbo",
        base_url: Optional[str] = None,
        timeout: float = 60.0,
        max_retries: int = 3,
    ):
        super().__init__(
            api_key=api_key,
            model=model,
            base_url=base_url or self.BASE_URL,
            timeout=timeout,
            max_retries=max_retries,
        )
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
            },
            timeout=timeout,
        )

    @property
    def provider_name(self) -> str:
        return "edenai"

    def _get_backend_provider(self, model: str) -> str:
        """Get the backend provider for a model."""
        return self.MODEL_PROVIDERS.get(model, "openai")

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
        """Generate a completion using Eden AI."""
        start_time = time.monotonic()

        backend_provider = self._get_backend_provider(self.model)

        # Build the conversation text or structured messages
        formatted_messages = [self._format_message(msg) for msg in messages]

        # Eden AI uses a slightly different API structure
        payload: Dict[str, Any] = {
            "providers": backend_provider,
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": formatted_messages,
        }

        if tools:
            payload["tools"] = [self._format_tool(t) for t in tools]
            if tool_choice:
                payload["tool_choice"] = {"type": tool_choice}

        if stop_sequences:
            payload["stop_sequences"] = stop_sequences

        response = await self._client.post("/text/chat", json=payload)
        response.raise_for_status()
        data = response.json()

        latency_ms = (time.monotonic() - start_time) * 1000

        # Eden AI returns results per provider
        provider_result = data.get(backend_provider, {})

        if provider_result.get("status") == "fail":
            raise Exception(f"Eden AI error: {provider_result.get('error', {}).get('message', 'Unknown error')}")

        content = provider_result.get("generated_text", "")

        # Parse tool calls if present
        tool_calls = []
        message_data = provider_result.get("message", {})
        if "tool_calls" in message_data:
            for tc in message_data["tool_calls"]:
                tool_calls.append(ToolCall(
                    id=tc.get("id", ""),
                    name=tc.get("function", {}).get("name", ""),
                    arguments=json.loads(tc.get("function", {}).get("arguments", "{}")),
                ))

        # Token usage
        usage = provider_result.get("usage", {})

        return LLMResponse(
            content=content,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            model=self.model,
            provider=self.provider_name,
            tool_calls=tool_calls,
            finish_reason=provider_result.get("finish_reason", "stop"),
            latency_ms=latency_ms,
            request_id=data.get("request_id"),
        )

    async def stream(
        self,
        messages: List[LLMMessage],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: Optional[List[ToolDefinition]] = None,
        **kwargs,
    ) -> AsyncIterator[str]:
        """Stream a completion (Eden AI streaming support varies by backend)."""
        backend_provider = self._get_backend_provider(self.model)
        formatted_messages = [self._format_message(msg) for msg in messages]

        payload: Dict[str, Any] = {
            "providers": backend_provider,
            "model": self.model,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "messages": formatted_messages,
            "stream": True,
        }

        if tools:
            payload["tools"] = [self._format_tool(t) for t in tools]

        async with self._client.stream("POST", "/text/chat", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    if line == "data: [DONE]":
                        break
                    try:
                        data = json.loads(line[6:])
                        text = data.get(backend_provider, {}).get("generated_text", "")
                        if text:
                            yield text
                    except json.JSONDecodeError:
                        continue

    def _format_message(self, msg: LLMMessage) -> Dict[str, Any]:
        """Format a message for Eden AI."""
        formatted: Dict[str, Any] = {"role": msg.role.value}

        if msg.role == MessageRole.TOOL:
            formatted["role"] = "tool"
            formatted["content"] = msg.content
            formatted["tool_call_id"] = msg.tool_call_id
        elif msg.tool_calls:
            formatted["content"] = msg.content or ""
            formatted["tool_calls"] = [
                {
                    "id": tc["id"],
                    "type": "function",
                    "function": {
                        "name": tc["name"],
                        "arguments": json.dumps(tc["arguments"]) if isinstance(tc["arguments"], dict) else tc["arguments"],
                    }
                }
                for tc in msg.tool_calls
            ]
        else:
            formatted["content"] = msg.content

        return formatted

    def _format_tool(self, tool: ToolDefinition) -> Dict[str, Any]:
        """Format a tool for Eden AI."""
        return {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.input_schema,
            }
        }

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
