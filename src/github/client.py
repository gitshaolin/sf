"""GitHub API client for repo-centric agent operations."""

import base64
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import httpx

logger = logging.getLogger(__name__)


@dataclass
class GitHubConfig:
    """Configuration for GitHub client."""
    org: str = "gitshaolin"
    repo: str = "sf"
    api_base: str = "https://api.github.com"
    timeout: float = 30.0


@dataclass
class Issue:
    """Represents a GitHub issue."""
    number: int
    title: str
    body: str
    state: str
    labels: list[str]
    assignee: str | None
    html_url: str
    created_at: str
    updated_at: str
    bounty: int = 0

    @classmethod
    def from_api(cls, data: dict) -> "Issue":
        """Create Issue from GitHub API response."""
        # Extract bounty from title [Bounty: XXX]
        title = data.get("title", "")
        bounty = 0
        if "[Bounty:" in title:
            try:
                start = title.index("[Bounty:") + 8
                end = title.index("]", start)
                bounty = int(title[start:end].strip())
            except (ValueError, IndexError):
                pass

        return cls(
            number=data["number"],
            title=title,
            body=data.get("body", ""),
            state=data["state"],
            labels=[l["name"] for l in data.get("labels", [])],
            assignee=data.get("assignee", {}).get("login") if data.get("assignee") else None,
            html_url=data["html_url"],
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            bounty=bounty,
        )


@dataclass
class PullRequest:
    """Represents a GitHub pull request."""
    number: int
    title: str
    body: str
    state: str
    head_ref: str
    base_ref: str
    html_url: str
    user: str
    mergeable: bool | None
    merged: bool
    created_at: str
    updated_at: str
    linked_issue: int | None = None

    @classmethod
    def from_api(cls, data: dict) -> "PullRequest":
        """Create PullRequest from GitHub API response."""
        # Extract linked issue from body (Closes #XX)
        body = data.get("body", "") or ""
        linked_issue = None
        for keyword in ["Closes #", "Fixes #", "Resolves #"]:
            if keyword in body:
                try:
                    start = body.index(keyword) + len(keyword)
                    end = start
                    while end < len(body) and body[end].isdigit():
                        end += 1
                    if end > start:
                        linked_issue = int(body[start:end])
                        break
                except (ValueError, IndexError):
                    pass

        return cls(
            number=data["number"],
            title=data["title"],
            body=body,
            state=data["state"],
            head_ref=data["head"]["ref"],
            base_ref=data["base"]["ref"],
            html_url=data["html_url"],
            user=data["user"]["login"],
            mergeable=data.get("mergeable"),
            merged=data.get("merged", False),
            created_at=data["created_at"],
            updated_at=data["updated_at"],
            linked_issue=linked_issue,
        )


@dataclass
class FileContent:
    """Represents file content from GitHub."""
    path: str
    content: str
    sha: str
    encoding: str = "utf-8"


class GitHubClient:
    """Client for GitHub API operations."""

    def __init__(
        self,
        token: str | None = None,
        config: GitHubConfig | None = None,
    ):
        self._token = token or os.getenv("GITHUB_TOKEN")
        if not self._token:
            raise ValueError("GitHub token required")

        self.config = config or GitHubConfig()
        self._client = httpx.AsyncClient(
            base_url=self.config.api_base,
            headers={
                "Authorization": f"Bearer {self._token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            timeout=self.config.timeout,
        )

    @property
    def repo_path(self) -> str:
        """Full repository path."""
        return f"{self.config.org}/{self.config.repo}"

    # =========================================================================
    # File Operations
    # =========================================================================

    async def get_file(self, path: str, ref: str = "main") -> FileContent | None:
        """Get file content from repository."""
        response = await self._client.get(
            f"/repos/{self.repo_path}/contents/{path}",
            params={"ref": ref},
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()
        data = response.json()

        content = ""
        if data.get("encoding") == "base64":
            content = base64.b64decode(data["content"]).decode("utf-8")
        else:
            content = data.get("content", "")

        return FileContent(
            path=data["path"],
            content=content,
            sha=data["sha"],
        )

    async def create_or_update_file(
        self,
        path: str,
        content: str,
        message: str,
        branch: str = "main",
        sha: str | None = None,
    ) -> dict:
        """Create or update a file in the repository."""
        # Check if file exists to get SHA
        if sha is None:
            existing = await self.get_file(path, ref=branch)
            if existing:
                sha = existing.sha

        data = {
            "message": message,
            "content": base64.b64encode(content.encode()).decode(),
            "branch": branch,
        }
        if sha:
            data["sha"] = sha

        response = await self._client.put(
            f"/repos/{self.repo_path}/contents/{path}",
            json=data,
        )
        response.raise_for_status()
        return response.json()

    async def delete_file(
        self,
        path: str,
        message: str,
        sha: str,
        branch: str = "main",
    ) -> dict:
        """Delete a file from the repository."""
        response = await self._client.delete(
            f"/repos/{self.repo_path}/contents/{path}",
            json={
                "message": message,
                "sha": sha,
                "branch": branch,
            },
        )
        response.raise_for_status()
        return response.json()

    # =========================================================================
    # Issue Operations
    # =========================================================================

    async def list_issues(
        self,
        state: str = "open",
        labels: list[str] | None = None,
        assignee: str | None = None,
    ) -> list[Issue]:
        """List issues in the repository."""
        params: dict[str, Any] = {"state": state, "per_page": 100}
        if labels:
            params["labels"] = ",".join(labels)
        if assignee:
            params["assignee"] = assignee

        response = await self._client.get(
            f"/repos/{self.repo_path}/issues",
            params=params,
        )
        response.raise_for_status()

        # Filter out pull requests (GitHub API returns PRs in issues endpoint)
        issues = []
        for item in response.json():
            if "pull_request" not in item:
                issues.append(Issue.from_api(item))

        return issues

    async def get_issue(self, issue_number: int) -> Issue | None:
        """Get a specific issue."""
        response = await self._client.get(
            f"/repos/{self.repo_path}/issues/{issue_number}"
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()
        return Issue.from_api(response.json())

    async def create_issue(
        self,
        title: str,
        body: str,
        labels: list[str] | None = None,
        assignee: str | None = None,
    ) -> Issue:
        """Create a new issue."""
        data: dict[str, Any] = {"title": title, "body": body}
        if labels:
            data["labels"] = labels
        if assignee:
            data["assignee"] = assignee

        response = await self._client.post(
            f"/repos/{self.repo_path}/issues",
            json=data,
        )
        response.raise_for_status()
        return Issue.from_api(response.json())

    async def update_issue(
        self,
        issue_number: int,
        title: str | None = None,
        body: str | None = None,
        state: str | None = None,
        labels: list[str] | None = None,
        assignee: str | None = None,
    ) -> Issue:
        """Update an existing issue."""
        data: dict[str, Any] = {}
        if title is not None:
            data["title"] = title
        if body is not None:
            data["body"] = body
        if state is not None:
            data["state"] = state
        if labels is not None:
            data["labels"] = labels
        if assignee is not None:
            data["assignee"] = assignee

        response = await self._client.patch(
            f"/repos/{self.repo_path}/issues/{issue_number}",
            json=data,
        )
        response.raise_for_status()
        return Issue.from_api(response.json())

    async def add_issue_comment(
        self,
        issue_number: int,
        body: str,
    ) -> dict:
        """Add a comment to an issue."""
        response = await self._client.post(
            f"/repos/{self.repo_path}/issues/{issue_number}/comments",
            json={"body": body},
        )
        response.raise_for_status()
        return response.json()

    async def assign_issue(
        self,
        issue_number: int,
        assignee: str,
    ) -> Issue:
        """Assign an issue to a user/agent."""
        response = await self._client.post(
            f"/repos/{self.repo_path}/issues/{issue_number}/assignees",
            json={"assignees": [assignee]},
        )
        response.raise_for_status()
        return Issue.from_api(response.json())

    async def unassign_issue(
        self,
        issue_number: int,
        assignee: str,
    ) -> Issue:
        """Remove assignee from an issue."""
        response = await self._client.delete(
            f"/repos/{self.repo_path}/issues/{issue_number}/assignees",
            json={"assignees": [assignee]},
        )
        response.raise_for_status()
        return Issue.from_api(response.json())

    # =========================================================================
    # Branch Operations
    # =========================================================================

    async def get_branch(self, branch: str) -> dict | None:
        """Get branch information."""
        response = await self._client.get(
            f"/repos/{self.repo_path}/branches/{branch}"
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()
        return response.json()

    async def create_branch(
        self,
        branch_name: str,
        from_branch: str = "main",
    ) -> bool:
        """Create a new branch from an existing branch."""
        # Get SHA of source branch
        response = await self._client.get(
            f"/repos/{self.repo_path}/git/ref/heads/{from_branch}"
        )

        if response.status_code != 200:
            logger.error(f"Failed to get branch {from_branch}: {response.text}")
            return False

        sha = response.json()["object"]["sha"]

        # Create new branch
        response = await self._client.post(
            f"/repos/{self.repo_path}/git/refs",
            json={
                "ref": f"refs/heads/{branch_name}",
                "sha": sha,
            },
        )

        if response.status_code == 422:
            # Branch already exists
            logger.warning(f"Branch {branch_name} already exists")
            return True

        return response.status_code == 201

    async def delete_branch(self, branch_name: str) -> bool:
        """Delete a branch."""
        response = await self._client.delete(
            f"/repos/{self.repo_path}/git/refs/heads/{branch_name}"
        )
        return response.status_code == 204

    # =========================================================================
    # Pull Request Operations
    # =========================================================================

    async def list_pull_requests(
        self,
        state: str = "open",
        head: str | None = None,
        base: str | None = None,
    ) -> list[PullRequest]:
        """List pull requests."""
        params: dict[str, Any] = {"state": state, "per_page": 100}
        if head:
            params["head"] = f"{self.config.org}:{head}"
        if base:
            params["base"] = base

        response = await self._client.get(
            f"/repos/{self.repo_path}/pulls",
            params=params,
        )
        response.raise_for_status()

        return [PullRequest.from_api(pr) for pr in response.json()]

    async def get_pull_request(self, pr_number: int) -> PullRequest | None:
        """Get a specific pull request."""
        response = await self._client.get(
            f"/repos/{self.repo_path}/pulls/{pr_number}"
        )

        if response.status_code == 404:
            return None

        response.raise_for_status()
        return PullRequest.from_api(response.json())

    async def create_pull_request(
        self,
        title: str,
        body: str,
        head: str,
        base: str = "main",
    ) -> PullRequest:
        """Create a new pull request."""
        response = await self._client.post(
            f"/repos/{self.repo_path}/pulls",
            json={
                "title": title,
                "body": body,
                "head": head,
                "base": base,
            },
        )
        response.raise_for_status()
        return PullRequest.from_api(response.json())

    async def update_pull_request(
        self,
        pr_number: int,
        title: str | None = None,
        body: str | None = None,
        state: str | None = None,
    ) -> PullRequest:
        """Update a pull request."""
        data: dict[str, Any] = {}
        if title is not None:
            data["title"] = title
        if body is not None:
            data["body"] = body
        if state is not None:
            data["state"] = state

        response = await self._client.patch(
            f"/repos/{self.repo_path}/pulls/{pr_number}",
            json=data,
        )
        response.raise_for_status()
        return PullRequest.from_api(response.json())

    async def merge_pull_request(
        self,
        pr_number: int,
        commit_title: str | None = None,
        commit_message: str | None = None,
        merge_method: str = "squash",
    ) -> dict:
        """Merge a pull request."""
        data: dict[str, Any] = {"merge_method": merge_method}
        if commit_title:
            data["commit_title"] = commit_title
        if commit_message:
            data["commit_message"] = commit_message

        response = await self._client.put(
            f"/repos/{self.repo_path}/pulls/{pr_number}/merge",
            json=data,
        )
        response.raise_for_status()
        return response.json()

    async def add_pr_comment(
        self,
        pr_number: int,
        body: str,
    ) -> dict:
        """Add a comment to a pull request."""
        # PR comments use the issues endpoint
        return await self.add_issue_comment(pr_number, body)

    async def create_pr_review(
        self,
        pr_number: int,
        body: str,
        event: str = "COMMENT",  # APPROVE, REQUEST_CHANGES, COMMENT
    ) -> dict:
        """Create a review on a pull request."""
        response = await self._client.post(
            f"/repos/{self.repo_path}/pulls/{pr_number}/reviews",
            json={
                "body": body,
                "event": event,
            },
        )
        response.raise_for_status()
        return response.json()

    async def get_pr_files(self, pr_number: int) -> list[dict]:
        """Get list of files changed in a PR."""
        response = await self._client.get(
            f"/repos/{self.repo_path}/pulls/{pr_number}/files"
        )
        response.raise_for_status()
        return response.json()

    async def get_pr_diff(self, pr_number: int) -> str:
        """Get the diff of a pull request."""
        response = await self._client.get(
            f"/repos/{self.repo_path}/pulls/{pr_number}",
            headers={"Accept": "application/vnd.github.v3.diff"},
        )
        response.raise_for_status()
        return response.text

    # =========================================================================
    # Repository Information
    # =========================================================================

    async def get_readme(self) -> str | None:
        """Get repository README content."""
        file = await self.get_file("README.md")
        return file.content if file else None

    async def get_repo_info(self) -> dict:
        """Get repository information."""
        response = await self._client.get(f"/repos/{self.repo_path}")
        response.raise_for_status()
        return response.json()

    # =========================================================================
    # Commit Operations
    # =========================================================================

    async def create_commit(
        self,
        branch: str,
        message: str,
        files: dict[str, str],
    ) -> dict:
        """Create a commit with multiple files.

        Args:
            branch: Branch name to commit to
            message: Commit message
            files: Dictionary of path -> content
        """
        # Get the current commit SHA
        ref_response = await self._client.get(
            f"/repos/{self.repo_path}/git/ref/heads/{branch}"
        )
        ref_response.raise_for_status()
        current_sha = ref_response.json()["object"]["sha"]

        # Get the tree SHA
        commit_response = await self._client.get(
            f"/repos/{self.repo_path}/git/commits/{current_sha}"
        )
        commit_response.raise_for_status()
        tree_sha = commit_response.json()["tree"]["sha"]

        # Create blobs for each file
        tree_items = []
        for path, content in files.items():
            blob_response = await self._client.post(
                f"/repos/{self.repo_path}/git/blobs",
                json={
                    "content": content,
                    "encoding": "utf-8",
                },
            )
            blob_response.raise_for_status()
            blob_sha = blob_response.json()["sha"]

            tree_items.append({
                "path": path,
                "mode": "100644",
                "type": "blob",
                "sha": blob_sha,
            })

        # Create new tree
        new_tree_response = await self._client.post(
            f"/repos/{self.repo_path}/git/trees",
            json={
                "base_tree": tree_sha,
                "tree": tree_items,
            },
        )
        new_tree_response.raise_for_status()
        new_tree_sha = new_tree_response.json()["sha"]

        # Create commit
        new_commit_response = await self._client.post(
            f"/repos/{self.repo_path}/git/commits",
            json={
                "message": message,
                "tree": new_tree_sha,
                "parents": [current_sha],
            },
        )
        new_commit_response.raise_for_status()
        new_commit_sha = new_commit_response.json()["sha"]

        # Update branch ref
        update_ref_response = await self._client.patch(
            f"/repos/{self.repo_path}/git/refs/heads/{branch}",
            json={"sha": new_commit_sha},
        )
        update_ref_response.raise_for_status()

        return new_commit_response.json()

    # =========================================================================
    # Cleanup
    # =========================================================================

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()
