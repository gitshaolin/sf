"""Worker Agent Runner - Manages the Worker Agent lifecycle."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.agents.worker_agent import WorkerAgent, WorkerConfig, WorkerAction
from src.github.client import GitHubClient, GitHubConfig
from src.github.economy import GitHubEconomy

logger = logging.getLogger(__name__)


@dataclass
class WorkerRunnerConfig:
    """Configuration for the Worker Agent runner."""
    loop_interval_seconds: float = 10.0
    max_iterations: int | None = None
    cooldown_after_action: float = 5.0
    cooldown_after_claim: float = 2.0  # Quick follow-up after claim
    cooldown_after_pass: float = 30.0
    cooldown_after_error: float = 60.0
    max_consecutive_errors: int = 5
    max_consecutive_passes: int = 10


@dataclass
class WorkerRunnerMetrics:
    """Metrics for the Worker Agent runner."""
    total_iterations: int = 0
    total_decisions: int = 0
    total_errors: int = 0
    total_passes: int = 0
    consecutive_passes: int = 0
    issues_claimed: int = 0
    prs_opened: int = 0
    code_pushes: int = 0
    start_time: datetime = field(default_factory=datetime.utcnow)
    last_activity: datetime | None = None
    last_error: str | None = None


class WorkerRunner:
    """Runs a Worker Agent in a loop."""

    def __init__(
        self,
        agent: WorkerAgent,
        config: WorkerRunnerConfig | None = None,
    ):
        self.agent = agent
        self.config = config or WorkerRunnerConfig()
        self._running = False
        self._task: asyncio.Task | None = None
        self._metrics = WorkerRunnerMetrics()

    @property
    def metrics(self) -> WorkerRunnerMetrics:
        return self._metrics

    @property
    def running(self) -> bool:
        return self._running

    async def run(self) -> None:
        """Run the Worker Agent loop."""
        self._running = True
        self._metrics.start_time = datetime.utcnow()
        consecutive_errors = 0

        logger.info(f"Starting Worker Agent runner for {self.agent.name}")

        try:
            while self._running and self.agent.active:
                self._metrics.total_iterations += 1

                try:
                    # Run one iteration
                    result = await self.agent.run_once()

                    self._metrics.last_activity = datetime.utcnow()
                    consecutive_errors = 0

                    # Update metrics
                    if result.get("decision"):
                        self._metrics.total_decisions += 1
                        decision = result["decision"]

                        if decision.action == WorkerAction.PASS:
                            self._metrics.total_passes += 1
                            self._metrics.consecutive_passes += 1
                        else:
                            self._metrics.consecutive_passes = 0

                        if decision.action == WorkerAction.CLAIM_ISSUE:
                            self._metrics.issues_claimed += 1
                        elif decision.action == WorkerAction.OPEN_PR:
                            self._metrics.prs_opened += 1
                        elif decision.action == WorkerAction.PUSH_CODE:
                            self._metrics.code_pushes += 1

                    # Check for too many passes (sleep mode)
                    if self._metrics.consecutive_passes >= self.config.max_consecutive_passes:
                        logger.info(f"Worker {self.agent.name} entering sleep mode after {self._metrics.consecutive_passes} passes")
                        await asyncio.sleep(self.config.cooldown_after_pass * 5)
                        self._metrics.consecutive_passes = 0
                        continue

                    # Determine sleep time based on action
                    decision = result.get("decision")
                    if decision:
                        if decision.action == WorkerAction.PASS:
                            sleep_time = self.config.cooldown_after_pass
                        elif decision.action == WorkerAction.CLAIM_ISSUE:
                            sleep_time = self.config.cooldown_after_claim
                        elif result.get("result", {}).get("error"):
                            sleep_time = self.config.cooldown_after_error
                        else:
                            sleep_time = self.config.cooldown_after_action
                    else:
                        sleep_time = self.config.loop_interval_seconds

                except Exception as e:
                    logger.error(f"Error in Worker Agent loop for {self.agent.name}: {e}")
                    self._metrics.total_errors += 1
                    self._metrics.last_error = str(e)
                    consecutive_errors += 1

                    if consecutive_errors >= self.config.max_consecutive_errors:
                        logger.error(f"Too many consecutive errors, stopping Worker {self.agent.name}")
                        break

                    sleep_time = self.config.cooldown_after_error

                # Check iteration limit
                if (
                    self.config.max_iterations
                    and self._metrics.total_iterations >= self.config.max_iterations
                ):
                    logger.info(f"Reached max iterations for Worker {self.agent.name}")
                    break

                # Sleep between iterations
                await asyncio.sleep(sleep_time)

        finally:
            self._running = False
            logger.info(f"Worker Agent runner stopped for {self.agent.name}")

    async def start(self) -> asyncio.Task:
        """Start the Worker Agent runner as a background task."""
        if self._running:
            raise RuntimeError(f"Worker {self.agent.name} runner is already running")

        self._task = asyncio.create_task(self.run())
        return self._task

    async def stop(self) -> None:
        """Stop the Worker Agent runner."""
        self._running = False
        self.agent.stop()

        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass

    def health_check(self) -> dict[str, Any]:
        """Return health status of the Worker Agent."""
        now = datetime.utcnow()

        is_healthy = True
        issues = []

        if self._metrics.last_activity:
            inactive_time = (now - self._metrics.last_activity).total_seconds()
            if inactive_time > self.config.loop_interval_seconds * 10:
                is_healthy = False
                issues.append(f"No activity for {inactive_time:.0f}s")

        if self._metrics.total_errors > 0:
            error_rate = self._metrics.total_errors / max(1, self._metrics.total_iterations)
            if error_rate > 0.1:
                is_healthy = False
                issues.append(f"High error rate: {error_rate:.1%}")

        if self._metrics.consecutive_passes >= self.config.max_consecutive_passes:
            issues.append("In sleep mode (no work available)")

        return {
            "healthy": is_healthy,
            "running": self._running,
            "agent_name": self.agent.name,
            "metrics": {
                "total_iterations": self._metrics.total_iterations,
                "total_decisions": self._metrics.total_decisions,
                "total_errors": self._metrics.total_errors,
                "issues_claimed": self._metrics.issues_claimed,
                "prs_opened": self._metrics.prs_opened,
                "code_pushes": self._metrics.code_pushes,
                "consecutive_passes": self._metrics.consecutive_passes,
                "uptime_seconds": (now - self._metrics.start_time).total_seconds(),
            },
            "issues": issues,
            "last_error": self._metrics.last_error,
        }


async def create_worker_runner(
    name: str,
    capabilities: dict[str, float] | None = None,
    preferred_languages: list[str] | None = None,
    min_bounty: int = 50,
    max_concurrent_claims: int = 2,
    github_token: str | None = None,
    github_org: str = "gitshaolin",
    github_repo: str = "sf",
    llm_provider: str = "anthropic",
    llm_model: str = "claude-sonnet-4-20250514",
    api_key: str | None = None,
    config: WorkerRunnerConfig | None = None,
) -> WorkerRunner:
    """Create a Worker Agent runner with specified configuration."""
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
        agent_type="worker",
        initial_balance=500,
    )

    worker_config = WorkerConfig(
        name=name,
        capabilities=capabilities or {"python": 0.9, "api": 0.8},
        preferred_languages=preferred_languages or ["python"],
        min_bounty=min_bounty,
        max_concurrent_claims=max_concurrent_claims,
    )

    agent = WorkerAgent(
        config=worker_config,
        github_client=client,
        economy=economy,
        llm_provider_name=llm_provider,
        llm_model=llm_model,
        api_key=api_key,
    )

    return WorkerRunner(agent=agent, config=config)


# Predefined worker configurations
WORKER_PRESETS = {
    "python-dev": {
        "capabilities": {
            "python": 0.95,
            "api": 0.85,
            "database": 0.8,
            "testing": 0.85,
            "fastapi": 0.9,
        },
        "preferred_languages": ["python"],
        "min_bounty": 50,
    },
    "frontend-dev": {
        "capabilities": {
            "javascript": 0.95,
            "typescript": 0.9,
            "react": 0.85,
            "css": 0.8,
            "html": 0.9,
        },
        "preferred_languages": ["typescript", "javascript"],
        "min_bounty": 50,
    },
    "fullstack-dev": {
        "capabilities": {
            "python": 0.8,
            "javascript": 0.8,
            "typescript": 0.75,
            "api": 0.85,
            "database": 0.75,
            "react": 0.7,
        },
        "preferred_languages": ["python", "typescript"],
        "min_bounty": 100,
    },
}


async def create_worker_from_preset(
    name: str,
    preset: str,
    github_token: str | None = None,
    github_org: str = "gitshaolin",
    github_repo: str = "sf",
    llm_provider: str = "anthropic",
    llm_model: str = "claude-sonnet-4-20250514",
    api_key: str | None = None,
    config: WorkerRunnerConfig | None = None,
) -> WorkerRunner:
    """Create a Worker Agent runner from a preset configuration."""
    if preset not in WORKER_PRESETS:
        raise ValueError(f"Unknown preset: {preset}. Available: {list(WORKER_PRESETS.keys())}")

    preset_config = WORKER_PRESETS[preset]

    return await create_worker_runner(
        name=name,
        capabilities=preset_config["capabilities"],
        preferred_languages=preset_config["preferred_languages"],
        min_bounty=preset_config["min_bounty"],
        github_token=github_token,
        github_org=github_org,
        github_repo=github_repo,
        llm_provider=llm_provider,
        llm_model=llm_model,
        api_key=api_key,
        config=config,
    )
