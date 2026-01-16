"""GitHub integration for the agent market economy."""

from .sync import GitHubSync, SyncConfig
from .webhooks import WebhookHandler, WebhookEvent
from .mapping import GitHubMapper, EntityMapping
from .client import GitHubClient, GitHubConfig, Issue, PullRequest, FileContent
from .economy import GitHubEconomy, AgentBalance, Escrow

__all__ = [
    "GitHubSync",
    "SyncConfig",
    "WebhookHandler",
    "WebhookEvent",
    "GitHubMapper",
    "EntityMapping",
    "GitHubClient",
    "GitHubConfig",
    "Issue",
    "PullRequest",
    "FileContent",
    "GitHubEconomy",
    "AgentBalance",
    "Escrow",
]
