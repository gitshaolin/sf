"""Agent scheduler for managing multiple agent runners."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

from .config_loader import AgentConfig, ConfigLoader
from .llm_agent import LLMAgent
from .agent_runner import AgentRunner, RunnerConfig

logger = logging.getLogger(__name__)


@dataclass
class ScheduledAgent:
    """A scheduled agent with its runner."""
    agent_id: UUID
    name: str
    config: AgentConfig
    agent: LLMAgent
    runner: AgentRunner
    task: Optional[asyncio.Task] = None
    started_at: Optional[datetime] = None
    stopped_at: Optional[datetime] = None
    restart_count: int = 0


@dataclass
class SchedulerConfig:
    """Configuration for the agent scheduler."""
    max_agents: int = 50
    auto_restart: bool = True
    restart_delay_seconds: float = 30.0
    health_check_interval: float = 60.0
    stagger_start_seconds: float = 2.0


class AgentScheduler:
    """Manages multiple LLM agent runners."""

    def __init__(
        self,
        config: SchedulerConfig | None = None,
        config_loader: ConfigLoader | None = None,
        market_client: Any = None,
    ):
        self.config = config or SchedulerConfig()
        self._config_loader = config_loader or ConfigLoader()
        self._market_client = market_client
        self._agents: Dict[UUID, ScheduledAgent] = {}
        self._running = False
        self._health_task: Optional[asyncio.Task] = None

    @property
    def agents(self) -> Dict[UUID, ScheduledAgent]:
        """Get all scheduled agents."""
        return self._agents

    @property
    def running(self) -> bool:
        """Check if scheduler is running."""
        return self._running

    def get_agent(self, agent_id: UUID) -> Optional[ScheduledAgent]:
        """Get a scheduled agent by ID."""
        return self._agents.get(agent_id)

    def get_agent_by_name(self, name: str) -> Optional[ScheduledAgent]:
        """Get a scheduled agent by name."""
        for agent in self._agents.values():
            if agent.name == name:
                return agent
        return None

    async def register_agent(
        self,
        config: AgentConfig,
        agent_id: UUID | None = None,
        api_key: str | None = None,
    ) -> ScheduledAgent:
        """Register a new agent with the scheduler."""
        if len(self._agents) >= self.config.max_agents:
            raise RuntimeError(f"Maximum number of agents ({self.config.max_agents}) reached")

        agent_id = agent_id or uuid4()

        # Create LLM agent
        llm_agent = LLMAgent(
            agent_id=agent_id,
            name=config.name,
            config=config,
            api_key=api_key,
        )

        # Create runner with market client
        runner_config = RunnerConfig(
            loop_interval_seconds=10.0,
            cooldown_after_pass=20.0,
        )
        runner = AgentRunner(
            agent=llm_agent,
            config=runner_config,
            market_client=self._market_client,
        )
        logger.info(f"Created runner for {config.name} with market_client={self._market_client is not None}")

        scheduled = ScheduledAgent(
            agent_id=agent_id,
            name=config.name,
            config=config,
            agent=llm_agent,
            runner=runner,
        )

        self._agents[agent_id] = scheduled
        logger.info(f"Registered agent: {config.name} ({agent_id})")

        return scheduled

    async def unregister_agent(self, agent_id: UUID) -> bool:
        """Unregister and stop an agent."""
        scheduled = self._agents.get(agent_id)
        if scheduled is None:
            return False

        # Stop the agent
        await self.stop_agent(agent_id)

        # Remove from registry
        del self._agents[agent_id]
        logger.info(f"Unregistered agent: {scheduled.name} ({agent_id})")

        return True

    async def start_agent(self, agent_id: UUID) -> bool:
        """Start a registered agent."""
        scheduled = self._agents.get(agent_id)
        if scheduled is None:
            return False

        if scheduled.runner.running:
            return True

        scheduled.task = await scheduled.runner.start()
        scheduled.started_at = datetime.utcnow()
        logger.info(f"Started agent: {scheduled.name}")

        return True

    async def stop_agent(self, agent_id: UUID) -> bool:
        """Stop a running agent."""
        scheduled = self._agents.get(agent_id)
        if scheduled is None:
            return False

        if not scheduled.runner.running:
            return True

        await scheduled.runner.stop()
        scheduled.stopped_at = datetime.utcnow()
        logger.info(f"Stopped agent: {scheduled.name}")

        return True

    async def restart_agent(self, agent_id: UUID) -> bool:
        """Restart an agent."""
        scheduled = self._agents.get(agent_id)
        if scheduled is None:
            return False

        await self.stop_agent(agent_id)
        await asyncio.sleep(1.0)
        await self.start_agent(agent_id)
        scheduled.restart_count += 1

        return True

    async def start_all(self) -> None:
        """Start all registered agents."""
        self._running = True

        for i, (agent_id, scheduled) in enumerate(self._agents.items()):
            if not scheduled.runner.running:
                await self.start_agent(agent_id)

                # Stagger starts to avoid overwhelming the LLM API
                if i < len(self._agents) - 1:
                    await asyncio.sleep(self.config.stagger_start_seconds)

        # Start health check task
        self._health_task = asyncio.create_task(self._health_check_loop())

        logger.info(f"Started {len(self._agents)} agents")

    async def stop_all(self) -> None:
        """Stop all running agents."""
        self._running = False

        if self._health_task:
            self._health_task.cancel()
            try:
                await self._health_task
            except asyncio.CancelledError:
                pass

        for agent_id in list(self._agents.keys()):
            await self.stop_agent(agent_id)

        logger.info("Stopped all agents")

    async def load_agents_from_configs(
        self,
        config_dir: str | None = None,
        api_key: str | None = None,
    ) -> List[ScheduledAgent]:
        """Load and register agents from config files."""
        configs = self._config_loader.load_directory(config_dir)
        agents = []

        for config in configs:
            try:
                scheduled = await self.register_agent(config, api_key=api_key)
                agents.append(scheduled)
            except Exception as e:
                logger.error(f"Failed to register agent {config.name}: {e}")

        return agents

    async def _health_check_loop(self) -> None:
        """Periodically check agent health and restart if needed."""
        while self._running:
            try:
                await asyncio.sleep(self.config.health_check_interval)

                for agent_id, scheduled in list(self._agents.items()):
                    if not scheduled.runner.running:
                        continue

                    health = await scheduled.runner.health_check()

                    if not health["healthy"] and self.config.auto_restart:
                        logger.warning(
                            f"Agent {scheduled.name} unhealthy: {health['issues']}"
                        )
                        await asyncio.sleep(self.config.restart_delay_seconds)
                        await self.restart_agent(agent_id)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Error in health check loop: {e}")

    async def get_all_health(self) -> Dict[str, Dict[str, Any]]:
        """Get health status of all agents."""
        health = {}
        for agent_id, scheduled in self._agents.items():
            health[str(agent_id)] = await scheduled.runner.health_check()
        return health

    async def get_all_metrics(self) -> Dict[str, Dict[str, Any]]:
        """Get metrics for all agents."""
        metrics = {}
        for agent_id, scheduled in self._agents.items():
            runner_metrics = scheduled.runner.metrics
            metrics[str(agent_id)] = {
                "name": scheduled.name,
                "total_iterations": runner_metrics.total_iterations,
                "total_decisions": runner_metrics.total_decisions,
                "total_errors": runner_metrics.total_errors,
                "problems_claimed": runner_metrics.problems_claimed,
                "solutions_submitted": runner_metrics.solutions_submitted,
                "restart_count": scheduled.restart_count,
            }
        return metrics

    def get_summary(self) -> Dict[str, Any]:
        """Get scheduler summary."""
        running_count = sum(
            1 for s in self._agents.values() if s.runner.running
        )
        return {
            "total_agents": len(self._agents),
            "running_agents": running_count,
            "stopped_agents": len(self._agents) - running_count,
            "max_agents": self.config.max_agents,
            "scheduler_running": self._running,
        }
