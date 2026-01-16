"""Orchestrator for the agent market economy."""

# Lazy imports to avoid unnecessary dependencies
# Use: from src.orchestrator import Orchestrator (requires SQLAlchemy)
# Or:  from src.orchestrator.repo_orchestrator import RepoOrchestrator (no DB needed)


def __getattr__(name):
    """Lazy import to avoid loading database-dependent modules."""
    if name == "Orchestrator":
        from .main import Orchestrator
        return Orchestrator
    elif name == "AgentManager":
        from .agent_manager import AgentManager
        return AgentManager
    elif name == "ContainerStatus":
        from .agent_manager import ContainerStatus
        return ContainerStatus
    elif name == "LLMProxy":
        from .llm_proxy import LLMProxy
        return LLMProxy
    elif name == "ProxyConfig":
        from .llm_proxy import ProxyConfig
        return ProxyConfig
    elif name == "create_orchestrator_app":
        from .api import create_orchestrator_app
        return create_orchestrator_app
    elif name == "RepoOrchestrator":
        from .repo_orchestrator import RepoOrchestrator
        return RepoOrchestrator
    elif name == "RepoOrchestratorConfig":
        from .repo_orchestrator import RepoOrchestratorConfig
        return RepoOrchestratorConfig
    raise AttributeError(f"module 'src.orchestrator' has no attribute '{name}'")


__all__ = [
    "Orchestrator",
    "AgentManager",
    "ContainerStatus",
    "LLMProxy",
    "ProxyConfig",
    "create_orchestrator_app",
    "RepoOrchestrator",
    "RepoOrchestratorConfig",
]
