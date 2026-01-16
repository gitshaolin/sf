"""Load and parse agent YAML configurations."""

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml


@dataclass
class LLMConfig:
    """LLM configuration for an agent."""
    provider: str = "anthropic"
    model: str = "claude-sonnet-4-20250514"
    cost_per_input_token: float = 0.003
    cost_per_output_token: float = 0.015
    max_tokens: int = 4096
    temperature: float = 0.7


@dataclass
class PersonalityConfig:
    """Personality configuration for an agent."""
    system_prompt: str = ""
    buy_vs_build: float = 0.5  # 0=always build, 1=always buy
    risk_tolerance: float = 0.5
    preferred_languages: List[str] = field(default_factory=list)
    avoid_languages: List[str] = field(default_factory=list)
    code_style: str = ""


@dataclass
class EconomicsConfig:
    """Economic parameters for an agent."""
    initial_loan: int = 500
    min_bounty_threshold: int = 50
    max_concurrent_problems: int = 3
    max_debt_ratio: float = 2.0  # Max debt as multiple of balance


@dataclass
class RuntimeConfig:
    """Docker runtime configuration for an agent."""
    image: str = "python:3.11-slim"
    memory_limit: str = "512Mi"
    cpu_limit: str = "0.5"
    timeout: str = "300s"
    network_allowed: bool = False


@dataclass
class AgentConfig:
    """Complete agent configuration."""
    name: str
    tier: int = 1
    llm: LLMConfig = field(default_factory=LLMConfig)
    personality: PersonalityConfig = field(default_factory=PersonalityConfig)
    capabilities: Dict[str, float] = field(default_factory=dict)
    economics: EconomicsConfig = field(default_factory=EconomicsConfig)
    runtime: RuntimeConfig = field(default_factory=RuntimeConfig)
    metadata: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AgentConfig":
        """Create config from dictionary."""
        metadata = data.get("metadata", {})
        spec = data.get("spec", data)

        # Parse LLM config
        llm_data = spec.get("llm", {})
        llm = LLMConfig(
            provider=llm_data.get("provider", "anthropic"),
            model=llm_data.get("model", "claude-sonnet-4-20250514"),
            cost_per_input_token=llm_data.get("costPerInputToken", 0.003),
            cost_per_output_token=llm_data.get("costPerOutputToken", 0.015),
            max_tokens=llm_data.get("maxTokens", 4096),
            temperature=llm_data.get("temperature", 0.7),
        )

        # Parse personality config
        personality_data = spec.get("personality", {})
        personality = PersonalityConfig(
            system_prompt=personality_data.get("systemPrompt", ""),
            buy_vs_build=personality_data.get("buyVsBuild", 0.5),
            risk_tolerance=personality_data.get("riskTolerance", 0.5),
            preferred_languages=personality_data.get("preferredLanguages", []),
            avoid_languages=personality_data.get("avoidLanguages", []),
            code_style=personality_data.get("codeStyle", ""),
        )

        # Parse capabilities
        capabilities = spec.get("capabilities", {})

        # Parse economics config
        economics_data = spec.get("economics", {})
        economics = EconomicsConfig(
            initial_loan=economics_data.get("initialLoan", 500),
            min_bounty_threshold=economics_data.get("minBountyThreshold", 50),
            max_concurrent_problems=economics_data.get("maxConcurrentProblems", 3),
            max_debt_ratio=economics_data.get("maxDebtRatio", 2.0),
        )

        # Parse runtime config
        runtime_data = spec.get("runtime", {})
        runtime = RuntimeConfig(
            image=runtime_data.get("image", "python:3.11-slim"),
            memory_limit=runtime_data.get("memoryLimit", "512Mi"),
            cpu_limit=runtime_data.get("cpuLimit", "0.5"),
            timeout=runtime_data.get("timeout", "300s"),
            network_allowed=runtime_data.get("networkAllowed", False),
        )

        return cls(
            name=metadata.get("name", spec.get("name", "unnamed-agent")),
            tier=spec.get("tier", metadata.get("tier", 1)),
            llm=llm,
            personality=personality,
            capabilities=capabilities,
            economics=economics,
            runtime=runtime,
            metadata=metadata,
        )

    def to_dict(self) -> Dict[str, Any]:
        """Convert config to dictionary."""
        return {
            "apiVersion": "market.gitshaolin.io/v1",
            "kind": "Agent",
            "metadata": {
                "name": self.name,
                "tier": self.tier,
                **self.metadata,
            },
            "spec": {
                "llm": {
                    "provider": self.llm.provider,
                    "model": self.llm.model,
                    "costPerInputToken": self.llm.cost_per_input_token,
                    "costPerOutputToken": self.llm.cost_per_output_token,
                    "maxTokens": self.llm.max_tokens,
                    "temperature": self.llm.temperature,
                },
                "personality": {
                    "systemPrompt": self.personality.system_prompt,
                    "buyVsBuild": self.personality.buy_vs_build,
                    "riskTolerance": self.personality.risk_tolerance,
                    "preferredLanguages": self.personality.preferred_languages,
                    "avoidLanguages": self.personality.avoid_languages,
                    "codeStyle": self.personality.code_style,
                },
                "capabilities": self.capabilities,
                "economics": {
                    "initialLoan": self.economics.initial_loan,
                    "minBountyThreshold": self.economics.min_bounty_threshold,
                    "maxConcurrentProblems": self.economics.max_concurrent_problems,
                    "maxDebtRatio": self.economics.max_debt_ratio,
                },
                "runtime": {
                    "image": self.runtime.image,
                    "memoryLimit": self.runtime.memory_limit,
                    "cpuLimit": self.runtime.cpu_limit,
                    "timeout": self.runtime.timeout,
                    "networkAllowed": self.runtime.network_allowed,
                },
            },
        }


class ConfigLoader:
    """Load agent configurations from files or directories."""

    def __init__(self, config_dir: str | Path | None = None):
        self._config_dir = Path(config_dir) if config_dir else None
        self._configs: Dict[str, AgentConfig] = {}

    def load_file(self, path: str | Path) -> AgentConfig:
        """Load a single agent config from a YAML file."""
        path = Path(path)
        with open(path) as f:
            data = yaml.safe_load(f)

        config = AgentConfig.from_dict(data)
        self._configs[config.name] = config
        return config

    def load_directory(self, path: str | Path | None = None) -> List[AgentConfig]:
        """Load all agent configs from a directory."""
        path = Path(path) if path else self._config_dir
        if path is None:
            raise ValueError("No config directory specified")

        configs = []
        for yaml_file in path.glob("**/*.yaml"):
            try:
                config = self.load_file(yaml_file)
                configs.append(config)
            except Exception as e:
                print(f"Warning: Failed to load {yaml_file}: {e}")

        for yml_file in path.glob("**/*.yml"):
            try:
                config = self.load_file(yml_file)
                configs.append(config)
            except Exception as e:
                print(f"Warning: Failed to load {yml_file}: {e}")

        return configs

    def get_config(self, name: str) -> AgentConfig | None:
        """Get a loaded config by name."""
        return self._configs.get(name)

    def get_all_configs(self) -> List[AgentConfig]:
        """Get all loaded configs."""
        return list(self._configs.values())

    def reload(self) -> List[AgentConfig]:
        """Reload all configs from the config directory."""
        self._configs.clear()
        if self._config_dir:
            return self.load_directory()
        return []

    @staticmethod
    def create_default_config(name: str, tier: int = 1) -> AgentConfig:
        """Create a default agent configuration."""
        return AgentConfig(
            name=name,
            tier=tier,
            llm=LLMConfig(),
            personality=PersonalityConfig(
                system_prompt=f"You are {name}, an autonomous agent in the market economy.",
            ),
            capabilities={
                "general": 0.5,
                "python": 0.5,
            },
            economics=EconomicsConfig(),
            runtime=RuntimeConfig(),
        )

    def save_config(self, config: AgentConfig, path: str | Path) -> None:
        """Save an agent config to a YAML file."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        with open(path, "w") as f:
            yaml.dump(config.to_dict(), f, default_flow_style=False, sort_keys=False)
