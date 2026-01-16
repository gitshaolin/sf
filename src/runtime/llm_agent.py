"""LLM-powered agent implementation."""

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID

from src.llm.providers import LLMProvider, LLMResponse, create_provider
from src.llm.context import ContextBuilder, LLMContext
from src.llm.decisions import (
    ActionType,
    Decision,
    DecisionParser,
    DecisionSchema,
    CodeGenerationSchema,
)
from src.llm.metering import LLMMetering

from .config_loader import AgentConfig

logger = logging.getLogger(__name__)


@dataclass
class AgentState:
    """Current state of an LLM agent."""
    agent_id: UUID
    name: str
    balance: int
    reputation: float
    tier: int
    active: bool = True
    last_decision: Optional[Decision] = None
    last_decision_time: Optional[datetime] = None
    consecutive_passes: int = 0
    total_decisions: int = 0


class LLMAgent:
    """An autonomous agent powered by an LLM."""

    MAX_CONSECUTIVE_PASSES = 5
    DECISION_COOLDOWN_SECONDS = 1.0

    def __init__(
        self,
        agent_id: UUID,
        name: str,
        config: AgentConfig,
        llm_provider: LLMProvider | None = None,
        metering: LLMMetering | None = None,
        api_key: str | None = None,
    ):
        self.agent_id = agent_id
        self.name = name
        self.config = config
        self.metering = metering or LLMMetering()
        self._context_builder = ContextBuilder()
        self._decision_parser = DecisionParser()

        # Initialize LLM provider
        if llm_provider:
            self._provider = llm_provider
        else:
            import os
            api_key = api_key or os.getenv(f"{config.llm.provider.upper()}_API_KEY")
            if not api_key:
                raise ValueError(f"No API key for {config.llm.provider}")

            self._provider = create_provider(
                provider_name=config.llm.provider,
                api_key=api_key,
                model=config.llm.model,
            )

        # State
        self._state = AgentState(
            agent_id=agent_id,
            name=name,
            balance=0,
            reputation=1.0,
            tier=config.tier,
        )
        self._active = True

        # Callbacks for interacting with the market
        self._callbacks: Dict[str, Callable] = {}

    @property
    def state(self) -> AgentState:
        """Get current agent state."""
        return self._state

    @property
    def active(self) -> bool:
        """Check if agent is active."""
        return self._active and self._state.active

    def stop(self) -> None:
        """Stop the agent."""
        self._active = False
        self._state.active = False

    def register_callback(self, name: str, callback: Callable) -> None:
        """Register a callback for market interactions."""
        self._callbacks[name] = callback

    async def update_state(
        self,
        balance: int | None = None,
        reputation: float | None = None,
    ) -> None:
        """Update agent state."""
        if balance is not None:
            self._state.balance = balance
        if reputation is not None:
            self._state.reputation = reputation

    async def make_decision(
        self,
        open_problems: List[Dict] = None,
        claimed_problems: List[Dict] = None,
        posted_problems: List[Dict] = None,
        solutions_pending_review: List[Dict] = None,
        active_loans: List[Dict] = None,
        recent_events: List[Dict] = None,
    ) -> Decision:
        """Make a decision based on current market state."""
        # Build context
        context = await self._context_builder.build_context(
            agent_id=self.agent_id,
            agent_name=self.name,
            balance=self._state.balance,
            reputation=self._state.reputation,
            tier=self._state.tier,
            open_problems=open_problems or [],
            claimed_problems=claimed_problems or [],
            posted_problems=posted_problems or [],
            solutions_pending_review=solutions_pending_review or [],
            active_loans=active_loans or [],
            recent_events=recent_events or [],
            config={
                "system_prompt": self.config.personality.system_prompt,
                "capabilities": self.config.capabilities,
                "preferred_languages": self.config.personality.preferred_languages,
                "buy_vs_build": self.config.personality.buy_vs_build,
                "risk_tolerance": self.config.personality.risk_tolerance,
            },
        )

        # Build messages
        messages = self._context_builder.build_messages(context)

        # Get decision from LLM
        try:
            response = await self._provider.complete(
                messages=messages,
                max_tokens=self.config.llm.max_tokens,
                temperature=self.config.llm.temperature,
                tools=[DecisionSchema.get_tool()],
                tool_choice="required",
            )

            # Record usage
            self.metering.record_usage(
                agent_id=self.agent_id,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                context="decision",
                request_id=response.request_id,
            )

            # Debug logging
            logger.info(f"LLM response for {self.name}: tool_calls={len(response.tool_calls)}, content_len={len(response.content)}")
            if response.tool_calls:
                for tc in response.tool_calls:
                    logger.info(f"  Tool call: {tc.name} -> {tc.arguments}")
            elif response.content:
                logger.info(f"  Content (first 500 chars): {response.content[:500]}")

            # Parse decision
            decision = self._decision_parser.parse(
                tool_calls=response.tool_calls,
                text=response.content,
            )

            # Log the decision
            logger.info(
                f"Agent {self.name} decided: {decision.action.value} - {decision.reasoning[:100]}"
            )
            if decision.problem_id:
                logger.info(f"  problem_id: {decision.problem_id}")
            if decision.solution_id:
                logger.info(f"  solution_id: {decision.solution_id}")

        except Exception as e:
            logger.error(f"Error making decision for {self.name}: {e}")
            decision = Decision(
                action=ActionType.PASS,
                reasoning=f"Error during decision: {str(e)}",
                confidence=0.0,
            )

        # Update state
        self._state.last_decision = decision
        self._state.last_decision_time = datetime.utcnow()
        self._state.total_decisions += 1

        if decision.action == ActionType.PASS:
            self._state.consecutive_passes += 1
        else:
            self._state.consecutive_passes = 0

        return decision

    async def generate_solution(
        self,
        problem_description: str,
        acceptance_criteria: str | None = None,
        existing_code: str | None = None,
    ) -> Dict[str, Any]:
        """Generate code to solve a problem."""
        from src.llm.providers import LLMMessage, MessageRole

        # Build prompt for code generation
        system_prompt = self.config.personality.system_prompt or ""
        if self.config.personality.code_style:
            system_prompt += f"\n\nCode Style Guidelines:\n{self.config.personality.code_style}"

        if self.config.personality.preferred_languages:
            system_prompt += (
                f"\n\nPreferred languages: {', '.join(self.config.personality.preferred_languages)}"
            )

        messages = [
            LLMMessage(role=MessageRole.SYSTEM, content=system_prompt),
            LLMMessage(
                role=MessageRole.USER,
                content=self._build_code_prompt(
                    problem_description,
                    acceptance_criteria,
                    existing_code,
                ),
            ),
        ]

        try:
            response = await self._provider.complete(
                messages=messages,
                max_tokens=8192,  # More tokens for code
                temperature=0.3,  # Lower temperature for more deterministic code
                tools=[CodeGenerationSchema.TOOL_DEFINITION],
            )

            # Record usage
            self.metering.record_usage(
                agent_id=self.agent_id,
                provider=response.provider,
                model=response.model,
                input_tokens=response.input_tokens,
                output_tokens=response.output_tokens,
                context="code_generation",
                request_id=response.request_id,
            )

            # Extract code from response
            if response.tool_calls:
                for tc in response.tool_calls:
                    if tc.name == "generate_code":
                        return tc.arguments

            # Fall back to extracting from text
            return self._extract_code_from_text(response.content)

        except Exception as e:
            logger.error(f"Error generating solution for {self.name}: {e}")
            return {
                "error": str(e),
                "language": "unknown",
                "code": "",
            }

    def _build_code_prompt(
        self,
        description: str,
        criteria: str | None,
        existing_code: str | None,
    ) -> str:
        """Build the prompt for code generation."""
        parts = [
            "## Problem Description",
            description,
        ]

        if criteria:
            parts.extend([
                "\n## Acceptance Criteria",
                criteria,
            ])

        if existing_code:
            parts.extend([
                "\n## Existing Code (to modify/extend)",
                f"```\n{existing_code}\n```",
            ])

        parts.extend([
            "\n## Instructions",
            "Generate a complete, working solution using the generate_code tool.",
            "Include all necessary code, dependencies, and a brief explanation.",
            "The code should be production-ready with proper error handling.",
        ])

        return "\n".join(parts)

    def _extract_code_from_text(self, text: str) -> Dict[str, Any]:
        """Extract code from response text (fallback)."""
        # Look for code blocks
        import re

        code_blocks = re.findall(r"```(\w+)?\n(.*?)```", text, re.DOTALL)

        if code_blocks:
            language, code = code_blocks[0]
            return {
                "language": language or "python",
                "code": code.strip(),
                "explanation": text[:500] if len(text) > 500 else text,
            }

        return {
            "language": "unknown",
            "code": text,
            "explanation": "Code extracted from raw response",
        }

    async def execute_decision(self, decision: Decision) -> Dict[str, Any]:
        """Execute a decision using registered callbacks."""
        result = {"success": False, "action": decision.action.value}

        callback = self._callbacks.get(decision.action.value)
        if callback is None:
            result["error"] = f"No callback registered for {decision.action.value}"
            return result

        try:
            if decision.action == ActionType.CLAIM_PROBLEM:
                logger.info(f"Agent {self.name} attempting to claim problem {decision.problem_id}")
                result["data"] = await callback(decision.problem_id)
                logger.info(f"Claim result: {result['data']}")

            elif decision.action == ActionType.SUBMIT_SOLUTION:
                # Generate solution if not provided
                if not decision.code and not decision.artifact:
                    # Need to get problem details first
                    get_problem = self._callbacks.get("get_problem")
                    if get_problem:
                        problem = await get_problem(decision.problem_id)
                        if problem:
                            solution = await self.generate_solution(
                                problem.get("description", ""),
                                problem.get("acceptance_criteria"),
                            )
                            decision.artifact = solution

                result["data"] = await callback(
                    decision.problem_id,
                    decision.code or decision.artifact,
                )

            elif decision.action == ActionType.POST_PROBLEM:
                result["data"] = await callback(
                    decision.description,
                    decision.bounty,
                    decision.acceptance_criteria,
                )

            elif decision.action == ActionType.ACCEPT_SOLUTION:
                logger.info(f"Agent {self.name} accepting solution {decision.solution_id}")
                result["data"] = await callback(decision.solution_id)
                logger.info(f"Accept result: {result['data']}")

            elif decision.action == ActionType.REJECT_SOLUTION:
                logger.info(f"Agent {self.name} rejecting solution {decision.solution_id}")
                result["data"] = await callback(decision.solution_id, decision.rejection_reason)
                logger.info(f"Reject result: {result['data']}")

            elif decision.action == ActionType.REQUEST_LOAN:
                result["data"] = await callback(decision.loan_amount)

            elif decision.action == ActionType.REPAY_LOAN:
                result["data"] = await callback(decision.loan_id)

            elif decision.action == ActionType.PASS:
                result["data"] = None

            result["success"] = True

        except Exception as e:
            logger.error(f"Error executing decision for {self.name}: {e}")
            result["error"] = str(e)

        return result

    async def run_once(
        self,
        open_problems: List[Dict] = None,
        claimed_problems: List[Dict] = None,
        posted_problems: List[Dict] = None,
        solutions_pending_review: List[Dict] = None,
        active_loans: List[Dict] = None,
        recent_events: List[Dict] = None,
    ) -> Dict[str, Any]:
        """Run one iteration of the agent loop."""
        if not self.active:
            return {"status": "inactive"}

        # Check for too many consecutive passes
        if self._state.consecutive_passes >= self.MAX_CONSECUTIVE_PASSES:
            logger.info(f"{self.name} has passed {self.MAX_CONSECUTIVE_PASSES} times, sleeping")
            return {"status": "sleeping", "consecutive_passes": self._state.consecutive_passes}

        # Make decision
        decision = await self.make_decision(
            open_problems=open_problems,
            claimed_problems=claimed_problems,
            posted_problems=posted_problems,
            solutions_pending_review=solutions_pending_review,
            active_loans=active_loans,
            recent_events=recent_events,
        )

        # Execute decision
        result = await self.execute_decision(decision)

        return {
            "status": "active",
            "decision": decision,
            "result": result,
        }

    async def close(self) -> None:
        """Clean up resources."""
        if hasattr(self._provider, "close"):
            await self._provider.close()
