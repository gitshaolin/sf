"""Repo-Centric Orchestrator - GitHub is the source of truth.

This orchestrator runs Owner and Worker agents that interact
through GitHub issues and PRs. No database required - all state
is stored in GitHub repository files.
"""

import asyncio
import logging
import os
import signal
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from src.github.client import GitHubClient, GitHubConfig
from src.github.economy import GitHubEconomy
from src.runtime.owner_runner import OwnerRunner, OwnerRunnerConfig, create_owner_runner
from src.runtime.worker_runner import (
    WorkerRunner,
    WorkerRunnerConfig,
    create_worker_runner,
    create_worker_from_preset,
)

logger = logging.getLogger(__name__)


@dataclass
class RepoOrchestratorConfig:
    """Configuration for the repo-centric orchestrator."""
    # GitHub
    github_token: str = ""
    github_org: str = "gitshaolin"
    github_repo: str = "sf"

    # LLM
    anthropic_api_key: str = ""
    fireworks_api_key: str = ""
    default_llm_provider: str = "anthropic"
    default_llm_model: str = "claude-sonnet-4-20250514"

    # Owner agent
    owner_name: str = "owner-sf"
    enable_owner: bool = True

    # Worker agents
    worker_configs: list[dict] = field(default_factory=list)
    enable_workers: bool = True

    # Intervals (seconds)
    status_interval: float = 300.0
    health_check_interval: float = 60.0


class RepoOrchestrator:
    """Orchestrator for repo-centric agent economy.

    Runs Owner and Worker agents that collaborate through GitHub.
    All economic state is stored in GitHub repository files.
    """

    def __init__(self, config: RepoOrchestratorConfig | None = None):
        self.config = config or RepoOrchestratorConfig()
        self._running = False

        # Agents
        self._owner_runner: OwnerRunner | None = None
        self._worker_runners: dict[str, WorkerRunner] = {}

        # Shared resources
        self._github_client: GitHubClient | None = None
        self._economy: GitHubEconomy | None = None

        # Background tasks
        self._tasks: list[asyncio.Task] = []

    async def start(self) -> None:
        """Start the orchestrator and all agents."""
        logger.info("Starting repo-centric orchestrator...")
        self._running = True

        # Initialize GitHub client
        if not self.config.github_token:
            raise ValueError("GitHub token required")

        github_config = GitHubConfig(
            org=self.config.github_org,
            repo=self.config.github_repo,
        )
        self._github_client = GitHubClient(
            token=self.config.github_token,
            config=github_config,
        )
        logger.info(f"GitHub client initialized for {github_config.org}/{github_config.repo}")

        # Initialize economy manager
        self._economy = GitHubEconomy(self._github_client)
        logger.info("GitHub economy manager initialized")

        # Determine API key
        api_key = None
        if self.config.default_llm_provider == "anthropic":
            api_key = self.config.anthropic_api_key
        elif self.config.default_llm_provider == "fireworks":
            api_key = self.config.fireworks_api_key

        if not api_key:
            logger.warning(f"No API key for {self.config.default_llm_provider}")

        # Start Owner Agent
        if self.config.enable_owner and api_key:
            self._owner_runner = await create_owner_runner(
                name=self.config.owner_name,
                github_token=self.config.github_token,
                github_org=self.config.github_org,
                github_repo=self.config.github_repo,
                llm_provider=self.config.default_llm_provider,
                llm_model=self.config.default_llm_model,
                api_key=api_key,
            )
            await self._owner_runner.start()
            logger.info(f"Started Owner Agent: {self.config.owner_name}")

        # Start Worker Agents
        if self.config.enable_workers and api_key:
            for worker_config in self.config.worker_configs:
                name = worker_config.get("name")
                preset = worker_config.get("preset")

                if not name:
                    continue

                try:
                    if preset:
                        runner = await create_worker_from_preset(
                            name=name,
                            preset=preset,
                            github_token=self.config.github_token,
                            github_org=self.config.github_org,
                            github_repo=self.config.github_repo,
                            llm_provider=self.config.default_llm_provider,
                            llm_model=self.config.default_llm_model,
                            api_key=api_key,
                        )
                    else:
                        runner = await create_worker_runner(
                            name=name,
                            capabilities=worker_config.get("capabilities"),
                            preferred_languages=worker_config.get("preferred_languages"),
                            min_bounty=worker_config.get("min_bounty", 50),
                            max_concurrent_claims=worker_config.get("max_concurrent_claims", 2),
                            github_token=self.config.github_token,
                            github_org=self.config.github_org,
                            github_repo=self.config.github_repo,
                            llm_provider=self.config.default_llm_provider,
                            llm_model=self.config.default_llm_model,
                            api_key=api_key,
                        )

                    await runner.start()
                    self._worker_runners[name] = runner
                    logger.info(f"Started Worker Agent: {name}")

                except Exception as e:
                    logger.error(f"Failed to start worker {name}: {e}")

        # Start background tasks
        self._tasks.append(asyncio.create_task(self._status_loop()))
        self._tasks.append(asyncio.create_task(self._health_check_loop()))

        logger.info("Repo-centric orchestrator started")

    async def stop(self) -> None:
        """Stop the orchestrator and all agents."""
        logger.info("Stopping repo-centric orchestrator...")
        self._running = False

        # Cancel background tasks
        for task in self._tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Stop Owner Agent
        if self._owner_runner:
            await self._owner_runner.stop()
            logger.info("Stopped Owner Agent")

        # Stop Worker Agents
        for name, runner in self._worker_runners.items():
            await runner.stop()
            logger.info(f"Stopped Worker Agent: {name}")

        # Close GitHub client
        if self._github_client:
            await self._github_client.close()

        logger.info("Repo-centric orchestrator stopped")

    async def _status_loop(self) -> None:
        """Periodically log status."""
        while self._running:
            try:
                await asyncio.sleep(self.config.status_interval)
                status = self.get_status()
                logger.info(f"Orchestrator status: {status}")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Status loop error: {e}")

    async def _health_check_loop(self) -> None:
        """Periodically check health of agents."""
        while self._running:
            try:
                await asyncio.sleep(self.config.health_check_interval)

                # Check Owner health
                if self._owner_runner:
                    health = self._owner_runner.health_check()
                    if not health.get("healthy"):
                        logger.warning(f"Owner Agent unhealthy: {health.get('issues')}")

                # Check Worker health
                for name, runner in self._worker_runners.items():
                    health = runner.health_check()
                    if not health.get("healthy"):
                        logger.warning(f"Worker {name} unhealthy: {health.get('issues')}")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Health check error: {e}")

    def submit_human_request(self, request: str) -> bool:
        """Submit a human request to the Owner Agent."""
        if not self._owner_runner:
            logger.error("Owner Agent not running")
            return False

        self._owner_runner.submit_request(request)
        return True

    def get_status(self) -> dict[str, Any]:
        """Get orchestrator status."""
        owner_status = None
        if self._owner_runner:
            health = self._owner_runner.health_check()
            owner_status = {
                "running": health.get("running"),
                "healthy": health.get("healthy"),
                "metrics": health.get("metrics"),
            }

        worker_statuses = {}
        for name, runner in self._worker_runners.items():
            health = runner.health_check()
            worker_statuses[name] = {
                "running": health.get("running"),
                "healthy": health.get("healthy"),
                "metrics": health.get("metrics"),
            }

        return {
            "running": self._running,
            "github_repo": f"{self.config.github_org}/{self.config.github_repo}",
            "owner": owner_status,
            "workers": worker_statuses,
        }

    async def get_economy_status(self) -> dict[str, Any]:
        """Get current economy status from GitHub."""
        if not self._economy:
            return {}

        balances = await self._economy.get_balances()
        escrows = await self._economy.get_escrows()

        return {
            "agents": {
                name: {
                    "balance": b.balance,
                    "total_earned": b.total_earned,
                    "total_spent": b.total_spent,
                }
                for name, b in balances.items()
            },
            "active_escrows": len(escrows),
            "total_escrowed": sum(e.amount for e in escrows.values()),
        }


async def run_repo_orchestrator(config: RepoOrchestratorConfig | None = None):
    """Run the repo-centric orchestrator."""
    orchestrator = RepoOrchestrator(config)

    # Handle shutdown signals
    loop = asyncio.get_event_loop()
    shutdown_event = asyncio.Event()

    def shutdown_handler():
        logger.info("Received shutdown signal")
        shutdown_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, shutdown_handler)

    try:
        await orchestrator.start()

        # Wait for shutdown
        await shutdown_event.wait()

    finally:
        await orchestrator.stop()


def main():
    """Main entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    # Load config from environment
    config = RepoOrchestratorConfig(
        github_token=os.getenv("GITHUB_TOKEN", ""),
        github_org=os.getenv("GITHUB_ORG", "gitshaolin"),
        github_repo=os.getenv("GITHUB_REPO", "sf"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        fireworks_api_key=os.getenv("FIREWORKS_API_KEY", ""),
        default_llm_provider=os.getenv("DEFAULT_LLM_PROVIDER", "anthropic"),
        default_llm_model=os.getenv("DEFAULT_LLM_MODEL", "claude-sonnet-4-20250514"),
        owner_name=os.getenv("OWNER_NAME", "owner-sf"),
        worker_configs=[
            {"name": "worker-python", "preset": "python-dev"},
            {"name": "worker-frontend", "preset": "frontend-dev"},
        ],
    )

    asyncio.run(run_repo_orchestrator(config))


if __name__ == "__main__":
    main()
