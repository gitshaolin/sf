"""Database service provider."""

import asyncio
import logging
from typing import Any, Dict, List, Optional
from uuid import UUID

from .provider import ServiceProvider, ServiceType

logger = logging.getLogger(__name__)


class DatabaseService(ServiceProvider):
    """Database service provider agent."""

    def __init__(
        self,
        provider_id: UUID,
        name: str = "db-postgres",
        connection_string: str | None = None,
    ):
        super().__init__(
            provider_id=provider_id,
            name=name,
            service_type=ServiceType.DATABASE,
        )
        self._connection_string = connection_string
        self._pool = None

        # Register default services
        self.register_service(
            name="postgres-read",
            description="Read-only PostgreSQL access",
            cost_per_request=0.1,
            capabilities=["SELECT", "read"],
            limits={"max_rows": 10000, "timeout_seconds": 30},
        )

        self.register_service(
            name="postgres-readwrite",
            description="Read-write PostgreSQL access",
            cost_per_request=0.2,
            capabilities=["SELECT", "INSERT", "UPDATE", "DELETE", "read", "write"],
            limits={"max_rows": 10000, "timeout_seconds": 60},
        )

    async def initialize(self, connection_string: str) -> bool:
        """Initialize database connection pool."""
        self._connection_string = connection_string
        try:
            import asyncpg
            self._pool = await asyncpg.create_pool(
                connection_string,
                min_size=2,
                max_size=10,
            )
            logger.info(f"Database service {self.name} initialized")
            return True
        except Exception as e:
            logger.error(f"Failed to initialize database: {e}")
            return False

    async def handle_request(
        self,
        session_id: UUID,
        request_type: str,
        request_data: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Handle a database request."""
        session = self.get_session(session_id)
        if session is None or not session.active:
            return {"error": "Invalid or expired session"}

        service = self.get_service(session.service_id)
        if service is None:
            return {"error": "Service not found"}

        # Check capabilities
        if request_type.upper() not in service.capabilities:
            if request_type.lower() not in service.capabilities:
                return {"error": f"Operation {request_type} not allowed"}

        # Execute query
        query = request_data.get("query", "")
        params = request_data.get("params", [])

        if not query:
            return {"error": "No query provided"}

        # Charge for the request
        cost = await self.charge_request(session_id)

        try:
            result = await self._execute_query(
                query=query,
                params=params,
                request_type=request_type,
                limits=service.limits,
            )
            return {
                "success": True,
                "data": result,
                "cost": cost,
            }
        except Exception as e:
            return {
                "success": False,
                "error": str(e),
                "cost": cost,  # Still charge for failed requests
            }

    async def _execute_query(
        self,
        query: str,
        params: List[Any],
        request_type: str,
        limits: Dict[str, Any],
    ) -> Any:
        """Execute a database query."""
        if self._pool is None:
            # Mock execution for testing
            return self._mock_execute(query, params, request_type)

        timeout = limits.get("timeout_seconds", 30)
        max_rows = limits.get("max_rows", 10000)

        async with self._pool.acquire() as conn:
            async with conn.transaction():
                if request_type.upper() == "SELECT":
                    # Add LIMIT if not present
                    if "LIMIT" not in query.upper():
                        query = f"{query} LIMIT {max_rows}"

                    result = await asyncio.wait_for(
                        conn.fetch(query, *params),
                        timeout=timeout,
                    )
                    return [dict(row) for row in result]

                else:
                    result = await asyncio.wait_for(
                        conn.execute(query, *params),
                        timeout=timeout,
                    )
                    return {"status": result}

    def _mock_execute(
        self,
        query: str,
        params: List[Any],
        request_type: str,
    ) -> Any:
        """Mock query execution for testing."""
        query_lower = query.lower()

        if "select" in query_lower:
            # Return mock data
            return [
                {"id": 1, "name": "mock_row_1"},
                {"id": 2, "name": "mock_row_2"},
            ]
        elif "insert" in query_lower:
            return {"status": "INSERT 0 1"}
        elif "update" in query_lower:
            return {"status": "UPDATE 1"}
        elif "delete" in query_lower:
            return {"status": "DELETE 1"}
        else:
            return {"status": "OK"}

    async def create_sandbox_user(
        self,
        session_id: UUID,
        permissions: List[str],
    ) -> Dict[str, str]:
        """Create a sandboxed database user for a session."""
        session = self.get_session(session_id)
        if session is None:
            return {}

        username = f"sandbox_{session.id.hex[:8]}"
        password = f"pass_{session.id.hex[:16]}"

        if self._pool is not None:
            try:
                async with self._pool.acquire() as conn:
                    # Create user with limited permissions
                    await conn.execute(
                        f"CREATE USER {username} WITH PASSWORD '{password}'"
                    )

                    # Grant permissions
                    if "read" in permissions:
                        await conn.execute(
                            f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {username}"
                        )
                    if "write" in permissions:
                        await conn.execute(
                            f"GRANT INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {username}"
                        )

            except Exception as e:
                logger.error(f"Failed to create sandbox user: {e}")
                return {}

        return {
            "username": username,
            "password": password,
            "host": "localhost",
            "port": "5432",
        }

    async def cleanup_sandbox_user(self, session_id: UUID) -> bool:
        """Clean up a sandboxed database user."""
        username = f"sandbox_{session_id.hex[:8]}"

        if self._pool is not None:
            try:
                async with self._pool.acquire() as conn:
                    await conn.execute(f"DROP USER IF EXISTS {username}")
                return True
            except Exception as e:
                logger.error(f"Failed to cleanup sandbox user: {e}")

        return False

    async def close(self) -> None:
        """Close database connections."""
        if self._pool:
            await self._pool.close()
            self._pool = None
