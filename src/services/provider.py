"""Base service provider agent."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4


class ServiceType(str, Enum):
    DATABASE = "database"
    API = "api"
    COMPUTE = "compute"
    STORAGE = "storage"
    CACHE = "cache"


@dataclass
class ServiceOffer:
    """An offer to provide a service."""
    service_id: UUID
    provider_id: UUID
    service_type: ServiceType
    name: str
    description: str
    cost_per_request: float
    cost_per_minute: float = 0.0
    capabilities: List[str] = field(default_factory=list)
    limits: Dict[str, Any] = field(default_factory=dict)
    available: bool = True
    created_at: datetime = field(default_factory=datetime.utcnow)


@dataclass
class ServiceSession:
    """An active session with a service."""
    id: UUID = field(default_factory=uuid4)
    service_id: UUID = field(default_factory=uuid4)
    client_id: UUID = field(default_factory=uuid4)
    started_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None
    requests_made: int = 0
    total_cost: float = 0.0
    active: bool = True


class ServiceProvider(ABC):
    """Base class for service provider agents."""

    def __init__(
        self,
        provider_id: UUID,
        name: str,
        service_type: ServiceType,
    ):
        self.provider_id = provider_id
        self.name = name
        self.service_type = service_type
        self._services: Dict[UUID, ServiceOffer] = {}
        self._sessions: Dict[UUID, ServiceSession] = {}
        self._balance: int = 0

    @property
    def balance(self) -> int:
        """Get provider's credit balance."""
        return self._balance

    def register_service(
        self,
        name: str,
        description: str,
        cost_per_request: float,
        cost_per_minute: float = 0.0,
        capabilities: List[str] | None = None,
        limits: Dict[str, Any] | None = None,
    ) -> ServiceOffer:
        """Register a new service offering."""
        service = ServiceOffer(
            service_id=uuid4(),
            provider_id=self.provider_id,
            service_type=self.service_type,
            name=name,
            description=description,
            cost_per_request=cost_per_request,
            cost_per_minute=cost_per_minute,
            capabilities=capabilities or [],
            limits=limits or {},
        )
        self._services[service.service_id] = service
        return service

    def get_services(self) -> List[ServiceOffer]:
        """Get all service offerings."""
        return list(self._services.values())

    def get_service(self, service_id: UUID) -> Optional[ServiceOffer]:
        """Get a specific service."""
        return self._services.get(service_id)

    async def create_session(
        self,
        service_id: UUID,
        client_id: UUID,
        duration_minutes: int = 60,
    ) -> Optional[ServiceSession]:
        """Create a new session for a client."""
        service = self._services.get(service_id)
        if service is None or not service.available:
            return None

        from datetime import timedelta
        session = ServiceSession(
            service_id=service_id,
            client_id=client_id,
            expires_at=datetime.utcnow() + timedelta(minutes=duration_minutes),
        )
        self._sessions[session.id] = session
        return session

    async def end_session(self, session_id: UUID) -> Optional[ServiceSession]:
        """End a session and calculate final cost."""
        session = self._sessions.get(session_id)
        if session is None:
            return None

        session.active = False
        service = self._services.get(session.service_id)

        if service and service.cost_per_minute > 0:
            duration = (datetime.utcnow() - session.started_at).total_seconds() / 60
            session.total_cost += duration * service.cost_per_minute

        return session

    @abstractmethod
    async def handle_request(
        self,
        session_id: UUID,
        request_type: str,
        request_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Handle a service request."""
        pass

    async def charge_request(
        self,
        session_id: UUID,
    ) -> float:
        """Charge for a request and return the cost."""
        session = self._sessions.get(session_id)
        if session is None or not session.active:
            return 0.0

        service = self._services.get(session.service_id)
        if service is None:
            return 0.0

        cost = service.cost_per_request
        session.requests_made += 1
        session.total_cost += cost
        self._balance += int(cost)

        return cost

    def get_session(self, session_id: UUID) -> Optional[ServiceSession]:
        """Get session info."""
        return self._sessions.get(session_id)

    def get_active_sessions(self) -> List[ServiceSession]:
        """Get all active sessions."""
        return [s for s in self._sessions.values() if s.active]

    def cleanup_expired_sessions(self) -> int:
        """Clean up expired sessions."""
        now = datetime.utcnow()
        expired = [
            sid for sid, s in self._sessions.items()
            if s.active and s.expires_at and s.expires_at < now
        ]
        for sid in expired:
            self._sessions[sid].active = False
        return len(expired)
