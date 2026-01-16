"""GitHub webhook handler for incoming events."""

import hashlib
import hmac
import logging
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any, Callable, Dict, List, Optional
from uuid import UUID

logger = logging.getLogger(__name__)


class WebhookEventType(str, Enum):
    """Types of webhook events we handle."""
    ISSUE_OPENED = "issues.opened"
    ISSUE_EDITED = "issues.edited"
    ISSUE_CLOSED = "issues.closed"
    ISSUE_ASSIGNED = "issues.assigned"
    ISSUE_LABELED = "issues.labeled"
    ISSUE_COMMENT = "issue_comment.created"
    PR_OPENED = "pull_request.opened"
    PR_CLOSED = "pull_request.closed"
    PR_MERGED = "pull_request.merged"
    PR_REVIEW = "pull_request_review.submitted"
    PUSH = "push"


@dataclass
class WebhookEvent:
    """Parsed webhook event."""
    type: WebhookEventType
    action: str
    repo: str
    sender: str
    timestamp: datetime
    payload: Dict[str, Any]

    # Extracted fields based on event type
    issue_number: Optional[int] = None
    pr_number: Optional[int] = None
    comment_body: Optional[str] = None
    labels: List[str] = field(default_factory=list)


@dataclass
class WebhookConfig:
    """Webhook handler configuration."""
    secret: str = ""
    allowed_repos: List[str] = field(default_factory=list)
    allowed_senders: List[str] = field(default_factory=list)  # Empty = allow all


class WebhookHandler:
    """Handle incoming GitHub webhooks."""

    def __init__(
        self,
        config: WebhookConfig | None = None,
        mapper: Any = None,  # GitHubMapper
    ):
        self.config = config or WebhookConfig()
        self._mapper = mapper
        self._handlers: Dict[WebhookEventType, List[Callable]] = {}

    def register_handler(
        self,
        event_type: WebhookEventType,
        handler: Callable,
    ) -> None:
        """Register a handler for an event type."""
        if event_type not in self._handlers:
            self._handlers[event_type] = []
        self._handlers[event_type].append(handler)

    def verify_signature(
        self,
        payload: bytes,
        signature: str,
    ) -> bool:
        """Verify the webhook signature."""
        if not self.config.secret:
            return True  # No secret configured

        if not signature.startswith("sha256="):
            return False

        expected = "sha256=" + hmac.new(
            self.config.secret.encode(),
            payload,
            hashlib.sha256,
        ).hexdigest()

        return hmac.compare_digest(signature, expected)

    def parse_event(
        self,
        event_type: str,
        payload: Dict[str, Any],
    ) -> Optional[WebhookEvent]:
        """Parse a webhook payload into an event."""
        action = payload.get("action", "")
        full_type = f"{event_type}.{action}" if action else event_type

        # Map to our event types
        event_type_map = {
            "issues.opened": WebhookEventType.ISSUE_OPENED,
            "issues.edited": WebhookEventType.ISSUE_EDITED,
            "issues.closed": WebhookEventType.ISSUE_CLOSED,
            "issues.assigned": WebhookEventType.ISSUE_ASSIGNED,
            "issues.labeled": WebhookEventType.ISSUE_LABELED,
            "issue_comment.created": WebhookEventType.ISSUE_COMMENT,
            "pull_request.opened": WebhookEventType.PR_OPENED,
            "pull_request.closed": WebhookEventType.PR_CLOSED,
            "pull_request_review.submitted": WebhookEventType.PR_REVIEW,
            "push": WebhookEventType.PUSH,
        }

        mapped_type = event_type_map.get(full_type)
        if mapped_type is None:
            logger.debug(f"Ignoring event type: {full_type}")
            return None

        # Extract common fields
        repo = payload.get("repository", {}).get("full_name", "")
        sender = payload.get("sender", {}).get("login", "")

        # Validate repo
        if self.config.allowed_repos and repo not in self.config.allowed_repos:
            logger.warning(f"Event from unauthorized repo: {repo}")
            return None

        # Validate sender
        if self.config.allowed_senders and sender not in self.config.allowed_senders:
            logger.warning(f"Event from unauthorized sender: {sender}")
            return None

        event = WebhookEvent(
            type=mapped_type,
            action=action,
            repo=repo,
            sender=sender,
            timestamp=datetime.utcnow(),
            payload=payload,
        )

        # Extract type-specific fields
        if "issue" in payload:
            event.issue_number = payload["issue"].get("number")
            event.labels = [
                label.get("name", "")
                for label in payload["issue"].get("labels", [])
            ]

        if "pull_request" in payload:
            event.pr_number = payload["pull_request"].get("number")
            # Check if PR was merged
            if action == "closed" and payload["pull_request"].get("merged"):
                event.type = WebhookEventType.PR_MERGED

        if "comment" in payload:
            event.comment_body = payload["comment"].get("body", "")

        return event

    async def handle(
        self,
        event_type: str,
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Handle an incoming webhook event."""
        event = self.parse_event(event_type, payload)
        if event is None:
            return {"status": "ignored", "reason": "unknown or unauthorized event"}

        handlers = self._handlers.get(event.type, [])
        if not handlers:
            return {"status": "no_handlers", "event_type": event.type.value}

        results = []
        for handler in handlers:
            try:
                result = await handler(event)
                results.append({"handler": handler.__name__, "result": result})
            except Exception as e:
                logger.error(f"Handler {handler.__name__} failed: {e}")
                results.append({"handler": handler.__name__, "error": str(e)})

        return {
            "status": "processed",
            "event_type": event.type.value,
            "results": results,
        }


class MarketWebhookHandlers:
    """Default webhook handlers for the market system."""

    def __init__(
        self,
        market_controller: Any = None,  # MarketController
        mapper: Any = None,  # GitHubMapper
    ):
        self._market = market_controller
        self._mapper = mapper

    async def handle_external_issue_created(
        self,
        event: WebhookEvent,
    ) -> Dict[str, Any]:
        """Handle an externally created issue as a potential problem."""
        # Check if this issue was created by our system
        if self._mapper:
            mapping = await self._mapper.get_mapping_by_github(
                event.repo,
                event.issue_number,
            )
            if mapping:
                return {"status": "internal_issue", "mapping": str(mapping.entity_id)}

        # Parse issue for problem details
        issue = event.payload.get("issue", {})
        title = issue.get("title", "")
        body = issue.get("body", "")

        # Look for bounty in title or body
        import re
        bounty_match = re.search(r"\[?[Bb]ounty[:\s]*(\d+)\]?", title + " " + body)
        bounty = int(bounty_match.group(1)) if bounty_match else 0

        if bounty == 0:
            return {"status": "no_bounty", "issue": event.issue_number}

        # This could create a problem in the market from an external issue
        # For now, just log it
        logger.info(f"External issue with bounty {bounty}: #{event.issue_number}")

        return {
            "status": "external_bounty_detected",
            "bounty": bounty,
            "issue": event.issue_number,
        }

    async def handle_issue_assigned(
        self,
        event: WebhookEvent,
    ) -> Dict[str, Any]:
        """Handle issue assignment as potential claim."""
        if not self._mapper:
            return {"status": "no_mapper"}

        mapping = await self._mapper.get_mapping_by_github(
            event.repo,
            event.issue_number,
        )
        if mapping is None:
            return {"status": "not_tracked"}

        assignee = event.payload.get("assignee", {}).get("login", "")
        if not assignee:
            return {"status": "no_assignee"}

        # Look up agent by GitHub username
        # This would need integration with the agent registry
        logger.info(f"Issue #{event.issue_number} assigned to {assignee}")

        return {
            "status": "assignment_noted",
            "problem_id": str(mapping.entity_id),
            "assignee": assignee,
        }

    async def handle_pr_closed(
        self,
        event: WebhookEvent,
    ) -> Dict[str, Any]:
        """Handle PR closed/merged events."""
        if not self._mapper:
            return {"status": "no_mapper"}

        mapping = await self._mapper.get_mapping_by_github(
            event.repo,
            event.pr_number,
        )
        if mapping is None:
            return {"status": "not_tracked"}

        if mapping.entity_type != "solution":
            return {"status": "not_solution"}

        was_merged = event.type == WebhookEventType.PR_MERGED

        logger.info(
            f"PR #{event.pr_number} {'merged' if was_merged else 'closed'} "
            f"for solution {mapping.entity_id}"
        )

        # The solution acceptance should be handled by the market controller
        # This webhook just confirms the GitHub side is synced

        return {
            "status": "pr_closed",
            "merged": was_merged,
            "solution_id": str(mapping.entity_id),
        }

    async def handle_comment(
        self,
        event: WebhookEvent,
    ) -> Dict[str, Any]:
        """Handle comments for potential commands or reactions."""
        comment = event.comment_body or ""

        # Check for command comments (e.g., /approve, /reject)
        if comment.startswith("/"):
            command = comment.split()[0][1:]  # Remove leading /
            args = comment.split()[1:] if len(comment.split()) > 1 else []

            return {
                "status": "command_detected",
                "command": command,
                "args": args,
                "issue": event.issue_number,
                "sender": event.sender,
            }

        return {"status": "regular_comment"}

    def get_all_handlers(self) -> Dict[WebhookEventType, Callable]:
        """Get all handlers as a dict."""
        return {
            WebhookEventType.ISSUE_OPENED: self.handle_external_issue_created,
            WebhookEventType.ISSUE_ASSIGNED: self.handle_issue_assigned,
            WebhookEventType.PR_CLOSED: self.handle_pr_closed,
            WebhookEventType.PR_MERGED: self.handle_pr_closed,
            WebhookEventType.ISSUE_COMMENT: self.handle_comment,
        }

    def register_all(self, handler: WebhookHandler) -> None:
        """Register all handlers with a WebhookHandler."""
        for event_type, callback in self.get_all_handlers().items():
            handler.register_handler(event_type, callback)
