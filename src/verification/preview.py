"""Preview deployment for solution verification."""

import asyncio
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)


@dataclass
class PreviewEnvironment:
    """A preview deployment environment."""
    id: UUID = field(default_factory=uuid4)
    solution_id: UUID = field(default_factory=uuid4)
    url: Optional[str] = None
    status: str = "pending"  # pending, deploying, running, stopped, failed
    container_id: Optional[str] = None
    port: Optional[int] = None
    created_at: datetime = field(default_factory=datetime.utcnow)
    expires_at: Optional[datetime] = None
    logs: List[str] = field(default_factory=list)


@dataclass
class DeploymentConfig:
    """Configuration for preview deployments."""
    base_domain: str = "preview.local"
    port_range_start: int = 8000
    port_range_end: int = 9000
    default_ttl_hours: int = 24
    max_concurrent: int = 10


class PreviewDeployer:
    """Deploy solutions to preview environments."""

    def __init__(self, config: DeploymentConfig | None = None):
        self.config = config or DeploymentConfig()
        self._environments: Dict[UUID, PreviewEnvironment] = {}
        self._used_ports: set[int] = set()
        self._semaphore = asyncio.Semaphore(self.config.max_concurrent)

    def _get_available_port(self) -> Optional[int]:
        """Get an available port from the range."""
        for port in range(self.config.port_range_start, self.config.port_range_end):
            if port not in self._used_ports:
                self._used_ports.add(port)
                return port
        return None

    def _release_port(self, port: int) -> None:
        """Release a port back to the pool."""
        self._used_ports.discard(port)

    async def deploy(
        self,
        solution_id: UUID,
        code: str,
        language: str,
        files: Dict[str, str] | None = None,
        ttl_hours: int | None = None,
    ) -> PreviewEnvironment:
        """Deploy a solution to a preview environment."""
        async with self._semaphore:
            env = PreviewEnvironment(
                solution_id=solution_id,
                status="deploying",
                expires_at=datetime.utcnow() + timedelta(
                    hours=ttl_hours or self.config.default_ttl_hours
                ),
            )
            self._environments[env.id] = env

            try:
                # Get a port
                port = self._get_available_port()
                if port is None:
                    env.status = "failed"
                    env.logs.append("No available ports")
                    return env

                env.port = port

                # Create temp directory with code
                temp_dir = tempfile.mkdtemp(prefix=f"preview_{env.id.hex[:8]}_")
                await self._write_code_files(temp_dir, code, language, files)

                # Deploy based on language
                container_id = await self._deploy_container(
                    env_id=env.id,
                    code_dir=temp_dir,
                    language=language,
                    port=port,
                )

                if container_id:
                    env.container_id = container_id
                    env.url = f"http://{self.config.base_domain}:{port}"
                    env.status = "running"
                    env.logs.append(f"Deployed successfully at {env.url}")
                else:
                    env.status = "failed"
                    env.logs.append("Container deployment failed")
                    self._release_port(port)

            except Exception as e:
                env.status = "failed"
                env.logs.append(f"Deployment error: {str(e)}")
                if env.port:
                    self._release_port(env.port)

            return env

    async def _write_code_files(
        self,
        directory: str,
        code: str,
        language: str,
        files: Dict[str, str] | None,
    ) -> None:
        """Write code files to a directory."""
        dir_path = Path(directory)

        # Main file extension
        ext = {
            "python": ".py",
            "javascript": ".js",
            "typescript": ".ts",
            "ruby": ".rb",
            "go": ".go",
        }.get(language, ".txt")

        # Write main code file
        main_file = dir_path / f"main{ext}"
        main_file.write_text(code)

        # Write additional files
        if files:
            for filename, content in files.items():
                file_path = dir_path / filename
                file_path.parent.mkdir(parents=True, exist_ok=True)
                file_path.write_text(content)

        # Create basic Dockerfile if not provided
        if files is None or "Dockerfile" not in files:
            dockerfile = self._generate_dockerfile(language)
            (dir_path / "Dockerfile").write_text(dockerfile)

    def _generate_dockerfile(self, language: str) -> str:
        """Generate a basic Dockerfile for a language."""
        dockerfiles = {
            "python": """
FROM python:3.11-slim
WORKDIR /app
COPY . .
RUN pip install --no-cache-dir flask gunicorn 2>/dev/null || true
CMD ["python", "main.py"]
""",
            "javascript": """
FROM node:20-slim
WORKDIR /app
COPY . .
RUN npm install 2>/dev/null || true
CMD ["node", "main.js"]
""",
            "typescript": """
FROM node:20-slim
WORKDIR /app
COPY . .
RUN npm install && npm install -g typescript ts-node 2>/dev/null || true
CMD ["ts-node", "main.ts"]
""",
            "go": """
FROM golang:1.21-alpine
WORKDIR /app
COPY . .
RUN go build -o main . 2>/dev/null || true
CMD ["./main"]
""",
        }
        return dockerfiles.get(language, dockerfiles["python"])

    async def _deploy_container(
        self,
        env_id: UUID,
        code_dir: str,
        language: str,
        port: int,
    ) -> Optional[str]:
        """Deploy code as a Docker container."""
        container_name = f"preview_{env_id.hex[:8]}"
        image_name = f"preview-{env_id.hex[:8]}"

        try:
            # Build image
            build_proc = await asyncio.create_subprocess_exec(
                "docker", "build", "-t", image_name, code_dir,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            await build_proc.wait()

            if build_proc.returncode != 0:
                return None

            # Run container
            run_proc = await asyncio.create_subprocess_exec(
                "docker", "run", "-d",
                "--name", container_name,
                "-p", f"{port}:8080",
                "--memory=256m",
                "--cpu-quota=25000",
                image_name,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await run_proc.communicate()

            if run_proc.returncode == 0:
                return stdout.decode().strip()

        except Exception as e:
            logger.error(f"Container deployment failed: {e}")

        return None

    async def stop(self, env_id: UUID) -> bool:
        """Stop a preview environment."""
        env = self._environments.get(env_id)
        if env is None:
            return False

        if env.container_id:
            try:
                proc = await asyncio.create_subprocess_exec(
                    "docker", "rm", "-f", env.container_id,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
            except Exception:
                pass

        if env.port:
            self._release_port(env.port)

        env.status = "stopped"
        env.logs.append("Environment stopped")

        return True

    async def get_status(self, env_id: UUID) -> Optional[PreviewEnvironment]:
        """Get status of a preview environment."""
        return self._environments.get(env_id)

    async def get_logs(self, env_id: UUID, tail: int = 100) -> List[str]:
        """Get logs from a preview environment."""
        env = self._environments.get(env_id)
        if env is None or not env.container_id:
            return []

        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "logs", "--tail", str(tail), env.container_id,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            logs = (stdout.decode() + stderr.decode()).splitlines()
            return logs
        except Exception:
            return []

    async def cleanup_expired(self) -> int:
        """Clean up expired preview environments."""
        now = datetime.utcnow()
        expired = []

        for env_id, env in self._environments.items():
            if env.expires_at and env.expires_at < now and env.status == "running":
                expired.append(env_id)

        for env_id in expired:
            await self.stop(env_id)

        return len(expired)

    async def cleanup_all(self) -> int:
        """Clean up all preview environments."""
        count = 0
        for env_id in list(self._environments.keys()):
            if await self.stop(env_id):
                count += 1
        return count

    def list_environments(self) -> List[PreviewEnvironment]:
        """List all preview environments."""
        return list(self._environments.values())
