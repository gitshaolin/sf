"""Agent container management using Docker."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)


class ContainerStatus(str, Enum):
    PENDING = "pending"
    STARTING = "starting"
    RUNNING = "running"
    STOPPING = "stopping"
    STOPPED = "stopped"
    FAILED = "failed"
    RESTARTING = "restarting"


@dataclass
class AgentContainer:
    """Represents an agent running in a Docker container."""
    id: UUID = field(default_factory=uuid4)
    agent_id: UUID = field(default_factory=uuid4)
    agent_name: str = ""
    container_id: Optional[str] = None
    image: str = "python:3.11-slim"
    status: ContainerStatus = ContainerStatus.PENDING
    port: Optional[int] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    started_at: Optional[datetime] = None
    stopped_at: Optional[datetime] = None
    restart_count: int = 0
    last_error: Optional[str] = None
    environment: Dict[str, str] = field(default_factory=dict)


@dataclass
class ContainerConfig:
    """Configuration for agent containers."""
    memory_limit: str = "512m"
    cpu_quota: int = 50000
    network: str = "bridge"
    restart_policy: str = "on-failure"
    max_restarts: int = 5
    health_check_interval: int = 30
    orchestrator_url: str = "http://localhost:8000"


class AgentManager:
    """Manage agent containers with Docker."""

    def __init__(
        self,
        config: ContainerConfig | None = None,
        docker_available: bool | None = None,
    ):
        self.config = config or ContainerConfig()
        self._containers: Dict[UUID, AgentContainer] = {}
        self._docker_available = docker_available
        self._port_counter = 9000

    async def check_docker(self) -> bool:
        """Check if Docker is available."""
        if self._docker_available is not None:
            return self._docker_available

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "info",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            self._docker_available = proc.returncode == 0
        except Exception:
            self._docker_available = False

        return self._docker_available

    async def create_container(
        self,
        agent_id: UUID,
        agent_name: str,
        image: str = "python:3.11-slim",
        environment: Dict[str, str] | None = None,
    ) -> AgentContainer:
        """Create a container for an agent."""
        container = AgentContainer(
            agent_id=agent_id,
            agent_name=agent_name,
            image=image,
            environment=environment or {},
        )

        # Add standard environment variables
        container.environment.update({
            "AGENT_ID": str(agent_id),
            "AGENT_NAME": agent_name,
            "ORCHESTRATOR_URL": self.config.orchestrator_url,
        })

        self._containers[container.id] = container
        return container

    async def start_container(self, container_id: UUID) -> bool:
        """Start an agent container."""
        container = self._containers.get(container_id)
        if container is None:
            return False

        if not await self.check_docker():
            container.status = ContainerStatus.FAILED
            container.last_error = "Docker not available"
            return False

        container.status = ContainerStatus.STARTING

        try:
            # Assign port
            self._port_counter += 1
            container.port = self._port_counter

            # Build docker run command
            cmd = [
                "docker", "run", "-d",
                "--name", f"agent_{container.agent_name}_{container.id.hex[:8]}",
                f"--memory={self.config.memory_limit}",
                f"--cpu-quota={self.config.cpu_quota}",
                "-p", f"{container.port}:8080",
                f"--restart={self.config.restart_policy}:{self.config.max_restarts}",
            ]

            # Add environment variables
            for key, value in container.environment.items():
                cmd.extend(["-e", f"{key}={value}"])

            # Add image
            cmd.append(container.image)

            # Run container
            proc = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()

            if proc.returncode == 0:
                container.container_id = stdout.decode().strip()
                container.status = ContainerStatus.RUNNING
                container.started_at = datetime.utcnow()
                logger.info(f"Started container for agent {container.agent_name}")
                return True
            else:
                container.status = ContainerStatus.FAILED
                container.last_error = stderr.decode()
                return False

        except Exception as e:
            container.status = ContainerStatus.FAILED
            container.last_error = str(e)
            return False

    async def stop_container(self, container_id: UUID) -> bool:
        """Stop an agent container."""
        container = self._containers.get(container_id)
        if container is None or not container.container_id:
            return False

        container.status = ContainerStatus.STOPPING

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "stop", container.container_id,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()

            # Remove container
            proc = await asyncio.create_subprocess_exec(
                "docker", "rm", container.container_id,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()

            container.status = ContainerStatus.STOPPED
            container.stopped_at = datetime.utcnow()
            logger.info(f"Stopped container for agent {container.agent_name}")
            return True

        except Exception as e:
            container.last_error = str(e)
            return False

    async def restart_container(self, container_id: UUID) -> bool:
        """Restart an agent container."""
        container = self._containers.get(container_id)
        if container is None:
            return False

        container.status = ContainerStatus.RESTARTING
        container.restart_count += 1

        if container.container_id:
            await self.stop_container(container_id)

        return await self.start_container(container_id)

    async def get_container_logs(
        self,
        container_id: UUID,
        tail: int = 100,
    ) -> List[str]:
        """Get logs from a container."""
        container = self._containers.get(container_id)
        if container is None or not container.container_id:
            return []

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "logs", "--tail", str(tail), container.container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            return (stdout.decode() + stderr.decode()).splitlines()
        except Exception:
            return []

    async def get_container_stats(
        self,
        container_id: UUID,
    ) -> Dict[str, Any]:
        """Get resource stats for a container."""
        container = self._containers.get(container_id)
        if container is None or not container.container_id:
            return {}

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "stats", "--no-stream", "--format",
                "{{.CPUPerc}},{{.MemUsage}},{{.NetIO}}",
                container.container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            parts = stdout.decode().strip().split(",")

            if len(parts) >= 3:
                return {
                    "cpu_percent": parts[0],
                    "memory_usage": parts[1],
                    "network_io": parts[2],
                }
        except Exception:
            pass

        return {}

    async def health_check(self, container_id: UUID) -> bool:
        """Check if a container is healthy."""
        container = self._containers.get(container_id)
        if container is None or not container.container_id:
            return False

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "inspect", "--format={{.State.Running}}",
                container.container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            return stdout.decode().strip() == "true"
        except Exception:
            return False

    def get_container(self, container_id: UUID) -> Optional[AgentContainer]:
        """Get a container by ID."""
        return self._containers.get(container_id)

    def get_container_by_agent(self, agent_id: UUID) -> Optional[AgentContainer]:
        """Get container for an agent."""
        for container in self._containers.values():
            if container.agent_id == agent_id:
                return container
        return None

    def list_containers(
        self,
        status: ContainerStatus | None = None,
    ) -> List[AgentContainer]:
        """List all containers."""
        containers = list(self._containers.values())
        if status:
            containers = [c for c in containers if c.status == status]
        return containers

    async def cleanup_stopped(self) -> int:
        """Clean up stopped containers."""
        stopped = [
            cid for cid, c in self._containers.items()
            if c.status in (ContainerStatus.STOPPED, ContainerStatus.FAILED)
        ]
        for cid in stopped:
            del self._containers[cid]
        return len(stopped)

    async def stop_all(self) -> int:
        """Stop all containers."""
        count = 0
        for container_id in list(self._containers.keys()):
            if await self.stop_container(container_id):
                count += 1
        return count

    def get_summary(self) -> Dict[str, Any]:
        """Get manager summary."""
        by_status = {}
        for status in ContainerStatus:
            by_status[status.value] = sum(
                1 for c in self._containers.values()
                if c.status == status
            )

        return {
            "total_containers": len(self._containers),
            "by_status": by_status,
            "docker_available": self._docker_available,
        }
