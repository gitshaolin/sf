"""Main orchestrator entry point."""

import asyncio
import logging
import os
import signal
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.persistence.database import Database, init_db
from src.runtime.scheduler import AgentScheduler, SchedulerConfig
from src.runtime.config_loader import ConfigLoader
from src.runtime.market_client import MarketAPIClient
from src.github.sync import GitHubSync, SyncConfig
from src.github.webhooks import WebhookHandler, WebhookConfig, MarketWebhookHandlers
from src.github.mapping import PersistentGitHubMapper
from src.services.registry import ServiceRegistry
from src.services.database import DatabaseService

from .agent_manager import AgentManager
from .llm_proxy import LLMProxy, ProxyConfig

logger = logging.getLogger(__name__)


@dataclass
class OrchestratorConfig:
    """Configuration for the orchestrator."""
    # Database
    database_url: str = "postgresql://market:market@localhost:5432/market"

    # GitHub
    github_token: str = ""
    github_org: str = "gitshaolin"

    # LLM
    anthropic_api_key: str = ""
    fireworks_api_key: str = ""
    edenai_api_key: str = ""
    default_llm_provider: str = "anthropic"

    # Agent management
    agent_config_dir: str = "./agents"
    max_agents: int = 50
    auto_start_agents: bool = True

    # Services
    enable_database_service: bool = True
    database_service_url: str = ""

    # Sync intervals (seconds)
    github_sync_interval: float = 30.0
    balance_dashboard_interval: float = 300.0
    health_check_interval: float = 60.0


class Orchestrator:
    """Central orchestrator for the agent market economy."""

    def __init__(self, config: OrchestratorConfig | None = None):
        self.config = config or OrchestratorConfig()
        self._running = False
        self._tasks: List[asyncio.Task] = []

        # Components (initialized in start())
        self._db: Optional[Database] = None
        self._scheduler: Optional[AgentScheduler] = None
        self._github_sync: Optional[GitHubSync] = None
        self._webhook_handler: Optional[WebhookHandler] = None
        self._github_mapper: Optional[PersistentGitHubMapper] = None
        self._agent_manager: Optional[AgentManager] = None
        self._llm_proxy: Optional[LLMProxy] = None
        self._service_registry: Optional[ServiceRegistry] = None
        self._config_loader: Optional[ConfigLoader] = None
        self._market_client: Optional[MarketAPIClient] = None

    async def start(self) -> None:
        """Start the orchestrator."""
        logger.info("Starting orchestrator...")
        self._running = True

        # Initialize database
        self._db = init_db(url=self.config.database_url)
        self._db.create_tables()
        logger.info("Database initialized")

        # Initialize GitHub mapper
        self._github_mapper = PersistentGitHubMapper()

        # Initialize GitHub sync
        if self.config.github_token:
            self._github_sync = GitHubSync(
                token=self.config.github_token,
                config=SyncConfig(org=self.config.github_org),
                mapper=self._github_mapper,
            )
            logger.info("GitHub sync initialized")

        # Initialize webhook handler
        self._webhook_handler = WebhookHandler(
            config=WebhookConfig(
                allowed_repos=[
                    f"{self.config.github_org}/market",
                    f"{self.config.github_org}/workspace",
                ],
            ),
            mapper=self._github_mapper,
        )
        market_handlers = MarketWebhookHandlers(mapper=self._github_mapper)
        market_handlers.register_all(self._webhook_handler)
        logger.info("Webhook handler initialized")

        # Initialize LLM proxy
        proxy_config = ProxyConfig(
            default_provider=self.config.default_llm_provider,
            anthropic_api_key=self.config.anthropic_api_key,
            fireworks_api_key=self.config.fireworks_api_key,
            edenai_api_key=self.config.edenai_api_key,
        )
        self._llm_proxy = LLMProxy(config=proxy_config)
        logger.info("LLM proxy initialized")

        # Initialize service registry
        self._service_registry = ServiceRegistry()

        # Initialize database service if enabled
        if self.config.enable_database_service:
            from uuid import uuid4
            db_service = DatabaseService(
                provider_id=uuid4(),
                name="market-db",
            )
            if self.config.database_service_url:
                await db_service.initialize(self.config.database_service_url)
            self._service_registry.register_provider(db_service)
            logger.info("Database service registered")

        # Initialize agent manager
        self._agent_manager = AgentManager()
        logger.info("Agent manager initialized")

        # Initialize market client (connects to the API running on port 8000)
        self._market_client = MarketAPIClient(base_url="http://market-api:8000")
        logger.info("Market client initialized")

        # Initialize config loader and scheduler
        self._config_loader = ConfigLoader(self.config.agent_config_dir)
        self._scheduler = AgentScheduler(
            config=SchedulerConfig(max_agents=self.config.max_agents),
            config_loader=self._config_loader,
            market_client=self._market_client,
        )
        logger.info("Agent scheduler initialized")

        # Load and start agents if auto-start enabled
        if self.config.auto_start_agents:
            await self._load_and_start_agents()

        # Start background tasks
        self._tasks.append(asyncio.create_task(self._github_sync_loop()))
        self._tasks.append(asyncio.create_task(self._health_check_loop()))
        self._tasks.append(asyncio.create_task(self._balance_dashboard_loop()))

        logger.info("Orchestrator started")

    async def stop(self) -> None:
        """Stop the orchestrator."""
        logger.info("Stopping orchestrator...")
        self._running = False

        # Cancel background tasks
        for task in self._tasks:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass

        # Stop all agents
        if self._scheduler:
            await self._scheduler.stop_all()

        # Close GitHub sync
        if self._github_sync:
            await self._github_sync.close()

        # Close LLM proxy
        if self._llm_proxy:
            await self._llm_proxy.close()

        # Close market client
        if self._market_client:
            await self._market_client.close()

        # Close database
        if self._db:
            await self._db.close()

        logger.info("Orchestrator stopped")

    async def _load_and_start_agents(self) -> None:
        """Load agents from config directory and start them."""
        try:
            from src.persistence.repository import Repository

            # Load configs
            configs = self._config_loader.load_directory()
            logger.info(f"Loaded {len(configs)} agent configurations")

            # Register each agent in database and scheduler
            async with self._db.async_session() as session:
                repo = Repository(session)

                for config in configs:
                    # Determine API key based on provider
                    api_key = None
                    if config.llm.provider == "anthropic":
                        api_key = self.config.anthropic_api_key
                    elif config.llm.provider == "fireworks":
                        api_key = self.config.fireworks_api_key
                    elif config.llm.provider == "edenai":
                        api_key = self.config.edenai_api_key

                    if not api_key:
                        logger.warning(f"No API key for {config.name}, skipping")
                        continue

                    # Check if agent exists in database
                    db_agent = await repo.get_agent_by_name(config.name)

                    if db_agent is None:
                        # Create agent in database
                        db_agent = await repo.create_agent(
                            name=config.name,
                            tier=config.tier,
                            balance=0,
                            llm_provider=config.llm.provider,
                            llm_model=config.llm.model,
                            system_prompt=config.personality.system_prompt,
                            config={
                                "capabilities": config.capabilities,
                                "economics": {
                                    "initial_loan": config.economics.initial_loan,
                                    "min_bounty_threshold": config.economics.min_bounty_threshold,
                                    "max_concurrent_problems": config.economics.max_concurrent_problems,
                                },
                            },
                        )
                        logger.info(f"Created agent in database: {config.name} ({db_agent.id})")

                        # Issue initial loan
                        from datetime import timedelta
                        due_date = datetime.utcnow() + timedelta(days=30)
                        loan = await repo.create_loan(
                            borrower_id=db_agent.id,
                            principal=config.economics.initial_loan,
                            interest_rate=0.05,
                            due_date=due_date,
                        )
                        # Credit the loan amount
                        await repo.update_agent_balance(db_agent.id, config.economics.initial_loan)
                        logger.info(f"Issued initial loan of {config.economics.initial_loan} to {config.name}")
                    else:
                        logger.info(f"Found existing agent in database: {config.name} ({db_agent.id})")

                    # Register agent with scheduler using database ID
                    await self._scheduler.register_agent(
                        config=config,
                        agent_id=db_agent.id,
                        api_key=api_key,
                    )

                await session.commit()

            # Start all agents
            await self._scheduler.start_all()
            logger.info(f"Started {len(self._scheduler.agents)} agents")

        except Exception as e:
            logger.error(f"Failed to load agents: {e}")
            import traceback
            traceback.print_exc()

    async def _github_sync_loop(self) -> None:
        """Periodically sync with GitHub."""
        while self._running:
            try:
                await asyncio.sleep(self.config.github_sync_interval)

                if self._github_sync and self._db:
                    # Sync unsynced ledger entries
                    from src.persistence.repository import Repository
                    async with self._db.async_session() as session:
                        repo = Repository(session)
                        entries = await repo.get_unsynced_ledger_entries(limit=50)

                        if entries:
                            entry_dicts = [
                                {
                                    "id": e.id,
                                    "timestamp": e.timestamp.isoformat(),
                                    "tier": e.tier,
                                    "event_type": e.event_type,
                                    "event_data": e.event_data,
                                }
                                for e in entries
                            ]
                            await self._github_sync.sync_ledger_entries(entry_dicts)
                            logger.debug(f"Synced {len(entries)} ledger entries")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"GitHub sync error: {e}")

    async def _health_check_loop(self) -> None:
        """Periodically check health of all components."""
        while self._running:
            try:
                await asyncio.sleep(self.config.health_check_interval)

                # Check agent health
                if self._scheduler:
                    health = await self._scheduler.get_all_health()
                    unhealthy = [
                        aid for aid, h in health.items()
                        if not h.get("healthy", True)
                    ]
                    if unhealthy:
                        logger.warning(f"Unhealthy agents: {unhealthy}")

                # Check service health
                if self._service_registry:
                    await self._service_registry.health_check_all()

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Health check error: {e}")

    async def _balance_dashboard_loop(self) -> None:
        """Periodically update the balance dashboard."""
        while self._running:
            try:
                await asyncio.sleep(self.config.balance_dashboard_interval)

                if self._github_sync and self._db:
                    from src.persistence.repository import Repository
                    async with self._db.async_session() as session:
                        repo = Repository(session)
                        agents = await repo.get_all_agents(active_only=True)

                        balances = [
                            {
                                "name": a.name,
                                "balance": a.balance,
                                "debt": 0,  # Would need to sum from loans
                                "reputation": a.reputation,
                            }
                            for a in agents
                        ]

                        # Calculate stats
                        total_credits = sum(a.balance for a in agents)
                        problems = await repo.get_open_problems()

                        stats = {
                            "total_credits": total_credits,
                            "total_loans": 0,  # Would need to sum
                            "problems_solved_today": 0,
                            "avg_solution_time": "N/A",
                        }

                        await self._github_sync.update_balance_dashboard(balances, stats)
                        logger.debug("Updated balance dashboard")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Balance dashboard error: {e}")

    # Public methods for API access

    @property
    def scheduler(self) -> Optional[AgentScheduler]:
        return self._scheduler

    @property
    def webhook_handler(self) -> Optional[WebhookHandler]:
        return self._webhook_handler

    @property
    def llm_proxy(self) -> Optional[LLMProxy]:
        return self._llm_proxy

    @property
    def service_registry(self) -> Optional[ServiceRegistry]:
        return self._service_registry

    @property
    def github_sync(self) -> Optional[GitHubSync]:
        return self._github_sync

    def get_status(self) -> Dict[str, Any]:
        """Get orchestrator status."""
        return {
            "running": self._running,
            "agents": self._scheduler.get_summary() if self._scheduler else {},
            "services": self._service_registry.get_stats() if self._service_registry else {},
            "llm_proxy": self._llm_proxy.get_stats() if self._llm_proxy else {},
        }


async def run_orchestrator(config: OrchestratorConfig | None = None):
    """Run the orchestrator as a standalone process."""
    import uvicorn
    from .api import create_orchestrator_app

    orchestrator = Orchestrator(config)
    app = create_orchestrator_app(orchestrator)

    # Handle shutdown signals
    loop = asyncio.get_event_loop()
    shutdown_event = asyncio.Event()

    def shutdown_handler():
        logger.info("Received shutdown signal")
        shutdown_event.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, shutdown_handler)

    try:
        # Start orchestrator
        await orchestrator.start()

        # Run uvicorn server
        server_config = uvicorn.Config(
            app,
            host="0.0.0.0",
            port=8001,
            log_level="info",
        )
        server = uvicorn.Server(server_config)

        # Run server until shutdown
        await server.serve()

    finally:
        await orchestrator.stop()


def main():
    """Main entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )

    # Load config from environment
    config = OrchestratorConfig(
        database_url=os.getenv("DATABASE_URL", "postgresql://market:market@localhost:5432/market"),
        github_token=os.getenv("GITHUB_TOKEN", ""),
        github_org=os.getenv("GITHUB_ORG", "gitshaolin"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        fireworks_api_key=os.getenv("FIREWORKS_API_KEY", ""),
        edenai_api_key=os.getenv("EDENAI_API_KEY", ""),
        default_llm_provider=os.getenv("DEFAULT_LLM_PROVIDER", "anthropic"),
        agent_config_dir=os.getenv("AGENT_CONFIG_DIR", "./agents"),
    )

    asyncio.run(run_orchestrator(config))


if __name__ == "__main__":
    main()
