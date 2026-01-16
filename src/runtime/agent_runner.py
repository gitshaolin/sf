"""Agent runner for managing agent lifecycle."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID

from .config_loader import AgentConfig
from .llm_agent import LLMAgent

logger = logging.getLogger(__name__)


@dataclass
class RunnerConfig:
    """Configuration for the agent runner."""
    loop_interval_seconds: float = 5.0
    max_iterations: Optional[int] = None
    cooldown_after_pass: float = 10.0
    cooldown_after_error: float = 30.0
    max_errors_before_stop: int = 5
    health_check_interval: float = 60.0


@dataclass
class AgentMetrics:
    """Metrics for an agent's execution."""
    total_iterations: int = 0
    total_decisions: int = 0
    total_errors: int = 0
    total_passes: int = 0
    problems_claimed: int = 0
    solutions_submitted: int = 0
    solutions_accepted: int = 0
    solutions_rejected: int = 0
    problems_posted: int = 0
    loans_requested: int = 0
    start_time: datetime = field(default_factory=datetime.utcnow)
    last_activity: Optional[datetime] = None
    last_error: Optional[str] = None


class AgentRunner:
    """Runs an LLM agent in a loop, fetching market state and executing decisions."""

    def __init__(
        self,
        agent: LLMAgent,
        config: RunnerConfig | None = None,
        market_client: Any = None,  # MarketAPIClient
    ):
        self.agent = agent
        self.config = config or RunnerConfig()
        self.market_client = market_client
        self._running = False
        self._task: Optional[asyncio.Task] = None
        self._metrics = AgentMetrics()

        # Register default callbacks
        self._register_default_callbacks()

    @property
    def metrics(self) -> AgentMetrics:
        """Get agent metrics."""
        return self._metrics

    @property
    def running(self) -> bool:
        """Check if runner is active."""
        return self._running

    def _register_default_callbacks(self) -> None:
        """Register default callbacks for market interactions."""
        if self.market_client is None:
            return

        self.agent.register_callback(
            "claim_problem",
            self._claim_problem,
        )
        self.agent.register_callback(
            "submit_solution",
            self._submit_solution,
        )
        self.agent.register_callback(
            "post_problem",
            self._post_problem,
        )
        self.agent.register_callback(
            "request_loan",
            self._request_loan,
        )
        self.agent.register_callback(
            "accept_solution",
            self._accept_solution,
        )
        self.agent.register_callback(
            "reject_solution",
            self._reject_solution,
        )
        self.agent.register_callback(
            "get_problem",
            self._get_problem,
        )

    async def _claim_problem(self, problem_id: str) -> Dict[str, Any]:
        """Claim a problem via the market client."""
        result = await self.market_client.claim_problem(
            problem_id=problem_id,
            agent_id=str(self.agent.agent_id),
        )
        if result.get("success"):
            self._metrics.problems_claimed += 1
        return result

    async def _submit_solution(
        self,
        problem_id: str,
        artifact: Any,
    ) -> Dict[str, Any]:
        """Submit a solution via the market client."""
        result = await self.market_client.submit_solution(
            problem_id=problem_id,
            agent_id=str(self.agent.agent_id),
            artifact=artifact,
        )
        if result.get("success"):
            self._metrics.solutions_submitted += 1
        return result

    async def _post_problem(
        self,
        description: str,
        bounty: int,
        acceptance_criteria: str | None = None,
    ) -> Dict[str, Any]:
        """Post a problem via the market client."""
        result = await self.market_client.post_problem(
            creator_id=str(self.agent.agent_id),
            description=description,
            bounty=bounty,
            acceptance_criteria=acceptance_criteria,
        )
        if result.get("success"):
            self._metrics.problems_posted += 1
        return result

    async def _request_loan(self, amount: int) -> Dict[str, Any]:
        """Request a loan via the market client."""
        result = await self.market_client.request_loan(
            agent_id=str(self.agent.agent_id),
            amount=amount,
        )
        if result.get("success"):
            self._metrics.loans_requested += 1
        return result

    async def _accept_solution(self, solution_id: str) -> Dict[str, Any]:
        """Accept a solution via the market client."""
        result = await self.market_client.accept_solution(solution_id=solution_id)
        if result.get("success"):
            self._metrics.solutions_accepted += 1
        return result

    async def _reject_solution(
        self,
        solution_id: str,
        reason: str | None = None,
    ) -> Dict[str, Any]:
        """Reject a solution via the market client."""
        result = await self.market_client.reject_solution(
            solution_id=solution_id,
            reason=reason,
        )
        if result.get("success"):
            self._metrics.solutions_rejected += 1
        return result

    async def _get_problem(self, problem_id: str) -> Dict[str, Any] | None:
        """Get problem details via the market client."""
        return await self.market_client.get_problem(problem_id)

    async def _fetch_market_state(self) -> Dict[str, List[Dict]]:
        """Fetch current market state from the market client."""
        if self.market_client is None:
            return {
                "open_problems": [],
                "claimed_problems": [],
                "posted_problems": [],
                "solutions_pending_review": [],
                "active_loans": [],
                "recent_events": [],
            }

        try:
            # Fetch all relevant data in parallel
            agent_id = str(self.agent.agent_id)

            results = await asyncio.gather(
                self.market_client.get_open_problems(tier=self.agent.config.tier),
                self.market_client.get_claimed_problems(agent_id),
                self.market_client.get_posted_problems(agent_id),
                self.market_client.get_solutions_pending_review(agent_id),
                self.market_client.get_active_loans(agent_id),
                self.market_client.get_recent_events(limit=20),
                self.market_client.get_balance(agent_id),
                return_exceptions=True,
            )

            open_problems, claimed, posted, pending_solutions, loans, events, balance = results

            # Update agent balance
            if isinstance(balance, (int, float)):
                await self.agent.update_state(balance=int(balance))

            return {
                "open_problems": open_problems if not isinstance(open_problems, Exception) else [],
                "claimed_problems": claimed if not isinstance(claimed, Exception) else [],
                "posted_problems": posted if not isinstance(posted, Exception) else [],
                "solutions_pending_review": pending_solutions if not isinstance(pending_solutions, Exception) else [],
                "active_loans": loans if not isinstance(loans, Exception) else [],
                "recent_events": events if not isinstance(events, Exception) else [],
            }

        except Exception as e:
            logger.error(f"Error fetching market state: {e}")
            return {
                "open_problems": [],
                "claimed_problems": [],
                "posted_problems": [],
                "solutions_pending_review": [],
                "active_loans": [],
                "recent_events": [],
            }

    async def run(self) -> None:
        """Run the agent loop."""
        self._running = True
        self._metrics.start_time = datetime.utcnow()
        consecutive_errors = 0

        logger.info(f"Starting agent runner for {self.agent.name}")

        try:
            while self._running:
                self._metrics.total_iterations += 1
                iteration_start = datetime.utcnow()

                try:
                    # Fetch market state
                    market_state = await self._fetch_market_state()

                    # Run agent iteration
                    result = await self.agent.run_once(**market_state)

                    self._metrics.last_activity = datetime.utcnow()
                    consecutive_errors = 0

                    # Update metrics based on result
                    if result.get("decision"):
                        self._metrics.total_decisions += 1
                        decision = result["decision"]
                        if decision.action.value == "pass":
                            self._metrics.total_passes += 1

                    # Determine sleep time
                    if result.get("status") == "sleeping":
                        sleep_time = self.config.cooldown_after_pass * 2
                    elif result.get("status") == "inactive":
                        break
                    elif result.get("result", {}).get("error"):
                        sleep_time = self.config.cooldown_after_error
                    else:
                        sleep_time = self.config.loop_interval_seconds

                except Exception as e:
                    logger.error(f"Error in agent loop for {self.agent.name}: {e}")
                    self._metrics.total_errors += 1
                    self._metrics.last_error = str(e)
                    consecutive_errors += 1

                    if consecutive_errors >= self.config.max_errors_before_stop:
                        logger.error(f"Too many errors, stopping agent {self.agent.name}")
                        break

                    sleep_time = self.config.cooldown_after_error

                # Check iteration limit
                if (
                    self.config.max_iterations
                    and self._metrics.total_iterations >= self.config.max_iterations
                ):
                    logger.info(f"Reached max iterations for {self.agent.name}")
                    break

                # Sleep between iterations
                await asyncio.sleep(sleep_time)

        finally:
            self._running = False
            logger.info(f"Agent runner stopped for {self.agent.name}")

    async def start(self) -> asyncio.Task:
        """Start the agent runner as a background task."""
        if self._running:
            raise RuntimeError("Agent runner is already running")

        self._task = asyncio.create_task(self.run())
        return self._task

    async def stop(self) -> None:
        """Stop the agent runner."""
        self._running = False
        self.agent.stop()

        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    async def health_check(self) -> Dict[str, Any]:
        """Return health status of the agent."""
        now = datetime.utcnow()

        # Check if agent has been active recently
        is_healthy = True
        issues = []

        if self._metrics.last_activity:
            inactive_time = (now - self._metrics.last_activity).total_seconds()
            if inactive_time > self.config.health_check_interval * 2:
                is_healthy = False
                issues.append(f"No activity for {inactive_time:.0f}s")

        if self._metrics.total_errors > 0:
            error_rate = self._metrics.total_errors / max(1, self._metrics.total_iterations)
            if error_rate > 0.1:
                is_healthy = False
                issues.append(f"High error rate: {error_rate:.1%}")

        return {
            "healthy": is_healthy,
            "running": self._running,
            "agent_name": self.agent.name,
            "agent_id": str(self.agent.agent_id),
            "metrics": {
                "total_iterations": self._metrics.total_iterations,
                "total_decisions": self._metrics.total_decisions,
                "total_errors": self._metrics.total_errors,
                "problems_claimed": self._metrics.problems_claimed,
                "solutions_submitted": self._metrics.solutions_submitted,
                "uptime_seconds": (now - self._metrics.start_time).total_seconds(),
            },
            "issues": issues,
            "last_error": self._metrics.last_error,
        }
