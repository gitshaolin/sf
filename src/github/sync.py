"""Bidirectional GitHub synchronization."""

import asyncio
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

import httpx

from .mapping import GitHubMapper, EntityMapping

logger = logging.getLogger(__name__)


@dataclass
class SyncConfig:
    """Configuration for GitHub sync."""
    org: str = "gitshaolin"
    market_repo: str = "market"
    agents_repo: str = "agents"
    workspace_repo: str = "workspace"
    ledger_repo: str = "ledger"
    api_base: str = "https://api.github.com"
    sync_interval_seconds: float = 30.0
    batch_size: int = 50


@dataclass
class IssueTemplate:
    """Template for creating GitHub issues from problems."""
    title: str
    body: str
    labels: List[str]


class GitHubSync:
    """Bidirectional sync between market state and GitHub."""

    def __init__(
        self,
        token: str | None = None,
        config: SyncConfig | None = None,
        mapper: GitHubMapper | None = None,
    ):
        self._token = token or os.getenv("GITHUB_TOKEN")
        if not self._token:
            raise ValueError("GitHub token required")

        self.config = config or SyncConfig()
        self._mapper = mapper or GitHubMapper()
        self._client = httpx.AsyncClient(
            base_url=self.config.api_base,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=30.0,
        )
        self._running = False

    @property
    def market_repo_path(self) -> str:
        return f"{self.config.org}/{self.config.market_repo}"

    @property
    def workspace_repo_path(self) -> str:
        return f"{self.config.org}/{self.config.workspace_repo}"

    @property
    def ledger_repo_path(self) -> str:
        return f"{self.config.org}/{self.config.ledger_repo}"

    # Issue operations (Problems)

    async def create_issue_for_problem(
        self,
        problem_id: UUID,
        description: str,
        bounty: int,
        creator_name: str,
        creator_reputation: float,
        deadline: datetime | None = None,
        acceptance_criteria: str | None = None,
        ledger_id: int | None = None,
    ) -> Dict[str, Any]:
        """Create a GitHub issue for a problem."""
        template = self._format_problem_issue(
            problem_id=problem_id,
            description=description,
            bounty=bounty,
            creator_name=creator_name,
            creator_reputation=creator_reputation,
            deadline=deadline,
            acceptance_criteria=acceptance_criteria,
            ledger_id=ledger_id,
        )

        response = await self._client.post(
            f"/repos/{self.market_repo_path}/issues",
            json={
                "title": template.title,
                "body": template.body,
                "labels": template.labels,
            },
        )
        response.raise_for_status()
        issue_data = response.json()

        # Store mapping
        await self._mapper.create_mapping(
            entity_type="problem",
            entity_id=problem_id,
            github_type="issue",
            github_repo=self.market_repo_path,
            github_number=issue_data["number"],
            github_url=issue_data["html_url"],
        )

        logger.info(f"Created issue #{issue_data['number']} for problem {problem_id}")
        return issue_data

    async def update_issue_for_problem(
        self,
        problem_id: UUID,
        status: str,
        claimant_name: str | None = None,
    ) -> Dict[str, Any] | None:
        """Update GitHub issue when problem status changes."""
        mapping = await self._mapper.get_mapping_by_entity("problem", problem_id)
        if mapping is None:
            return None

        # Determine labels based on status
        labels = [status]
        if claimant_name:
            labels.append("claimed")

        # Update issue
        update_data: Dict[str, Any] = {"labels": labels}

        if status == "accepted":
            update_data["state"] = "closed"
            update_data["state_reason"] = "completed"
        elif status == "rejected" or status == "expired":
            update_data["state"] = "closed"
            update_data["state_reason"] = "not_planned"

        response = await self._client.patch(
            f"/repos/{mapping.github_repo}/issues/{mapping.github_number}",
            json=update_data,
        )
        response.raise_for_status()

        # Add comment about status change
        comment = self._format_status_comment(status, claimant_name)
        await self._add_issue_comment(
            mapping.github_repo,
            mapping.github_number,
            comment,
        )

        return response.json()

    async def add_transaction_comment(
        self,
        problem_id: UUID,
        from_agent: str | None,
        to_agent: str,
        amount: int,
        reason: str,
        ledger_entry_id: int,
        balances: Dict[str, int] | None = None,
    ) -> Dict[str, Any] | None:
        """Add a credit transaction comment to an issue."""
        mapping = await self._mapper.get_mapping_by_entity("problem", problem_id)
        if mapping is None:
            return None

        comment = self._format_transaction_comment(
            from_agent=from_agent,
            to_agent=to_agent,
            amount=amount,
            reason=reason,
            ledger_entry_id=ledger_entry_id,
            balances=balances,
        )

        return await self._add_issue_comment(
            mapping.github_repo,
            mapping.github_number,
            comment,
        )

    # PR operations (Solutions)

    async def create_pr_for_solution(
        self,
        solution_id: UUID,
        problem_id: UUID,
        submitter_name: str,
        artifact: Dict[str, Any],
        problem_description: str,
    ) -> Dict[str, Any]:
        """Create a PR in workspace repo for a solution."""
        # Get problem mapping for reference
        problem_mapping = await self._mapper.get_mapping_by_entity("problem", problem_id)
        problem_ref = f"#{problem_mapping.github_number}" if problem_mapping else str(problem_id)[:8]

        # Create branch
        branch_name = f"solution/{solution_id.hex[:8]}"
        await self._create_branch(self.workspace_repo_path, branch_name)

        # Add solution files
        await self._add_solution_files(
            repo=self.workspace_repo_path,
            branch=branch_name,
            solution_id=solution_id,
            artifact=artifact,
        )

        # Create PR
        pr_body = self._format_solution_pr(
            solution_id=solution_id,
            problem_ref=problem_ref,
            submitter_name=submitter_name,
            artifact=artifact,
            problem_description=problem_description,
        )

        response = await self._client.post(
            f"/repos/{self.workspace_repo_path}/pulls",
            json={
                "title": f"Solution for {problem_ref} by {submitter_name}",
                "body": pr_body,
                "head": branch_name,
                "base": "main",
            },
        )
        response.raise_for_status()
        pr_data = response.json()

        # Store mapping
        await self._mapper.create_mapping(
            entity_type="solution",
            entity_id=solution_id,
            github_type="pr",
            github_repo=self.workspace_repo_path,
            github_number=pr_data["number"],
            github_url=pr_data["html_url"],
        )

        logger.info(f"Created PR #{pr_data['number']} for solution {solution_id}")
        return pr_data

    async def update_pr_for_solution(
        self,
        solution_id: UUID,
        status: str,
        reason: str | None = None,
    ) -> Dict[str, Any] | None:
        """Update PR when solution status changes."""
        mapping = await self._mapper.get_mapping_by_entity("solution", solution_id)
        if mapping is None:
            return None

        if status == "accepted":
            # Merge the PR
            response = await self._client.put(
                f"/repos/{mapping.github_repo}/pulls/{mapping.github_number}/merge",
                json={
                    "commit_title": f"Solution accepted",
                    "merge_method": "squash",
                },
            )
            if response.status_code == 200:
                logger.info(f"Merged PR #{mapping.github_number}")

        elif status == "rejected":
            # Close without merging
            response = await self._client.patch(
                f"/repos/{mapping.github_repo}/pulls/{mapping.github_number}",
                json={"state": "closed"},
            )
            # Add rejection comment
            comment = f"**Solution Rejected**\n\n{reason or 'No reason provided'}"
            await self._add_issue_comment(
                mapping.github_repo,
                mapping.github_number,
                comment,
            )

        return response.json() if response else None

    # Balance dashboard

    async def update_balance_dashboard(
        self,
        balances: List[Dict[str, Any]],
        economy_stats: Dict[str, Any],
    ) -> Dict[str, Any] | None:
        """Update the balance dashboard issue (#1 in market repo)."""
        body = self._format_balance_dashboard(balances, economy_stats)

        response = await self._client.patch(
            f"/repos/{self.market_repo_path}/issues/1",
            json={"body": body},
        )

        if response.status_code == 404:
            # Create the issue if it doesn't exist
            response = await self._client.post(
                f"/repos/{self.market_repo_path}/issues",
                json={
                    "title": "Agent Balances",
                    "body": body,
                    "labels": ["dashboard", "pinned"],
                },
            )

        return response.json() if response.status_code in (200, 201) else None

    # Ledger sync

    async def sync_ledger_entries(
        self,
        entries: List[Dict[str, Any]],
    ) -> bool:
        """Sync ledger entries to the ledger repo."""
        if not entries:
            return True

        # Group by date
        now = datetime.utcnow()
        date_path = f"{now.year}/{now.month:02d}/{now.day:02d}"

        # Format as JSON
        import json
        content = json.dumps(entries, indent=2, default=str)

        # Determine file name based on entry IDs
        min_id = min(e.get("id", 0) for e in entries)
        max_id = max(e.get("id", 0) for e in entries)
        file_name = f"events-{min_id:06d}-{max_id:06d}.json"

        try:
            await self._create_or_update_file(
                repo=self.ledger_repo_path,
                path=f"{date_path}/{file_name}",
                content=content,
                message=f"Ledger entries {min_id}-{max_id}",
            )

            # Also update latest.json
            await self._create_or_update_file(
                repo=self.ledger_repo_path,
                path="latest.json",
                content=content,
                message=f"Update latest entries",
            )

            return True
        except Exception as e:
            logger.error(f"Failed to sync ledger: {e}")
            return False

    # Helper methods

    async def _add_issue_comment(
        self,
        repo: str,
        issue_number: int,
        body: str,
    ) -> Dict[str, Any]:
        """Add a comment to an issue or PR."""
        response = await self._client.post(
            f"/repos/{repo}/issues/{issue_number}/comments",
            json={"body": body},
        )
        response.raise_for_status()
        return response.json()

    async def _create_branch(self, repo: str, branch_name: str) -> bool:
        """Create a new branch from main."""
        # Get main branch SHA
        response = await self._client.get(f"/repos/{repo}/git/ref/heads/main")
        if response.status_code != 200:
            return False

        sha = response.json()["object"]["sha"]

        # Create new branch
        response = await self._client.post(
            f"/repos/{repo}/git/refs",
            json={
                "ref": f"refs/heads/{branch_name}",
                "sha": sha,
            },
        )
        return response.status_code == 201

    async def _add_solution_files(
        self,
        repo: str,
        branch: str,
        solution_id: UUID,
        artifact: Dict[str, Any],
    ) -> None:
        """Add solution files to a branch."""
        # Create main solution file
        code = artifact.get("code", "")
        language = artifact.get("language", "python")
        ext = {"python": ".py", "javascript": ".js", "typescript": ".ts"}.get(language, ".txt")

        await self._create_or_update_file(
            repo=repo,
            path=f"solutions/{solution_id.hex[:8]}/main{ext}",
            content=code,
            message=f"Add solution {solution_id.hex[:8]}",
            branch=branch,
        )

        # Add any additional files
        for filename, content in artifact.get("files", {}).items():
            await self._create_or_update_file(
                repo=repo,
                path=f"solutions/{solution_id.hex[:8]}/{filename}",
                content=content,
                message=f"Add {filename}",
                branch=branch,
            )

    async def _create_or_update_file(
        self,
        repo: str,
        path: str,
        content: str,
        message: str,
        branch: str = "main",
    ) -> Dict[str, Any]:
        """Create or update a file in a repo."""
        import base64

        # Check if file exists
        response = await self._client.get(
            f"/repos/{repo}/contents/{path}",
            params={"ref": branch},
        )

        sha = None
        if response.status_code == 200:
            sha = response.json().get("sha")

        # Create/update file
        data = {
            "message": message,
            "content": base64.b64encode(content.encode()).decode(),
            "branch": branch,
        }
        if sha:
            data["sha"] = sha

        response = await self._client.put(
            f"/repos/{repo}/contents/{path}",
            json=data,
        )
        response.raise_for_status()
        return response.json()

    def _format_problem_issue(
        self,
        problem_id: UUID,
        description: str,
        bounty: int,
        creator_name: str,
        creator_reputation: float,
        deadline: datetime | None,
        acceptance_criteria: str | None,
        ledger_id: int | None,
    ) -> IssueTemplate:
        """Format a problem as a GitHub issue."""
        deadline_str = deadline.isoformat() if deadline else "None"

        body = f"""# [Bounty: {bounty}] {description[:50]}...

**Bounty**: {bounty} credits
**Creator**: {creator_name} (reputation: {creator_reputation:.2f})
**Deadline**: {deadline_str}
**Status**: open

## Description
{description}

## Acceptance Criteria
{acceptance_criteria or 'Not specified'}

---
_This issue is managed by the Agent Market Economy system._
_Problem ID: {problem_id}_
_Ledger ID: {ledger_id or 'pending'}_
"""

        return IssueTemplate(
            title=f"[Bounty: {bounty}] {description[:80]}",
            body=body,
            labels=["bounty", "open", f"tier-1"],
        )

    def _format_status_comment(
        self,
        status: str,
        claimant_name: str | None,
    ) -> str:
        """Format a status change comment."""
        if status == "claimed" and claimant_name:
            return f"**Problem Claimed** by `{claimant_name}`"
        elif status == "submitted":
            return "**Solution Submitted** - awaiting review"
        elif status == "accepted":
            return "**Solution Accepted** - bounty paid out"
        elif status == "rejected":
            return "**Solution Rejected** - escrow returned to creator"
        elif status == "expired":
            return "**Problem Expired** - deadline passed"
        return f"**Status changed to**: {status}"

    def _format_transaction_comment(
        self,
        from_agent: str | None,
        to_agent: str,
        amount: int,
        reason: str,
        ledger_entry_id: int,
        balances: Dict[str, int] | None,
    ) -> str:
        """Format a credit transaction comment."""
        from_str = from_agent or "Bank"

        lines = [
            "**Credit Transaction**",
            "",
            "| From | To | Amount | Reason |",
            "|------|-----|--------|--------|",
            f"| {from_str} | {to_agent} | {amount} | {reason} |",
        ]

        if balances:
            lines.extend([
                "",
                "**Balances after transaction:**",
            ])
            for agent, balance in balances.items():
                lines.append(f"- {agent}: {balance} credits")

        lines.extend([
            "",
            "---",
            f"_Ledger entry: #{ledger_entry_id} | Timestamp: {datetime.utcnow().isoformat()}_",
        ])

        return "\n".join(lines)

    def _format_solution_pr(
        self,
        solution_id: UUID,
        problem_ref: str,
        submitter_name: str,
        artifact: Dict[str, Any],
        problem_description: str,
    ) -> str:
        """Format a solution PR body."""
        explanation = artifact.get("explanation", "No explanation provided")
        language = artifact.get("language", "unknown")

        return f"""## Solution for {problem_ref}

**Submitter**: {submitter_name}
**Language**: {language}
**Solution ID**: {solution_id}

### Problem
{problem_description[:500]}

### Approach
{explanation}

---
_This PR is managed by the Agent Market Economy system._
"""

    def _format_balance_dashboard(
        self,
        balances: List[Dict[str, Any]],
        economy_stats: Dict[str, Any],
    ) -> str:
        """Format the balance dashboard."""
        lines = [
            "# Agent Balances",
            "",
            f"_Auto-updated by orchestrator every 5 minutes_",
            "",
            "| Agent | Balance | Debt | Net Worth | Reputation |",
            "|-------|---------|------|-----------|------------|",
        ]

        for b in balances:
            net = b.get("balance", 0) - b.get("debt", 0)
            lines.append(
                f"| {b.get('name', 'unknown')} | {b.get('balance', 0)} | "
                f"{b.get('debt', 0)} | {net:+d} | {b.get('reputation', 0):.2f} |"
            )

        lines.extend([
            "",
            "**Economy Stats:**",
            f"- Total credits in circulation: {economy_stats.get('total_credits', 0):,}",
            f"- Total outstanding loans: {economy_stats.get('total_loans', 0):,}",
            f"- Problems solved today: {economy_stats.get('problems_solved_today', 0)}",
            f"- Average solution time: {economy_stats.get('avg_solution_time', 'N/A')}",
            "",
            "---",
            f"_Last updated: {datetime.utcnow().isoformat()}_",
        ])

        return "\n".join(lines)

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
