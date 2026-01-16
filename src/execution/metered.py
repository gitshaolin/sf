"""Metered execution with credit charging."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, List, Optional
from uuid import UUID

from .docker_executor import DockerExecutor, ExecutionRequest, ExecutionResult


@dataclass
class ComputePricing:
    """Pricing for compute resources."""
    base_cost_per_second: float = 0.01  # Credits per second
    memory_cost_per_gb: float = 0.005  # Credits per GB-second
    cpu_cost_per_core: float = 0.01  # Credits per core-second
    network_cost_per_mb: float = 0.001  # Credits per MB transferred
    minimum_charge: float = 0.1  # Minimum charge per execution


@dataclass
class ExecutionCharge:
    """Charge for an execution."""
    request_id: UUID
    agent_id: UUID
    timestamp: datetime
    duration_seconds: float
    memory_mb: int
    cpu_fraction: float
    network_mb: float
    total_credits: float
    breakdown: Dict[str, float] = field(default_factory=dict)


class MeteredExecutor:
    """Executor that tracks and charges for compute usage."""

    def __init__(
        self,
        executor: DockerExecutor,
        pricing: ComputePricing | None = None,
    ):
        self._executor = executor
        self._pricing = pricing or ComputePricing()
        self._charges: List[ExecutionCharge] = []

    async def execute(
        self,
        request: ExecutionRequest,
        agent_id: UUID,
    ) -> tuple[ExecutionResult, ExecutionCharge]:
        """Execute code and calculate charges."""
        # Execute the code
        result = await self._executor.execute(request)

        # Calculate charge
        charge = self._calculate_charge(request, result, agent_id)
        self._charges.append(charge)

        return result, charge

    def _calculate_charge(
        self,
        request: ExecutionRequest,
        result: ExecutionResult,
        agent_id: UUID,
    ) -> ExecutionCharge:
        """Calculate the charge for an execution."""
        duration_seconds = result.duration_ms / 1000

        # Parse memory limit
        memory_mb = self._parse_memory(request.memory_limit)

        # Parse CPU quota (50000 = 50% of one core)
        cpu_fraction = request.cpu_quota / 100000

        # Estimate network (if enabled)
        network_mb = 0.0
        if not request.network_disabled:
            # Rough estimate based on output size
            output_size = len(result.stdout) + len(result.stderr)
            network_mb = output_size / (1024 * 1024)

        # Calculate costs
        breakdown = {}

        # Base time cost
        time_cost = duration_seconds * self._pricing.base_cost_per_second
        breakdown["time"] = time_cost

        # Memory cost (GB-seconds)
        memory_gb = memory_mb / 1024
        memory_cost = memory_gb * duration_seconds * self._pricing.memory_cost_per_gb
        breakdown["memory"] = memory_cost

        # CPU cost (core-seconds)
        cpu_cost = cpu_fraction * duration_seconds * self._pricing.cpu_cost_per_core
        breakdown["cpu"] = cpu_cost

        # Network cost
        network_cost = network_mb * self._pricing.network_cost_per_mb
        breakdown["network"] = network_cost

        # Total
        total = sum(breakdown.values())
        total = max(total, self._pricing.minimum_charge)

        return ExecutionCharge(
            request_id=request.id,
            agent_id=agent_id,
            timestamp=datetime.utcnow(),
            duration_seconds=duration_seconds,
            memory_mb=memory_mb,
            cpu_fraction=cpu_fraction,
            network_mb=network_mb,
            total_credits=total,
            breakdown=breakdown,
        )

    def _parse_memory(self, memory_str: str) -> int:
        """Parse memory string like '512m' or '1g' to MB."""
        memory_str = memory_str.lower().strip()

        if memory_str.endswith("g") or memory_str.endswith("gi"):
            multiplier = 1024
            value = memory_str.rstrip("gi")
        elif memory_str.endswith("m") or memory_str.endswith("mi"):
            multiplier = 1
            value = memory_str.rstrip("mi")
        elif memory_str.endswith("k") or memory_str.endswith("ki"):
            multiplier = 1 / 1024
            value = memory_str.rstrip("ki")
        else:
            # Assume bytes
            multiplier = 1 / (1024 * 1024)
            value = memory_str

        try:
            return int(float(value) * multiplier)
        except ValueError:
            return 512  # Default

    def get_agent_charges(
        self,
        agent_id: UUID,
        since: datetime | None = None,
    ) -> List[ExecutionCharge]:
        """Get charges for an agent."""
        charges = [c for c in self._charges if c.agent_id == agent_id]
        if since:
            charges = [c for c in charges if c.timestamp >= since]
        return charges

    def get_agent_total(self, agent_id: UUID) -> float:
        """Get total charges for an agent."""
        return sum(c.total_credits for c in self.get_agent_charges(agent_id))

    def get_all_charges(self) -> List[ExecutionCharge]:
        """Get all charges."""
        return self._charges.copy()

    def clear_charges(self) -> None:
        """Clear charge history."""
        self._charges.clear()

    def estimate_cost(self, request: ExecutionRequest) -> Dict[str, float]:
        """Estimate cost for a request before execution."""
        # Use request timeout as estimated duration
        duration_seconds = min(request.timeout_seconds, 60)  # Cap at 60s for estimate

        memory_mb = self._parse_memory(request.memory_limit)
        cpu_fraction = request.cpu_quota / 100000

        breakdown = {
            "time": duration_seconds * self._pricing.base_cost_per_second,
            "memory": (memory_mb / 1024) * duration_seconds * self._pricing.memory_cost_per_gb,
            "cpu": cpu_fraction * duration_seconds * self._pricing.cpu_cost_per_core,
        }

        return {
            "estimated_max": sum(breakdown.values()),
            "breakdown": breakdown,
            "note": "Actual cost may be lower if execution completes faster",
        }
