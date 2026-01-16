"""Owner Agent Runner - Manages the Owner Agent lifecycle."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.agents.owner_agent import OwnerAgent, OwnerAction
from src.github.client import GitHubClient, GitHubConfig
from src.github.economy import GitHubEconomy

logger = logging.getLogger(__name__)


@dataclass
class OwnerRunnerConfig:
    """Configuration for the Owner Agent runner."""
    loop_interval_seconds: float = 30.0
    max_iterations: int | None = None
    cooldown_after_action: float = 5.0
    cooldown_after_pass: float = 60.0
    cooldown_after_error: float = 120.0
    max_consecutive_errors: int = 5


@dataclass
class OwnerRunnerMetrics:
    """Metrics for the Owner Agent runner."""
    total_iterations: int = 0
    total_decisions: int = 0
    total_errors: int = 0
    issues_created: int = 0
    prs_merged: int = 0
    prs_rejected: int = 0
    start_time: datetime = field(default_factory=datetime.utcnow)
    last_activity: datetime | None = None
    last_error: str | None = None


class OwnerRunner:
    """Runs the Owner Agent in a loop."""

    def __init__(
        self,
        agent: OwnerAgent,
        config: OwnerRunnerConfig | None = None,
    ):
        self.agent = agent
        self.config = config or OwnerRunnerConfig()
        self._running = False
        self._task: asyncio.Task | None = None
        self._metrics = OwnerRunnerMetrics()
        self._pending_requests: asyncio.Queue[str] = asyncio.Queue()

    @property
    def metrics(self) -> OwnerRunnerMetrics:
        return self._metrics

    @property
    def running(self) -> bool:
        return self._running

    def submit_request(self, request: str) -> None:
        """Submit a human request for the Owner Agent to process."""
        self._pending_requests.put_nowait(request)
        logger.info(f"Submitted request to Owner Agent: {request[:100]}...")

    async def run(self) -> None:
        """Run the Owner Agent loop."""
        self._running = True
        self._metrics.start_time = datetime.utcnow()
        consecutive_errors = 0

        logger.info(f"Starting Owner Agent runner for {self.agent.name}")

        try:
            while self._running and self.agent.active:
                self._metrics.total_iterations += 1

                try:
                    # Check for pending human requests
                    human_request = None
                    try:
                        human_request = self._pending_requests.get_nowait()
                    except asyncio.QueueEmpty:
                        pass

                    # Run one iteration
                    result = await self.agent.run_once(human_request=human_request)

                    self._metrics.last_activity = datetime.utcnow()
                    consecutive_errors = 0

                    # Update metrics
                    if result.get("decision"):
                        self._metrics.total_decisions += 1
                        decision = result["decision"]

                        if decision.action == OwnerAction.CREATE_ISSUE:
                            self._metrics.issues_created += 1
                        elif decision.action == OwnerAction.MERGE_PR:
                            self._metrics.prs_merged += 1
                        elif decision.action == OwnerAction.REJECT_PR:
                            self._metrics.prs_rejected += 1

                    # Determine sleep time
                    decision = result.get("decision")
                    if decision and decision.action == OwnerAction.PASS:
                        sleep_time = self.config.cooldown_after_pass
                    elif result.get("result", {}).get("error"):
                        sleep_time = self.config.cooldown_after_error
                    else:
                        sleep_time = self.config.cooldown_after_action

                except Exception as e:
                    logger.error(f"Error in Owner Agent loop: {e}")
                    self._metrics.total_errors += 1
                    self._metrics.last_error = str(e)
                    consecutive_errors += 1

                    if consecutive_errors >= self.config.max_consecutive_errors:
                        logger.error("Too many consecutive errors, stopping Owner Agent")
                        break

                    sleep_time = self.config.cooldown_after_error

                # Check iteration limit
                if (
                    self.config.max_iterations
                    and self._metrics.total_iterations >= self.config.max_iterations
                ):
                    logger.info("Reached max iterations for Owner Agent")
                    break

                # Sleep between iterations
                await asyncio.sleep(sleep_time)

        finally:
            self._running = False
            logger.info("Owner Agent runner stopped")

    async def start(self) -> asyncio.Task:
        """Start the Owner Agent runner as a background task."""
        if self._running:
            raise RuntimeError("Owner Agent runner is already running")

        self._task = asyncio.create_task(self.run())
        return self._task

    async def stop(self) -> None:
        """Stop the Owner Agent runner."""
        self._running = False
        self.agent.stop()

        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def health_check(self) -> dict[str, Any]:
        """Return health status of the Owner Agent."""
        now = datetime.utcnow()

        is_healthy = True
        issues = []

        if self._metrics.last_activity:
            inactive_time = (now - self._metrics.last_activity).total_seconds()
            if inactive_time > self.config.loop_interval_seconds * 5:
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
            "metrics": {
                "total_iterations": self._metrics.total_iterations,
                "total_decisions": self._metrics.total_decisions,
                "total_errors": self._metrics.total_errors,
                "issues_created": self._metrics.issues_created,
                "prs_merged": self._metrics.prs_merged,
                "prs_rejected": self._metrics.prs_rejected,
                "uptime_seconds": (now - self._metrics.start_time).total_seconds(),
            },
            "issues": issues,
            "last_error": self._metrics.last_error,
        }


async def create_owner_runner(
    name: str = "owner-sf",
    github_token: str | None = None,
    github_org: str = "gitshaolin",
    github_repo: str = "sf",
    llm_provider: str = "anthropic",
    llm_model: str = "claude-sonnet-4-20250514",
    api_key: str | None = None,
    config: OwnerRunnerConfig | None = None,
) -> OwnerRunner:
    """Create an Owner Agent runner with default configuration."""
    import os

    token = github_token or os.getenv("GITHUB_TOKEN")
    if not token:
        raise ValueError("GitHub token required")

    github_config = GitHubConfig(
        org=github_org,
        repo=github_repo,
    )

    client = GitHubClient(token=token, config=github_config)
    economy = GitHubEconomy(client)

    # Ensure the agent exists in balances
    await economy.ensure_agent_exists(
        agent_name=name,
        agent_type="owner",
        initial_balance=10000,
    )

    agent = OwnerAgent(
        name=name,
        github_client=client,
        economy=economy,
        llm_provider_name=llm_provider,
        llm_model=llm_model,
        api_key=api_key,
    )

    return OwnerRunner(agent=agent, config=config)
