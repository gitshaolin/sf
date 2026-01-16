"""Service proxy for controlled access to databases and APIs."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)


@dataclass
class ServiceCredentials:
    """Temporary credentials for accessing a service."""
    service_id: UUID
    agent_id: UUID
    credentials: Dict[str, str]  # e.g., {"host": "...", "user": "...", "password": "..."}
    access_type: str  # read, read-write, admin
    expires_at: datetime
    max_queries: int = 100
    queries_used: int = 0

    @property
    def is_valid(self) -> bool:
        """Check if credentials are still valid."""
        return (
            datetime.utcnow() < self.expires_at
            and self.queries_used < self.max_queries
        )


@dataclass
class ServiceRequest:
    """Request to access a service."""
    id: UUID = field(default_factory=uuid4)
    agent_id: UUID = field(default_factory=uuid4)
    service_type: str = ""  # database, api, cache
    service_name: str = ""
    access_type: str = "read"
    duration_minutes: int = 30
    max_queries: int = 100


@dataclass
class ServiceUsage:
    """Record of service usage."""
    credentials_id: UUID
    agent_id: UUID
    service_id: UUID
    query_type: str
    query_preview: str  # First 100 chars of query for audit
    timestamp: datetime
    duration_ms: float
    cost_credits: float


@dataclass
class ServiceDefinition:
    """Definition of an available service."""
    id: UUID
    provider_agent_id: UUID
    service_type: str
    name: str
    cost_per_query: float
    cost_per_minute: float = 0.0
    max_concurrent_users: int = 10
    config: Dict[str, Any] = field(default_factory=dict)
    current_users: int = 0


class ServiceProxy:
    """Manages access to services like databases and APIs."""

    def __init__(self):
        self._services: Dict[UUID, ServiceDefinition] = {}
        self._credentials: Dict[UUID, ServiceCredentials] = {}
        self._usage: List[ServiceUsage] = []
        self._credential_factory: Dict[str, Callable] = {}

    def register_service(
        self,
        provider_agent_id: UUID,
        service_type: str,
        name: str,
        cost_per_query: float,
        cost_per_minute: float = 0.0,
        max_concurrent_users: int = 10,
        config: Dict[str, Any] = None,
    ) -> ServiceDefinition:
        """Register a new service."""
        service = ServiceDefinition(
            id=uuid4(),
            provider_agent_id=provider_agent_id,
            service_type=service_type,
            name=name,
            cost_per_query=cost_per_query,
            cost_per_minute=cost_per_minute,
            max_concurrent_users=max_concurrent_users,
            config=config or {},
        )
        self._services[service.id] = service
        logger.info(f"Registered service: {name} ({service_type})")
        return service

    def get_service(self, service_id: UUID) -> Optional[ServiceDefinition]:
        """Get a service by ID."""
        return self._services.get(service_id)

    def get_services_by_type(self, service_type: str) -> List[ServiceDefinition]:
        """Get all services of a type."""
        return [s for s in self._services.values() if s.service_type == service_type]

    def get_available_services(self) -> List[ServiceDefinition]:
        """Get all services with available capacity."""
        return [
            s for s in self._services.values()
            if s.current_users < s.max_concurrent_users
        ]

    async def request_access(
        self,
        request: ServiceRequest,
    ) -> Optional[ServiceCredentials]:
        """Request access to a service."""
        # Find a matching service
        services = self.get_services_by_type(request.service_type)
        if request.service_name:
            services = [s for s in services if s.name == request.service_name]

        # Find one with capacity
        service = None
        for s in services:
            if s.current_users < s.max_concurrent_users:
                service = s
                break

        if service is None:
            logger.warning(f"No available service for: {request.service_type}")
            return None

        # Generate credentials
        credentials = await self._generate_credentials(
            service=service,
            agent_id=request.agent_id,
            access_type=request.access_type,
            duration_minutes=request.duration_minutes,
            max_queries=request.max_queries,
        )

        # Update service user count
        service.current_users += 1

        return credentials

    async def _generate_credentials(
        self,
        service: ServiceDefinition,
        agent_id: UUID,
        access_type: str,
        duration_minutes: int,
        max_queries: int,
    ) -> ServiceCredentials:
        """Generate credentials for a service."""
        # Use registered factory if available
        factory = self._credential_factory.get(service.service_type)

        if factory:
            creds = await factory(
                service=service,
                agent_id=agent_id,
                access_type=access_type,
            )
        else:
            # Default: return service config with limited access
            creds = {
                "service_id": str(service.id),
                "endpoint": service.config.get("endpoint", ""),
                "token": f"temp-{uuid4().hex[:16]}",
                "access_type": access_type,
            }

        credentials = ServiceCredentials(
            service_id=service.id,
            agent_id=agent_id,
            credentials=creds,
            access_type=access_type,
            expires_at=datetime.utcnow() + timedelta(minutes=duration_minutes),
            max_queries=max_queries,
        )

        self._credentials[credentials.service_id] = credentials
        return credentials

    def register_credential_factory(
        self,
        service_type: str,
        factory: Callable,
    ) -> None:
        """Register a credential factory for a service type."""
        self._credential_factory[service_type] = factory

    def validate_credentials(
        self,
        credentials_id: UUID,
        agent_id: UUID,
    ) -> bool:
        """Validate that credentials are valid for an agent."""
        creds = self._credentials.get(credentials_id)
        if creds is None:
            return False

        return creds.agent_id == agent_id and creds.is_valid

    def record_usage(
        self,
        credentials_id: UUID,
        query_type: str,
        query_preview: str,
        duration_ms: float,
    ) -> Optional[ServiceUsage]:
        """Record service usage and increment counter."""
        creds = self._credentials.get(credentials_id)
        if creds is None or not creds.is_valid:
            return None

        service = self._services.get(creds.service_id)
        if service is None:
            return None

        # Increment usage
        creds.queries_used += 1

        # Calculate cost
        cost = service.cost_per_query

        usage = ServiceUsage(
            credentials_id=credentials_id,
            agent_id=creds.agent_id,
            service_id=creds.service_id,
            query_type=query_type,
            query_preview=query_preview[:100],
            timestamp=datetime.utcnow(),
            duration_ms=duration_ms,
            cost_credits=cost,
        )

        self._usage.append(usage)
        return usage

    async def revoke_access(self, credentials_id: UUID) -> bool:
        """Revoke access credentials."""
        creds = self._credentials.get(credentials_id)
        if creds is None:
            return False

        # Update service user count
        service = self._services.get(creds.service_id)
        if service:
            service.current_users = max(0, service.current_users - 1)

        # Remove credentials
        del self._credentials[credentials_id]
        return True

    def get_agent_usage(
        self,
        agent_id: UUID,
        since: datetime | None = None,
    ) -> List[ServiceUsage]:
        """Get usage records for an agent."""
        usage = [u for u in self._usage if u.agent_id == agent_id]
        if since:
            usage = [u for u in usage if u.timestamp >= since]
        return usage

    def get_agent_cost(self, agent_id: UUID) -> float:
        """Get total service cost for an agent."""
        return sum(u.cost_credits for u in self.get_agent_usage(agent_id))

    async def cleanup_expired(self) -> int:
        """Clean up expired credentials."""
        now = datetime.utcnow()
        expired = [
            cid for cid, creds in self._credentials.items()
            if creds.expires_at < now
        ]

        for cid in expired:
            await self.revoke_access(cid)

        return len(expired)


# Database-specific proxy

class DatabaseProxy(ServiceProxy):
    """Specialized proxy for database access."""

    def __init__(self):
        super().__init__()
        self.register_credential_factory("database", self._create_db_credentials)
        self.register_credential_factory("postgres", self._create_db_credentials)
        self.register_credential_factory("mysql", self._create_db_credentials)

    async def _create_db_credentials(
        self,
        service: ServiceDefinition,
        agent_id: UUID,
        access_type: str,
    ) -> Dict[str, str]:
        """Create database credentials with appropriate permissions."""
        # In a real implementation, this would create a temporary DB user
        # with limited permissions

        base_config = service.config
        temp_user = f"agent_{agent_id.hex[:8]}"
        temp_pass = uuid4().hex

        return {
            "host": base_config.get("host", "localhost"),
            "port": str(base_config.get("port", 5432)),
            "database": base_config.get("database", "market"),
            "user": temp_user,
            "password": temp_pass,
            "ssl_mode": base_config.get("ssl_mode", "require"),
            "access_type": access_type,
        }

    def get_connection_string(
        self,
        credentials: ServiceCredentials,
        dialect: str = "postgresql",
    ) -> str:
        """Generate a connection string from credentials."""
        creds = credentials.credentials
        return (
            f"{dialect}://{creds['user']}:{creds['password']}"
            f"@{creds['host']}:{creds['port']}/{creds['database']}"
        )
