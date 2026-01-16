"""Service registry for discovery and routing."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID

from .provider import ServiceOffer, ServiceProvider, ServiceSession, ServiceType


@dataclass
class ServiceRegistration:
    """A registered service in the registry."""
    offer: ServiceOffer
    provider: ServiceProvider
    registered_at: datetime = field(default_factory=datetime.utcnow)
    last_health_check: Optional[datetime] = None
    healthy: bool = True
    request_count: int = 0
    total_revenue: float = 0.0


class ServiceRegistry:
    """Central registry for service discovery."""

    def __init__(self):
        self._registrations: Dict[UUID, ServiceRegistration] = {}
        self._by_type: Dict[ServiceType, List[UUID]] = {}
        self._providers: Dict[UUID, ServiceProvider] = {}

    def register_provider(self, provider: ServiceProvider) -> List[ServiceOffer]:
        """Register a service provider and all its services."""
        self._providers[provider.provider_id] = provider

        offers = []
        for offer in provider.get_services():
            registration = ServiceRegistration(
                offer=offer,
                provider=provider,
            )
            self._registrations[offer.service_id] = registration

            if offer.service_type not in self._by_type:
                self._by_type[offer.service_type] = []
            self._by_type[offer.service_type].append(offer.service_id)

            offers.append(offer)

        return offers

    def unregister_provider(self, provider_id: UUID) -> int:
        """Unregister a provider and all its services."""
        provider = self._providers.get(provider_id)
        if provider is None:
            return 0

        count = 0
        for offer in provider.get_services():
            if offer.service_id in self._registrations:
                del self._registrations[offer.service_id]
                if offer.service_type in self._by_type:
                    self._by_type[offer.service_type].remove(offer.service_id)
                count += 1

        del self._providers[provider_id]
        return count

    def get_service(self, service_id: UUID) -> Optional[ServiceOffer]:
        """Get a service by ID."""
        reg = self._registrations.get(service_id)
        return reg.offer if reg else None

    def get_provider(self, service_id: UUID) -> Optional[ServiceProvider]:
        """Get the provider for a service."""
        reg = self._registrations.get(service_id)
        return reg.provider if reg else None

    def find_services(
        self,
        service_type: Optional[ServiceType] = None,
        capabilities: Optional[List[str]] = None,
        max_cost: Optional[float] = None,
        available_only: bool = True,
    ) -> List[ServiceOffer]:
        """Find services matching criteria."""
        # Get candidate service IDs
        if service_type:
            service_ids = self._by_type.get(service_type, [])
        else:
            service_ids = list(self._registrations.keys())

        results = []
        for service_id in service_ids:
            reg = self._registrations.get(service_id)
            if reg is None:
                continue

            offer = reg.offer

            # Filter by availability
            if available_only and (not offer.available or not reg.healthy):
                continue

            # Filter by capabilities
            if capabilities:
                if not all(cap in offer.capabilities for cap in capabilities):
                    continue

            # Filter by cost
            if max_cost is not None and offer.cost_per_request > max_cost:
                continue

            results.append(offer)

        # Sort by cost (cheapest first)
        results.sort(key=lambda o: o.cost_per_request)

        return results

    def find_cheapest(
        self,
        service_type: ServiceType,
        capabilities: Optional[List[str]] = None,
    ) -> Optional[ServiceOffer]:
        """Find the cheapest service matching criteria."""
        services = self.find_services(
            service_type=service_type,
            capabilities=capabilities,
        )
        return services[0] if services else None

    async def create_session(
        self,
        service_id: UUID,
        client_id: UUID,
        duration_minutes: int = 60,
    ) -> Optional[ServiceSession]:
        """Create a session with a service."""
        reg = self._registrations.get(service_id)
        if reg is None or not reg.healthy:
            return None

        session = await reg.provider.create_session(
            service_id=service_id,
            client_id=client_id,
            duration_minutes=duration_minutes,
        )

        return session

    async def handle_request(
        self,
        service_id: UUID,
        session_id: UUID,
        request_type: str,
        request_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Route a request to the appropriate service."""
        reg = self._registrations.get(service_id)
        if reg is None:
            return {"error": "Service not found"}

        if not reg.healthy:
            return {"error": "Service unavailable"}

        result = await reg.provider.handle_request(
            session_id=session_id,
            request_type=request_type,
            request_data=request_data,
        )

        # Update stats
        reg.request_count += 1
        if result.get("cost"):
            reg.total_revenue += result["cost"]

        return result

    async def end_session(
        self,
        service_id: UUID,
        session_id: UUID,
    ) -> Optional[ServiceSession]:
        """End a session with a service."""
        reg = self._registrations.get(service_id)
        if reg is None:
            return None

        return await reg.provider.end_session(session_id)

    async def health_check_all(self) -> Dict[UUID, bool]:
        """Run health checks on all services."""
        results = {}

        for service_id, reg in self._registrations.items():
            try:
                # Simple health check - try to get service info
                healthy = reg.offer.available and reg.provider is not None
                reg.healthy = healthy
                reg.last_health_check = datetime.utcnow()
                results[service_id] = healthy
            except Exception:
                reg.healthy = False
                results[service_id] = False

        return results

    def get_stats(self) -> Dict[str, Any]:
        """Get registry statistics."""
        total_services = len(self._registrations)
        healthy_services = sum(1 for r in self._registrations.values() if r.healthy)
        total_revenue = sum(r.total_revenue for r in self._registrations.values())
        total_requests = sum(r.request_count for r in self._registrations.values())

        by_type = {}
        for service_type, service_ids in self._by_type.items():
            by_type[service_type.value] = len(service_ids)

        return {
            "total_services": total_services,
            "healthy_services": healthy_services,
            "total_providers": len(self._providers),
            "total_revenue": total_revenue,
            "total_requests": total_requests,
            "services_by_type": by_type,
        }

    def list_all_services(self) -> List[Dict[str, Any]]:
        """List all registered services with details."""
        services = []
        for service_id, reg in self._registrations.items():
            services.append({
                "service_id": str(service_id),
                "name": reg.offer.name,
                "type": reg.offer.service_type.value,
                "provider_id": str(reg.offer.provider_id),
                "cost_per_request": reg.offer.cost_per_request,
                "capabilities": reg.offer.capabilities,
                "healthy": reg.healthy,
                "request_count": reg.request_count,
                "total_revenue": reg.total_revenue,
            })
        return services
