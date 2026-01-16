"""Fireworks.ai LLM provider."""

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


class FireworksProvider(LLMProvider):
    """Fireworks.ai API provider for fast, cheap inference."""

    BASE_URL = "https://api.fireworks.ai/inference/v1"

    def __init__(
        self,
        api_key: str,
        model: str = "accounts/fireworks/models/llama-v3p1-70b-instruct",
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
        return "fireworks"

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
        """Generate a completion using Fireworks."""
        start_time = time.monotonic()

        # Format messages for OpenAI-compatible API
        formatted_messages = [self._format_message(msg) for msg in messages]

        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": formatted_messages,
        }

        if tools:
            payload["tools"] = [self._format_tool(t) for t in tools]
            if tool_choice:
                payload["tool_choice"] = tool_choice

        if stop_sequences:
            payload["stop"] = stop_sequences

        response = await self._client.post("/chat/completions", json=payload)
        response.raise_for_status()
        data = response.json()

        latency_ms = (time.monotonic() - start_time) * 1000

        choice = data["choices"][0]
        message = choice["message"]

        content = message.get("content", "") or ""
        tool_calls = []

        if "tool_calls" in message and message["tool_calls"]:
            for tc in message["tool_calls"]:
                tool_calls.append(ToolCall(
                    id=tc["id"],
                    name=tc["function"]["name"],
                    arguments=json.loads(tc["function"]["arguments"]),
                ))

        usage = data.get("usage", {})

        return LLMResponse(
            content=content,
            input_tokens=usage.get("prompt_tokens", 0),
            output_tokens=usage.get("completion_tokens", 0),
            model=data.get("model", self.model),
            provider=self.provider_name,
            tool_calls=tool_calls,
            finish_reason=choice.get("finish_reason", "stop"),
            latency_ms=latency_ms,
            request_id=data.get("id"),
        )

    async def stream(
        self,
        messages: List[LLMMessage],
        max_tokens: int = 4096,
        temperature: float = 0.7,
        tools: Optional[List[ToolDefinition]] = None,
        **kwargs,
    ) -> AsyncIterator[str]:
        """Stream a completion."""
        formatted_messages = [self._format_message(msg) for msg in messages]

        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": formatted_messages,
            "stream": True,
        }

        if tools:
            payload["tools"] = [self._format_tool(t) for t in tools]

        async with self._client.stream("POST", "/chat/completions", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    if line == "data: [DONE]":
                        break
                    data = json.loads(line[6:])
                    delta = data["choices"][0].get("delta", {})
                    if "content" in delta and delta["content"]:
                        yield delta["content"]

    def _format_message(self, msg: LLMMessage) -> Dict[str, Any]:
        """Format a message for the OpenAI-compatible API."""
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
                        "arguments": json.dumps(tc["arguments"]),
                    }
                }
                for tc in msg.tool_calls
            ]
        else:
            formatted["content"] = msg.content

        if msg.name:
            formatted["name"] = msg.name

        return formatted

    def _format_tool(self, tool: ToolDefinition) -> Dict[str, Any]:
        """Format a tool for the OpenAI-compatible API."""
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
