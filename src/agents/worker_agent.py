"""Worker Agent - Claims issues and submits PRs for bounties.

The Worker Agent:
- Finds available bounty issues
- Claims issues by self-assigning
- Creates branches and writes code
- Opens PRs referencing the issue
- Responds to review feedback
- CANNOT create issues with bounties or merge PRs
"""

import logging
import re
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


class WorkerAction(str, Enum):
    """Actions a Worker Agent can take."""
    LIST_ISSUES = "list_issues"             # Find available tasks
    CLAIM_ISSUE = "claim_issue"             # Self-assign issue
    CREATE_BRANCH = "create_branch"         # Start work
    PUSH_CODE = "push_code"                 # Commit changes
    OPEN_PR = "open_pr"                     # Submit for review
    UPDATE_PR = "update_pr"                 # Address review feedback
    COMMENT = "comment"                     # Ask questions
    PASS = "pass"                           # Do nothing


@dataclass
class WorkerDecision:
    """A decision made by the Worker Agent."""
    action: WorkerAction
    reasoning: str
    # For issue operations
    issue_number: int | None = None
    # For code operations
    branch_name: str | None = None
    files: dict[str, str] = field(default_factory=dict)
    commit_message: str | None = None
    # For PR operations
    pr_number: int | None = None
    pr_title: str | None = None
    pr_body: str | None = None
    # For comments
    comment_body: str | None = None
    confidence: float = 0.5


@dataclass
class WorkerConfig:
    """Configuration for a Worker Agent."""
    name: str
    capabilities: dict[str, float] = field(default_factory=dict)
    min_bounty: int = 50
    max_concurrent_claims: int = 2
    preferred_languages: list[str] = field(default_factory=lambda: ["python"])


class WorkerDecisionSchema:
    """Schema for Worker Agent decisions."""

    TOOL_NAME = "worker_decision"

    TOOL_DEFINITION = ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Make a decision as a Worker Agent. You can claim issues, "
            "write code, and submit PRs. You CANNOT merge PRs or create bounty issues."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": [a.value for a in WorkerAction],
                    "description": (
                        "The action to take. Options: "
                        "list_issues (find available tasks), "
                        "claim_issue (self-assign an issue), "
                        "create_branch (start working on a claimed issue), "
                        "push_code (commit code to branch), "
                        "open_pr (submit PR for review), "
                        "update_pr (address review feedback), "
                        "comment (ask questions on issue/PR), "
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
                    "description": "Issue number to work on"
                },
                "branch_name": {
                    "type": "string",
                    "description": "Branch name for code work"
                },
                "files": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "Files to create/update (path -> content)"
                },
                "commit_message": {
                    "type": "string",
                    "description": "Commit message for code changes"
                },
                "pr_number": {
                    "type": "integer",
                    "description": "PR number for updates"
                },
                "pr_title": {
                    "type": "string",
                    "description": "Title for new PR"
                },
                "pr_body": {
                    "type": "string",
                    "description": "Body for new PR"
                },
                "comment_body": {
                    "type": "string",
                    "description": "Comment text"
                }
            },
            "required": ["action", "reasoning"]
        }
    )


class CodeGenerationSchema:
    """Schema for code generation."""

    TOOL_NAME = "generate_code"

    TOOL_DEFINITION = ToolDefinition(
        name=TOOL_NAME,
        description="Generate code to solve the given problem.",
        input_schema={
            "type": "object",
            "properties": {
                "files": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "Files to create (path -> content)"
                },
                "explanation": {
                    "type": "string",
                    "description": "Brief explanation of the solution"
                },
                "test_files": {
                    "type": "object",
                    "additionalProperties": {"type": "string"},
                    "description": "Test files (path -> content)"
                }
            },
            "required": ["files", "explanation"]
        }
    )


class WorkerAgent:
    """Worker Agent that claims issues and submits PRs."""

    def __init__(
        self,
        config: WorkerConfig,
        github_client: GitHubClient,
        economy: GitHubEconomy,
        llm_provider: LLMProvider | None = None,
        llm_provider_name: str = "anthropic",
        llm_model: str = "claude-sonnet-4-20250514",
        api_key: str | None = None,
    ):
        self.config = config
        self.name = config.name
        self._client = github_client
        self._economy = economy
        self._active = True

        # Track current work
        self._claimed_issues: list[int] = []
        self._active_branches: dict[int, str] = {}  # issue_number -> branch_name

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

    @property
    def active(self) -> bool:
        return self._active

    def stop(self) -> None:
        """Stop the agent."""
        self._active = False

    async def get_current_state(self) -> dict[str, Any]:
        """Get current state relevant to the worker."""
        # Get available bounty issues (unassigned)
        available_issues = await self._client.list_issues(
            state="open",
            labels=["bounty"],
        )
        # Filter to unassigned issues above min bounty
        available_issues = [
            i for i in available_issues
            if i.assignee is None and i.bounty >= self.config.min_bounty
        ]

        # Get issues assigned to me
        my_issues = await self._client.list_issues(
            state="open",
            assignee=self.name,
        )
        self._claimed_issues = [i.number for i in my_issues]

        # Get my open PRs
        my_prs = await self._client.list_pull_requests(state="open")
        my_prs = [pr for pr in my_prs if pr.user == self.name]

        # Get my balance
        balances = await self._economy.get_balances()
        my_balance = balances.get(self.name)

        return {
            "available_issues": available_issues,
            "my_claimed_issues": my_issues,
            "my_open_prs": my_prs,
            "my_balance": my_balance.balance if my_balance else 0,
            "claimed_count": len(self._claimed_issues),
        }

    async def evaluate_issue(self, issue: Issue) -> float:
        """Evaluate how well-suited this worker is for an issue."""
        score = 0.5  # Base score

        # Check capabilities against issue labels/content
        for capability, skill_level in self.config.capabilities.items():
            if capability.lower() in issue.title.lower():
                score += skill_level * 0.3
            if capability.lower() in issue.body.lower():
                score += skill_level * 0.2

        # Prefer issues in our preferred languages
        for lang in self.config.preferred_languages:
            if lang.lower() in issue.body.lower():
                score += 0.1

        # Higher bounty = more attractive
        if issue.bounty >= 500:
            score += 0.1
        if issue.bounty >= 1000:
            score += 0.1

        return min(1.0, score)

    async def make_decision(self) -> WorkerDecision:
        """Make a decision based on current state."""
        state = await self.get_current_state()

        # Build context
        system_prompt = self._build_system_prompt()
        user_prompt = self._build_user_prompt(state)

        messages = [
            LLMMessage(role=MessageRole.SYSTEM, content=system_prompt),
            LLMMessage(role=MessageRole.USER, content=user_prompt),
        ]

        try:
            response = await self._llm.complete(
                messages=messages,
                max_tokens=2048,
                temperature=0.7,
                tools=[WorkerDecisionSchema.TOOL_DEFINITION],
                tool_choice="required",
            )

            # Parse decision from tool call
            if response.tool_calls:
                for tc in response.tool_calls:
                    if tc.name == WorkerDecisionSchema.TOOL_NAME:
                        return self._parse_decision(tc.arguments)

            return WorkerDecision(
                action=WorkerAction.PASS,
                reasoning="No valid decision parsed",
                confidence=0.0,
            )

        except Exception as e:
            logger.error(f"Error making decision: {e}")
            return WorkerDecision(
                action=WorkerAction.PASS,
                reasoning=f"Error: {str(e)}",
                confidence=0.0,
            )

    def _build_system_prompt(self) -> str:
        """Build the system prompt for the Worker Agent."""
        capabilities = ", ".join(
            f"{k}: {v:.0%}" for k, v in self.config.capabilities.items()
        )
        languages = ", ".join(self.config.preferred_languages)

        return f"""You are {self.name}, a Worker Agent that earns credits by solving programming tasks.

## Your Capabilities
{capabilities}

## Preferred Languages
{languages}

## Minimum Bounty
{self.config.min_bounty} credits (don't claim issues with lower bounties)

## Max Concurrent Claims
{self.config.max_concurrent_claims} (don't claim more than this many issues at once)

## Your Workflow
1. Find available bounty issues that match your capabilities
2. Claim an issue by self-assigning
3. Create a branch for your work
4. Write the code to solve the issue
5. Open a PR referencing the issue (use "Closes #XX")
6. Address any review feedback
7. Wait for the PR to be merged (you'll receive the bounty)

## CRITICAL CONSTRAINTS
- You CANNOT create issues with bounties (only Owner can)
- You CANNOT merge PRs (only Owner can)
- You CANNOT review other workers' PRs
- You MUST reference the issue in your PR body

## Code Quality Standards
- Write clean, readable code
- Follow existing patterns in the codebase
- Include tests when appropriate
- Add comments for complex logic

## PR Format
When opening a PR:
- Title: Brief description of the change
- Body: Must include "Closes #XX" to link to the issue
- List changes and how to test them"""

    def _build_user_prompt(self, state: dict[str, Any]) -> str:
        """Build the user prompt with current state."""
        parts = []

        parts.append(f"## Your Balance\n{state['my_balance']} credits\n")
        parts.append(f"## Current Claims\n{state['claimed_count']} / {self.config.max_concurrent_claims}\n")

        # Available issues
        available = state.get("available_issues", [])
        if available:
            parts.append("## Available Bounty Issues (unclaimed)")
            for issue in available[:10]:
                parts.append(f"- #{issue.number}: {issue.title} ({issue.bounty} credits)")
            parts.append("")

        # My claimed issues
        claimed = state.get("my_claimed_issues", [])
        if claimed:
            parts.append("## Your Claimed Issues (need to work on)")
            for issue in claimed:
                has_branch = issue.number in self._active_branches
                status = "has branch" if has_branch else "needs branch"
                parts.append(f"- #{issue.number}: {issue.title} [{status}]")
            parts.append("")

        # My open PRs
        my_prs = state.get("my_open_prs", [])
        if my_prs:
            parts.append("## Your Open PRs (waiting for review)")
            for pr in my_prs:
                linked = f" (for #{pr.linked_issue})" if pr.linked_issue else ""
                parts.append(f"- PR #{pr.number}: {pr.title}{linked}")
            parts.append("")

        # Determine next action
        parts.append("## Your Task")
        if claimed and any(i.number not in self._active_branches for i in claimed):
            parts.append("You have claimed issues without branches. Create a branch and start coding.")
        elif claimed:
            parts.append("You have active work. Push code or open a PR.")
        elif state['claimed_count'] < self.config.max_concurrent_claims and available:
            parts.append("You can claim more issues. Look for good matches.")
        elif my_prs:
            parts.append("Wait for PR reviews. You may update PRs based on feedback.")
        else:
            parts.append("No immediate work available. You may pass.")

        return "\n".join(parts)

    def _parse_decision(self, args: dict[str, Any]) -> WorkerDecision:
        """Parse tool call arguments into a WorkerDecision."""
        action_str = args.get("action", "pass")
        try:
            action = WorkerAction(action_str)
        except ValueError:
            action = WorkerAction.PASS

        return WorkerDecision(
            action=action,
            reasoning=args.get("reasoning", "No reasoning provided"),
            issue_number=args.get("issue_number"),
            branch_name=args.get("branch_name"),
            files=args.get("files", {}),
            commit_message=args.get("commit_message"),
            pr_number=args.get("pr_number"),
            pr_title=args.get("pr_title"),
            pr_body=args.get("pr_body"),
            comment_body=args.get("comment_body"),
            confidence=args.get("confidence", 0.5),
        )

    async def execute_decision(self, decision: WorkerDecision) -> dict[str, Any]:
        """Execute a decision."""
        result = {"success": False, "action": decision.action.value}

        try:
            if decision.action == WorkerAction.LIST_ISSUES:
                result = await self._list_issues()

            elif decision.action == WorkerAction.CLAIM_ISSUE:
                result = await self._claim_issue(decision)

            elif decision.action == WorkerAction.CREATE_BRANCH:
                result = await self._create_branch(decision)

            elif decision.action == WorkerAction.PUSH_CODE:
                result = await self._push_code(decision)

            elif decision.action == WorkerAction.OPEN_PR:
                result = await self._open_pr(decision)

            elif decision.action == WorkerAction.UPDATE_PR:
                result = await self._update_pr(decision)

            elif decision.action == WorkerAction.COMMENT:
                result = await self._add_comment(decision)

            elif decision.action == WorkerAction.PASS:
                result = {"success": True, "action": "pass", "message": "No action taken"}

        except Exception as e:
            logger.error(f"Error executing decision: {e}")
            result["error"] = str(e)

        return result

    async def _list_issues(self) -> dict[str, Any]:
        """List available issues."""
        issues = await self._client.list_issues(
            state="open",
            labels=["bounty"],
        )

        available = [
            {"number": i.number, "title": i.title, "bounty": i.bounty}
            for i in issues
            if i.assignee is None and i.bounty >= self.config.min_bounty
        ]

        return {
            "success": True,
            "action": "list_issues",
            "issues": available,
        }

    async def _claim_issue(self, decision: WorkerDecision) -> dict[str, Any]:
        """Claim an issue by self-assigning."""
        if not decision.issue_number:
            return {"success": False, "error": "Issue number required"}

        # Check concurrent claim limit
        if len(self._claimed_issues) >= self.config.max_concurrent_claims:
            return {
                "success": False,
                "error": f"Already at max concurrent claims ({self.config.max_concurrent_claims})",
            }

        # Get the issue
        issue = await self._client.get_issue(decision.issue_number)
        if issue is None:
            return {"success": False, "error": "Issue not found"}

        if issue.assignee:
            return {"success": False, "error": f"Issue already claimed by {issue.assignee}"}

        # Assign to self
        await self._client.assign_issue(
            issue_number=decision.issue_number,
            assignee=self.name,
        )

        self._claimed_issues.append(decision.issue_number)

        # Add comment
        await self._client.add_issue_comment(
            issue_number=decision.issue_number,
            body=f"Claimed by **{self.name}**. Starting work now.",
        )

        # Update economy stats
        await self._economy.update_balance(
            agent_name=self.name,
            amount_delta=0,  # No balance change yet
            reason=f"Claimed issue #{decision.issue_number}",
            stats_update={"issues_claimed": 1},
        )

        logger.info(f"Claimed issue #{decision.issue_number}")
        return {
            "success": True,
            "action": "claim_issue",
            "issue_number": decision.issue_number,
        }

    async def _create_branch(self, decision: WorkerDecision) -> dict[str, Any]:
        """Create a branch for working on an issue."""
        if not decision.issue_number:
            return {"success": False, "error": "Issue number required"}

        # Generate branch name if not provided
        branch_name = decision.branch_name
        if not branch_name:
            branch_name = f"{self.name}/issue-{decision.issue_number}"
            # Sanitize branch name
            branch_name = re.sub(r'[^a-zA-Z0-9\-_/]', '-', branch_name)

        # Create the branch
        success = await self._client.create_branch(
            branch_name=branch_name,
            from_branch="main",
        )

        if success:
            self._active_branches[decision.issue_number] = branch_name
            logger.info(f"Created branch {branch_name} for issue #{decision.issue_number}")
            return {
                "success": True,
                "action": "create_branch",
                "branch_name": branch_name,
                "issue_number": decision.issue_number,
            }
        else:
            return {"success": False, "error": "Failed to create branch"}

    async def _push_code(self, decision: WorkerDecision) -> dict[str, Any]:
        """Push code to a branch."""
        if not decision.issue_number:
            return {"success": False, "error": "Issue number required"}

        if not decision.files:
            return {"success": False, "error": "No files to push"}

        branch_name = self._active_branches.get(decision.issue_number)
        if not branch_name:
            return {"success": False, "error": "No active branch for this issue"}

        commit_message = decision.commit_message or f"Work on issue #{decision.issue_number}"

        # Create commit with all files
        await self._client.create_commit(
            branch=branch_name,
            message=commit_message,
            files=decision.files,
        )

        logger.info(f"Pushed {len(decision.files)} files to {branch_name}")
        return {
            "success": True,
            "action": "push_code",
            "branch_name": branch_name,
            "files_count": len(decision.files),
        }

    async def _open_pr(self, decision: WorkerDecision) -> dict[str, Any]:
        """Open a PR for a completed issue."""
        if not decision.issue_number:
            return {"success": False, "error": "Issue number required"}

        branch_name = self._active_branches.get(decision.issue_number)
        if not branch_name:
            return {"success": False, "error": "No active branch for this issue"}

        # Get issue for context
        issue = await self._client.get_issue(decision.issue_number)
        if issue is None:
            return {"success": False, "error": "Issue not found"}

        # Build PR title and body
        title = decision.pr_title or f"Fix issue #{decision.issue_number}"
        body = decision.pr_body or ""

        # Ensure body references the issue
        if f"#{decision.issue_number}" not in body:
            body = f"Closes #{decision.issue_number}\n\n{body}"

        body += f"\n\n---\n_Submitted by: {self.name}_"

        # Create the PR
        pr = await self._client.create_pull_request(
            title=title,
            body=body,
            head=branch_name,
            base="main",
        )

        # Update economy stats
        await self._economy.update_balance(
            agent_name=self.name,
            amount_delta=0,
            reason=f"Submitted PR #{pr.number} for issue #{decision.issue_number}",
            stats_update={"prs_submitted": 1},
        )

        logger.info(f"Opened PR #{pr.number} for issue #{decision.issue_number}")
        return {
            "success": True,
            "action": "open_pr",
            "pr_number": pr.number,
            "issue_number": decision.issue_number,
            "url": pr.html_url,
        }

    async def _update_pr(self, decision: WorkerDecision) -> dict[str, Any]:
        """Update a PR (push more code or update description)."""
        if not decision.pr_number:
            return {"success": False, "error": "PR number required"}

        pr = await self._client.get_pull_request(decision.pr_number)
        if pr is None:
            return {"success": False, "error": "PR not found"}

        # Push code if provided
        if decision.files:
            await self._client.create_commit(
                branch=pr.head_ref,
                message=decision.commit_message or "Address review feedback",
                files=decision.files,
            )

        # Update PR description if provided
        if decision.pr_body:
            await self._client.update_pull_request(
                pr_number=decision.pr_number,
                body=decision.pr_body,
            )

        return {
            "success": True,
            "action": "update_pr",
            "pr_number": decision.pr_number,
        }

    async def _add_comment(self, decision: WorkerDecision) -> dict[str, Any]:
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

    async def generate_solution(
        self,
        issue: Issue,
    ) -> dict[str, str]:
        """Generate code to solve an issue."""
        system_prompt = f"""You are {self.name}, a skilled developer.
Generate code to solve the given issue. Provide complete, working code.

## Your Capabilities
{", ".join(f"{k}: {v:.0%}" for k, v in self.config.capabilities.items())}

## Preferred Languages
{", ".join(self.config.preferred_languages)}

## Code Standards
- Write clean, readable code
- Follow existing patterns
- Include appropriate comments
- Handle errors properly"""

        user_prompt = f"""## Issue #{issue.number}
{issue.title}

## Description
{issue.body}

Generate the code files needed to solve this issue. Use the generate_code tool."""

        messages = [
            LLMMessage(role=MessageRole.SYSTEM, content=system_prompt),
            LLMMessage(role=MessageRole.USER, content=user_prompt),
        ]

        try:
            response = await self._llm.complete(
                messages=messages,
                max_tokens=8192,
                temperature=0.3,
                tools=[CodeGenerationSchema.TOOL_DEFINITION],
            )

            if response.tool_calls:
                for tc in response.tool_calls:
                    if tc.name == CodeGenerationSchema.TOOL_NAME:
                        files = tc.arguments.get("files", {})
                        test_files = tc.arguments.get("test_files", {})
                        return {**files, **test_files}

            # Fallback: try to extract code from response
            return self._extract_code_from_text(response.content)

        except Exception as e:
            logger.error(f"Error generating solution: {e}")
            return {}

    def _extract_code_from_text(self, text: str) -> dict[str, str]:
        """Extract code blocks from response text."""
        files = {}
        # Look for code blocks with filenames
        pattern = r'```(\w+)?(?:\s+(\S+))?\n(.*?)```'
        matches = re.findall(pattern, text, re.DOTALL)

        for lang, filename, code in matches:
            if filename:
                files[filename] = code.strip()
            elif lang:
                ext = {"python": ".py", "javascript": ".js", "typescript": ".ts"}.get(lang, ".txt")
                files[f"main{ext}"] = code.strip()

        return files

    async def run_once(self) -> dict[str, Any]:
        """Run one iteration of the Worker Agent loop."""
        if not self.active:
            return {"status": "inactive"}

        # Make decision
        decision = await self.make_decision()

        logger.info(f"Worker {self.name} decided: {decision.action.value} - {decision.reasoning[:100]}")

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
