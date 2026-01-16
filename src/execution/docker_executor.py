"""Docker sandbox executor for running untrusted code safely."""

import asyncio
import logging
import os
import tempfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import UUID, uuid4

logger = logging.getLogger(__name__)


@dataclass
class ExecutionRequest:
    """Request to execute code in a sandbox."""
    id: UUID = field(default_factory=uuid4)
    image: str = "python:3.11-slim"
    code: str = ""
    language: str = "python"
    entrypoint: str = "main.py"
    dependencies: List[str] = field(default_factory=list)
    environment: Dict[str, str] = field(default_factory=dict)
    timeout_seconds: int = 300
    memory_limit: str = "512m"
    cpu_quota: int = 50000  # 50% of one CPU
    network_disabled: bool = True
    read_only_root: bool = True
    working_dir: str = "/code"
    files: Dict[str, str] = field(default_factory=dict)  # Additional files


@dataclass
class ExecutionResult:
    """Result of code execution."""
    request_id: UUID
    success: bool
    exit_code: int
    stdout: str
    stderr: str
    duration_ms: float
    timed_out: bool = False
    error: Optional[str] = None
    output_files: Dict[str, bytes] = field(default_factory=dict)


# Language-specific configurations
LANGUAGE_CONFIGS = {
    "python": {
        "image": "python:3.11-slim",
        "install_cmd": "pip install --no-cache-dir",
        "run_cmd": "python",
        "extension": ".py",
    },
    "javascript": {
        "image": "node:20-slim",
        "install_cmd": "npm install",
        "run_cmd": "node",
        "extension": ".js",
    },
    "typescript": {
        "image": "node:20-slim",
        "install_cmd": "npm install && npm install -g typescript ts-node",
        "run_cmd": "ts-node",
        "extension": ".ts",
    },
    "rust": {
        "image": "rust:1.75-slim",
        "install_cmd": "cargo build --release",
        "run_cmd": "./target/release/solution",
        "extension": ".rs",
    },
    "go": {
        "image": "golang:1.21-alpine",
        "install_cmd": "go mod tidy",
        "run_cmd": "go run",
        "extension": ".go",
    },
    "ruby": {
        "image": "ruby:3.2-slim",
        "install_cmd": "bundle install",
        "run_cmd": "ruby",
        "extension": ".rb",
    },
    "bash": {
        "image": "alpine:latest",
        "install_cmd": "",
        "run_cmd": "sh",
        "extension": ".sh",
    },
}


class DockerExecutor:
    """Execute code in isolated Docker containers."""

    def __init__(
        self,
        docker_host: Optional[str] = None,
        max_concurrent: int = 10,
        cleanup_on_exit: bool = True,
    ):
        self._docker_host = docker_host or os.getenv("DOCKER_HOST")
        self._max_concurrent = max_concurrent
        self._cleanup_on_exit = cleanup_on_exit
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._docker_available: Optional[bool] = None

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

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        """Execute code in a Docker sandbox."""
        async with self._semaphore:
            return await self._execute_internal(request)

    async def _execute_internal(self, request: ExecutionRequest) -> ExecutionResult:
        """Internal execution implementation."""
        start_time = datetime.utcnow()
        temp_dir = None

        try:
            # Check Docker availability
            if not await self.check_docker():
                return ExecutionResult(
                    request_id=request.id,
                    success=False,
                    exit_code=-1,
                    stdout="",
                    stderr="",
                    duration_ms=0,
                    error="Docker is not available",
                )

            # Create temporary directory for code
            temp_dir = tempfile.mkdtemp(prefix="sandbox_")
            code_dir = Path(temp_dir) / "code"
            output_dir = Path(temp_dir) / "output"
            code_dir.mkdir()
            output_dir.mkdir()

            # Write code files
            await self._write_code_files(request, code_dir)

            # Get language config
            lang_config = LANGUAGE_CONFIGS.get(
                request.language,
                LANGUAGE_CONFIGS["python"],
            )

            # Build Docker command
            docker_cmd = self._build_docker_command(
                request,
                code_dir,
                output_dir,
                lang_config,
            )

            logger.debug(f"Running Docker command: {' '.join(docker_cmd)}")

            # Execute
            proc = await asyncio.create_subprocess_exec(
                *docker_cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )

            try:
                stdout, stderr = await asyncio.wait_for(
                    proc.communicate(),
                    timeout=request.timeout_seconds,
                )
                timed_out = False
            except asyncio.TimeoutError:
                proc.kill()
                await proc.wait()
                stdout, stderr = b"", b"Execution timed out"
                timed_out = True

            duration_ms = (datetime.utcnow() - start_time).total_seconds() * 1000

            # Collect output files
            output_files = {}
            if output_dir.exists():
                for f in output_dir.iterdir():
                    if f.is_file() and f.stat().st_size < 10 * 1024 * 1024:  # 10MB limit
                        output_files[f.name] = f.read_bytes()

            return ExecutionResult(
                request_id=request.id,
                success=proc.returncode == 0 and not timed_out,
                exit_code=proc.returncode or -1,
                stdout=stdout.decode("utf-8", errors="replace")[:100000],
                stderr=stderr.decode("utf-8", errors="replace")[:100000],
                duration_ms=duration_ms,
                timed_out=timed_out,
                output_files=output_files,
            )

        except Exception as e:
            logger.error(f"Execution error: {e}")
            duration_ms = (datetime.utcnow() - start_time).total_seconds() * 1000
            return ExecutionResult(
                request_id=request.id,
                success=False,
                exit_code=-1,
                stdout="",
                stderr=str(e),
                duration_ms=duration_ms,
                error=str(e),
            )

        finally:
            # Cleanup
            if temp_dir and self._cleanup_on_exit:
                try:
                    import shutil
                    shutil.rmtree(temp_dir, ignore_errors=True)
                except Exception:
                    pass

    async def _write_code_files(
        self,
        request: ExecutionRequest,
        code_dir: Path,
    ) -> None:
        """Write code files to the temporary directory."""
        # Write main code file
        lang_config = LANGUAGE_CONFIGS.get(request.language, LANGUAGE_CONFIGS["python"])
        ext = lang_config["extension"]
        entrypoint = request.entrypoint or f"main{ext}"

        main_file = code_dir / entrypoint
        main_file.write_text(request.code)

        # Write additional files
        for filename, content in request.files.items():
            file_path = code_dir / filename
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content)

        # Write requirements/dependencies file
        if request.dependencies:
            if request.language == "python":
                (code_dir / "requirements.txt").write_text("\n".join(request.dependencies))
            elif request.language in ("javascript", "typescript"):
                package_json = {
                    "name": "sandbox-solution",
                    "version": "1.0.0",
                    "dependencies": {dep: "*" for dep in request.dependencies},
                }
                import json
                (code_dir / "package.json").write_text(json.dumps(package_json, indent=2))

    def _build_docker_command(
        self,
        request: ExecutionRequest,
        code_dir: Path,
        output_dir: Path,
        lang_config: Dict[str, str],
    ) -> List[str]:
        """Build the Docker run command."""
        image = request.image or lang_config["image"]

        cmd = [
            "docker", "run",
            "--rm",
            f"--memory={request.memory_limit}",
            f"--cpu-quota={request.cpu_quota}",
            "--pids-limit=100",
            "-v", f"{code_dir}:/code:ro",
            "-v", f"{output_dir}:/output:rw",
            "-w", request.working_dir,
        ]

        if request.network_disabled:
            cmd.append("--network=none")

        if request.read_only_root:
            cmd.append("--read-only")
            cmd.extend(["--tmpfs", "/tmp:rw,noexec,nosuid,size=100m"])

        # Add environment variables
        for key, value in request.environment.items():
            cmd.extend(["-e", f"{key}={value}"])

        # Add image
        cmd.append(image)

        # Build the execution command
        run_cmd = lang_config["run_cmd"]
        entrypoint = request.entrypoint or f"main{lang_config['extension']}"

        # Install dependencies first if needed
        if request.dependencies and lang_config.get("install_cmd"):
            install_cmd = lang_config["install_cmd"]
            if request.language == "python":
                install_cmd += " -r requirements.txt"

            exec_cmd = f"cd /code && {install_cmd} 2>/dev/null && {run_cmd} {entrypoint}"
        else:
            exec_cmd = f"cd /code && {run_cmd} {entrypoint}"

        cmd.extend(["sh", "-c", exec_cmd])

        return cmd

    async def pull_image(self, image: str) -> bool:
        """Pull a Docker image if not present."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "pull", image,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
            return proc.returncode == 0
        except Exception:
            return False

    async def list_running_containers(self) -> List[str]:
        """List running sandbox containers."""
        try:
            proc = await asyncio.create_subprocess_exec(
                "docker", "ps", "--filter", "name=sandbox_", "--format", "{{.ID}}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            stdout, _ = await proc.communicate()
            return stdout.decode().strip().split("\n") if stdout else []
        except Exception:
            return []

    async def cleanup_containers(self) -> int:
        """Clean up any leftover sandbox containers."""
        containers = await self.list_running_containers()
        cleaned = 0

        for container_id in containers:
            if not container_id:
                continue
            try:
                proc = await asyncio.create_subprocess_exec(
                    "docker", "rm", "-f", container_id,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await proc.wait()
                cleaned += 1
            except Exception:
                pass

        return cleaned


class MockExecutor:
    """Mock executor for testing without Docker."""

    async def execute(self, request: ExecutionRequest) -> ExecutionResult:
        """Simulate code execution."""
        # Simulate some execution time
        await asyncio.sleep(0.1)

        # Simple simulation based on language
        if request.language == "python":
            if "print" in request.code:
                # Simulate print output
                import re
                prints = re.findall(r'print\(["\'](.+?)["\']\)', request.code)
                stdout = "\n".join(prints) if prints else "OK"
            else:
                stdout = "OK"
            return ExecutionResult(
                request_id=request.id,
                success=True,
                exit_code=0,
                stdout=stdout,
                stderr="",
                duration_ms=100,
            )

        return ExecutionResult(
            request_id=request.id,
            success=True,
            exit_code=0,
            stdout="Mock execution completed",
            stderr="",
            duration_ms=100,
        )

    async def check_docker(self) -> bool:
        """Mock always returns True."""
        return True
