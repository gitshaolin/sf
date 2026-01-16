"""Anthropic (Claude) LLM provider."""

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


class AnthropicProvider(LLMProvider):
    """Anthropic Claude API provider."""

    BASE_URL = "https://api.anthropic.com/v1"
    API_VERSION = "2023-06-01"

    def __init__(
        self,
        api_key: str,
        model: str = "claude-sonnet-4-20250514",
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
                "x-api-key": self.api_key,
                "anthropic-version": self.API_VERSION,
                "content-type": "application/json",
            },
            timeout=timeout,
        )

    @property
    def provider_name(self) -> str:
        return "anthropic"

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
        """Generate a completion using Claude."""
        start_time = time.monotonic()

        # Extract system message
        system_message = None
        conversation_messages = []
        for msg in messages:
            if msg.role == MessageRole.SYSTEM:
                system_message = msg.content
            else:
                conversation_messages.append(self._format_message(msg))

        # Build request payload
        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": conversation_messages,
        }

        if system_message:
            payload["system"] = system_message

        if tools:
            payload["tools"] = [self._format_tool(t) for t in tools]
            if tool_choice:
                payload["tool_choice"] = {"type": tool_choice}

        if stop_sequences:
            payload["stop_sequences"] = stop_sequences

        # Make request
        response = await self._client.post("/messages", json=payload)
        response.raise_for_status()
        data = response.json()

        latency_ms = (time.monotonic() - start_time) * 1000

        # Parse response
        content = ""
        tool_calls = []

        for block in data.get("content", []):
            if block["type"] == "text":
                content += block["text"]
            elif block["type"] == "tool_use":
                tool_calls.append(ToolCall(
                    id=block["id"],
                    name=block["name"],
                    arguments=block["input"],
                ))

        return LLMResponse(
            content=content,
            input_tokens=data["usage"]["input_tokens"],
            output_tokens=data["usage"]["output_tokens"],
            model=data["model"],
            provider=self.provider_name,
            tool_calls=tool_calls,
            finish_reason=data.get("stop_reason", "end_turn"),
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
        # Extract system message
        system_message = None
        conversation_messages = []
        for msg in messages:
            if msg.role == MessageRole.SYSTEM:
                system_message = msg.content
            else:
                conversation_messages.append(self._format_message(msg))

        payload: Dict[str, Any] = {
            "model": self.model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": conversation_messages,
            "stream": True,
        }

        if system_message:
            payload["system"] = system_message

        if tools:
            payload["tools"] = [self._format_tool(t) for t in tools]

        async with self._client.stream("POST", "/messages", json=payload) as response:
            response.raise_for_status()
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    data = json.loads(line[6:])
                    if data["type"] == "content_block_delta":
                        delta = data.get("delta", {})
                        if "text" in delta:
                            yield delta["text"]

    def _format_message(self, msg: LLMMessage) -> Dict[str, Any]:
        """Format a message for the Anthropic API."""
        formatted = {"role": msg.role.value}

        if msg.role == MessageRole.TOOL:
            formatted["role"] = "user"
            formatted["content"] = [{
                "type": "tool_result",
                "tool_use_id": msg.tool_call_id,
                "content": msg.content,
            }]
        elif msg.tool_calls:
            formatted["content"] = []
            if msg.content:
                formatted["content"].append({"type": "text", "text": msg.content})
            for tc in msg.tool_calls:
                formatted["content"].append({
                    "type": "tool_use",
                    "id": tc["id"],
                    "name": tc["name"],
                    "input": tc["arguments"],
                })
        else:
            formatted["content"] = msg.content

        return formatted

    def _format_tool(self, tool: ToolDefinition) -> Dict[str, Any]:
        """Format a tool for the Anthropic API."""
        return {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.input_schema,
        }

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
