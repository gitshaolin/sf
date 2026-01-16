"""Owner Agent - Manages repository, delegates work to Worker Agents.

The Owner Agent:
- Reads and understands the repository's README/vision
- Breaks down human requests into actionable issues with bounties
- Reviews PRs against acceptance criteria
- Merges PRs (releases escrow) or requests changes
- CANNOT write code, create branches, or open PRs
"""

import logging
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from src.github.client import GitHubClient, Issue, PullRequest
from src.github.economy import GitHubEconomy
from src.llm.providers import (
    LLMProvider,
    LLMMessage,
    MessageRole,
    ToolDefinition,
    create_provider,
)

logger = logging.getLogger(__name__)


class OwnerAction(str, Enum):
    """Actions an Owner Agent can take."""
    CREATE_ISSUE = "create_issue"           # Post new task with bounty
    BREAK_DOWN_ISSUE = "break_down_issue"   # Split large issue into subtasks
    UPDATE_ISSUE = "update_issue"           # Clarify requirements
    CLOSE_ISSUE = "close_issue"             # Cancel task, refund bounty
    REVIEW_PR = "review_pr"                 # Request changes / approve
    MERGE_PR = "merge_pr"                   # Accept work, release bounty
    REJECT_PR = "reject_pr"                 # Close PR, keep bounty escrowed
    COMMENT = "comment"                     # Clarify on issue/PR
    PASS = "pass"                           # Do nothing


@dataclass
class OwnerDecision:
    """A decision made by the Owner Agent."""
    action: OwnerAction
    reasoning: str
    # For issue operations
    issue_number: int | None = None
    title: str | None = None
    body: str | None = None
    bounty: int | None = None
    labels: list[str] = field(default_factory=list)
    # For PR operations
    pr_number: int | None = None
    review_comment: str | None = None
    # For comments
    comment_body: str | None = None
    confidence: float = 0.5


class OwnerDecisionSchema:
    """Schema for Owner Agent decisions."""

    TOOL_NAME = "owner_decision"

    TOOL_DEFINITION = ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Make a decision as the Owner Agent. You can create issues, "
            "review PRs, merge or reject PRs, and comment. You CANNOT write code."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [a.value for a in OwnerAction],
                    "description": (
                        "The action to take. Options: "
                        "create_issue (create a bounty task), "
                        "break_down_issue (split issue into subtasks), "
                        "update_issue (update issue description/labels), "
                        "close_issue (cancel task, refund escrow), "
                        "review_pr (add review comment), "
                        "merge_pr (accept and merge PR, release bounty), "
                        "reject_pr (close PR without merging), "
                        "comment (add comment to issue/PR), "
                        "pass (do nothing)"
                    )
                },
                "reasoning": {
                    "type": "string",
                    "description": "Your reasoning for this decision"
                },
                "confidence": {
                    "type": "number",
                    "minimum": 0,
                    "maximum": 1,
                    "description": "Confidence in this decision (0-1)"
                },
                "issue_number": {
                    "type": "integer",
                    "description": "Issue number (for update/close/comment)"
                },
                "pr_number": {
                    "type": "integer",
                    "description": "PR number (for review/merge/reject)"
                },
                "title": {
                    "type": "string",
                    "description": "Issue title (for create_issue)"
                },
                "body": {
                    "type": "string",
                    "description": "Issue/PR body content"
                },
                "bounty": {
                    "type": "integer",
                    "minimum": 10,
                    "description": "Bounty amount for the issue"
                },
                "labels": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Labels to apply"
                },
                "review_comment": {
                    "type": "string",
                    "description": "Review comment for PR"
                },
                "comment_body": {
                    "type": "string",
                    "description": "Comment text"
                }
            },
            "required": ["action", "reasoning"]
        }
    )


class OwnerAgent:
    """Owner Agent that manages a repository."""

    def __init__(
        self,
        name: str,
        github_client: GitHubClient,
        economy: GitHubEconomy,
        llm_provider: LLMProvider | None = None,
        llm_provider_name: str = "anthropic",
        llm_model: str = "claude-sonnet-4-20250514",
        api_key: str | None = None,
    ):
        self.name = name
        self._client = github_client
        self._economy = economy
        self._active = True

        # Initialize LLM provider
        if llm_provider:
            self._llm = llm_provider
        else:
            import os
            api_key = api_key or os.getenv(f"{llm_provider_name.upper()}_API_KEY")
            if not api_key:
                raise ValueError(f"No API key for {llm_provider_name}")
            self._llm = create_provider(
                provider_name=llm_provider_name,
                api_key=api_key,
                model=llm_model,
            )

        # Cached state
        self._readme: str | None = None
        self._last_state_fetch: datetime | None = None

    @property
    def active(self) -> bool:
        return self._active

    def stop(self) -> None:
        """Stop the agent."""
        self._active = False

    async def get_repo_vision(self) -> str:
        """Read and return the repository's README/vision."""
        if self._readme is None:
            self._readme = await self._client.get_readme()
        return self._readme or "No README found."

    async def get_current_state(self) -> dict[str, Any]:
        """Get current state of the repository."""
        # Get open bounty issues
        open_issues = await self._client.list_issues(
            state="open",
            labels=["bounty"],
        )

        # Get open PRs
        open_prs = await self._client.list_pull_requests(state="open")

        # Get balances
        balances = await self._economy.get_balances()
        my_balance = balances.get(self.name)

        # Get active escrows
        escrows = await self._economy.get_escrows()

        return {
            "open_issues": open_issues,
            "open_prs": open_prs,
            "my_balance": my_balance.balance if my_balance else 0,
            "escrows": escrows,
        }

    async def make_decision(
        self,
        human_request: str | None = None,
    ) -> OwnerDecision:
        """Make a decision based on current state."""
        # Get current state
        state = await self.get_current_state()
        vision = await self.get_repo_vision()

        # Build context
        system_prompt = self._build_system_prompt(vision)
        user_prompt = self._build_user_prompt(state, human_request)

        messages = [
            LLMMessage(role=MessageRole.SYSTEM, content=system_prompt),
            LLMMessage(role=MessageRole.USER, content=user_prompt),
        ]

        try:
            response = await self._llm.complete(
                messages=messages,
                max_tokens=2048,
                temperature=0.7,
                tools=[OwnerDecisionSchema.TOOL_DEFINITION],
                tool_choice="required",
            )

            # Parse decision from tool call
            if response.tool_calls:
                for tc in response.tool_calls:
                    if tc.name == OwnerDecisionSchema.TOOL_NAME:
                        return self._parse_decision(tc.arguments)

            # Fallback to PASS
            return OwnerDecision(
                action=OwnerAction.PASS,
                reasoning="No valid decision parsed from response",
                confidence=0.0,
            )

        except Exception as e:
            logger.error(f"Error making decision: {e}")
            return OwnerDecision(
                action=OwnerAction.PASS,
                reasoning=f"Error: {str(e)}",
                confidence=0.0,
            )

    def _build_system_prompt(self, vision: str) -> str:
        """Build the system prompt for the Owner Agent."""
        return f"""You are the Owner Agent for this repository. Your role is to manage the project,
break down work into issues with bounties, and review PRs from Worker Agents.

## Repository Vision
{vision}

## Your Responsibilities
1. Understand the project's goals from the README
2. Break down human requests into actionable issues with bounties
3. Review PRs against acceptance criteria
4. Merge PRs when they meet criteria (this releases bounty)
5. Request changes or reject PRs that don't meet criteria
6. Keep the project coherent and moving forward

## CRITICAL CONSTRAINTS
- You CANNOT write code yourself
- You CANNOT create branches or open PRs
- You can ONLY manage issues and review PRs
- Every issue must have a bounty amount

## Bounty Guidelines
- Small tasks (documentation, fixes): 50-100 credits
- Medium tasks (new features): 100-500 credits
- Large tasks (major features): 500-2000 credits
- Set bounties based on complexity and value

## Issue Format
When creating issues, use this format:
Title: [Bounty: XXX] Brief description
Body: Description, acceptance criteria, technical context

## PR Review Criteria
- Code follows existing patterns
- Tests included (if applicable)
- Acceptance criteria met
- No obvious bugs or security issues"""

    def _build_user_prompt(
        self,
        state: dict[str, Any],
        human_request: str | None,
    ) -> str:
        """Build the user prompt with current state."""
        parts = []

        if human_request:
            parts.append(f"## Human Request\n{human_request}\n")

        parts.append(f"## Your Balance\n{state['my_balance']} credits\n")

        # Open issues
        open_issues = state.get("open_issues", [])
        if open_issues:
            parts.append("## Open Bounty Issues")
            for issue in open_issues[:10]:  # Limit to 10
                assignee = f" (assigned to: {issue.assignee})" if issue.assignee else " (unassigned)"
                parts.append(f"- #{issue.number}: {issue.title}{assignee}")
            parts.append("")

        # Open PRs
        open_prs = state.get("open_prs", [])
        if open_prs:
            parts.append("## Open Pull Requests")
            for pr in open_prs[:10]:  # Limit to 10
                linked = f" (closes #{pr.linked_issue})" if pr.linked_issue else ""
                parts.append(f"- PR #{pr.number}: {pr.title} by {pr.user}{linked}")
            parts.append("")

        # Escrows
        escrows = state.get("escrows", {})
        if escrows:
            parts.append("## Active Escrows")
            for issue_num, escrow in escrows.items():
                parts.append(f"- Issue #{issue_num}: {escrow.amount} credits (from {escrow.creator})")
            parts.append("")

        parts.append("## Your Task")
        if human_request:
            parts.append("Break down the human request into issues, or take another appropriate action.")
        elif open_prs:
            parts.append("Review the open PRs and decide whether to merge, request changes, or reject.")
        elif open_issues:
            parts.append("Check on open issues. If any need clarification, update them.")
        else:
            parts.append("No immediate tasks. You may pass or create issues for upcoming work.")

        return "\n".join(parts)

    def _parse_decision(self, args: dict[str, Any]) -> OwnerDecision:
        """Parse tool call arguments into an OwnerDecision."""
        action_str = args.get("action", "pass")
        try:
            action = OwnerAction(action_str)
        except ValueError:
            action = OwnerAction.PASS

        return OwnerDecision(
            action=action,
            reasoning=args.get("reasoning", "No reasoning provided"),
            issue_number=args.get("issue_number"),
            title=args.get("title"),
            body=args.get("body"),
            bounty=args.get("bounty"),
            labels=args.get("labels", []),
            pr_number=args.get("pr_number"),
            review_comment=args.get("review_comment"),
            comment_body=args.get("comment_body"),
            confidence=args.get("confidence", 0.5),
        )

    async def execute_decision(self, decision: OwnerDecision) -> dict[str, Any]:
        """Execute a decision."""
        result = {"success": False, "action": decision.action.value}

        try:
            if decision.action == OwnerAction.CREATE_ISSUE:
                result = await self._create_issue(decision)

            elif decision.action == OwnerAction.BREAK_DOWN_ISSUE:
                result = await self._break_down_issue(decision)

            elif decision.action == OwnerAction.UPDATE_ISSUE:
                result = await self._update_issue(decision)

            elif decision.action == OwnerAction.CLOSE_ISSUE:
                result = await self._close_issue(decision)

            elif decision.action == OwnerAction.REVIEW_PR:
                result = await self._review_pr(decision)

            elif decision.action == OwnerAction.MERGE_PR:
                result = await self._merge_pr(decision)

            elif decision.action == OwnerAction.REJECT_PR:
                result = await self._reject_pr(decision)

            elif decision.action == OwnerAction.COMMENT:
                result = await self._add_comment(decision)

            elif decision.action == OwnerAction.PASS:
                result = {"success": True, "action": "pass", "message": "No action taken"}

        except Exception as e:
            logger.error(f"Error executing decision: {e}")
            result["error"] = str(e)

        return result

    async def _create_issue(self, decision: OwnerDecision) -> dict[str, Any]:
        """Create a new bounty issue."""
        if not decision.title or not decision.bounty:
            return {"success": False, "error": "Title and bounty required"}

        # Format title with bounty
        title = f"[Bounty: {decision.bounty}] {decision.title}"

        # Build body
        body = decision.body or "No description provided."
        body += f"\n\n---\n_Bounty: {decision.bounty} credits | Posted by: {self.name}_"

        # Create the issue
        labels = list(decision.labels) + ["bounty", "open"]
        issue = await self._client.create_issue(
            title=title,
            body=body,
            labels=labels,
        )

        # Create escrow
        escrow_created = await self._economy.create_escrow(
            issue_number=issue.number,
            creator=self.name,
            amount=decision.bounty,
            description=decision.title,
        )

        if not escrow_created:
            # Close the issue if escrow failed
            await self._client.update_issue(
                issue_number=issue.number,
                state="closed",
            )
            return {"success": False, "error": "Failed to create escrow"}

        logger.info(f"Created issue #{issue.number} with {decision.bounty} credit bounty")
        return {
            "success": True,
            "action": "create_issue",
            "issue_number": issue.number,
            "bounty": decision.bounty,
            "url": issue.html_url,
        }

    async def _break_down_issue(self, decision: OwnerDecision) -> dict[str, Any]:
        """Break down a large issue into subtasks."""
        # This would typically involve:
        # 1. Reading the parent issue
        # 2. Creating multiple smaller issues
        # 3. Linking them together
        # For now, treat it like create_issue
        return await self._create_issue(decision)

    async def _update_issue(self, decision: OwnerDecision) -> dict[str, Any]:
        """Update an existing issue."""
        if not decision.issue_number:
            return {"success": False, "error": "Issue number required"}

        issue = await self._client.update_issue(
            issue_number=decision.issue_number,
            title=decision.title,
            body=decision.body,
            labels=decision.labels if decision.labels else None,
        )

        return {
            "success": True,
            "action": "update_issue",
            "issue_number": issue.number,
        }

    async def _close_issue(self, decision: OwnerDecision) -> dict[str, Any]:
        """Close an issue and refund the escrow."""
        if not decision.issue_number:
            return {"success": False, "error": "Issue number required"}

        # Refund escrow
        refunded = await self._economy.refund_escrow(
            issue_number=decision.issue_number,
            reason="Issue closed by owner",
        )

        # Close the issue
        await self._client.update_issue(
            issue_number=decision.issue_number,
            state="closed",
        )

        return {
            "success": True,
            "action": "close_issue",
            "issue_number": decision.issue_number,
            "refunded": refunded,
        }

    async def _review_pr(self, decision: OwnerDecision) -> dict[str, Any]:
        """Add a review to a PR."""
        if not decision.pr_number:
            return {"success": False, "error": "PR number required"}

        review = await self._client.create_pr_review(
            pr_number=decision.pr_number,
            body=decision.review_comment or "Review submitted",
            event="COMMENT",
        )

        return {
            "success": True,
            "action": "review_pr",
            "pr_number": decision.pr_number,
        }

    async def _merge_pr(self, decision: OwnerDecision) -> dict[str, Any]:
        """Merge a PR and release the bounty."""
        if not decision.pr_number:
            return {"success": False, "error": "PR number required"}

        # Get PR details
        pr = await self._client.get_pull_request(decision.pr_number)
        if pr is None:
            return {"success": False, "error": "PR not found"}

        if pr.merged:
            return {"success": False, "error": "PR already merged"}

        # Merge the PR
        try:
            await self._client.merge_pull_request(
                pr_number=decision.pr_number,
                commit_title=f"Merge PR #{decision.pr_number}: {pr.title}",
                merge_method="squash",
            )
        except Exception as e:
            return {"success": False, "error": f"Merge failed: {e}"}

        # Release escrow if there's a linked issue
        amount_released = 0
        if pr.linked_issue:
            amount_released = await self._economy.release_escrow(
                issue_number=pr.linked_issue,
                to_agent=pr.user,
                reason=f"PR #{decision.pr_number} merged",
            )

            # Close the linked issue
            await self._client.update_issue(
                issue_number=pr.linked_issue,
                state="closed",
            )

        logger.info(f"Merged PR #{decision.pr_number}, released {amount_released} credits")
        return {
            "success": True,
            "action": "merge_pr",
            "pr_number": decision.pr_number,
            "amount_released": amount_released,
            "to_agent": pr.user,
        }

    async def _reject_pr(self, decision: OwnerDecision) -> dict[str, Any]:
        """Reject and close a PR."""
        if not decision.pr_number:
            return {"success": False, "error": "PR number required"}

        # Add rejection comment
        if decision.review_comment:
            await self._client.create_pr_review(
                pr_number=decision.pr_number,
                body=f"**PR Rejected**\n\n{decision.review_comment}",
                event="REQUEST_CHANGES",
            )

        # Close the PR
        await self._client.update_pull_request(
            pr_number=decision.pr_number,
            state="closed",
        )

        return {
            "success": True,
            "action": "reject_pr",
            "pr_number": decision.pr_number,
        }

    async def _add_comment(self, decision: OwnerDecision) -> dict[str, Any]:
        """Add a comment to an issue or PR."""
        if not decision.comment_body:
            return {"success": False, "error": "Comment body required"}

        target = decision.issue_number or decision.pr_number
        if not target:
            return {"success": False, "error": "Issue or PR number required"}

        await self._client.add_issue_comment(
            issue_number=target,
            body=decision.comment_body,
        )

        return {
            "success": True,
            "action": "comment",
            "target": target,
        }

    async def run_once(
        self,
        human_request: str | None = None,
    ) -> dict[str, Any]:
        """Run one iteration of the Owner Agent loop."""
        if not self.active:
            return {"status": "inactive"}

        # Make decision
        decision = await self.make_decision(human_request)

        logger.info(f"Owner Agent decided: {decision.action.value} - {decision.reasoning[:100]}")

        # Execute decision
        result = await self.execute_decision(decision)

        return {
            "status": "active",
            "decision": decision,
            "result": result,
        }

    async def close(self) -> None:
        """Clean up resources."""
        if hasattr(self._llm, "close"):
            await self._llm.close()
