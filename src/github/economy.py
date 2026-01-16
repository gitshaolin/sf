"""GitHub-based economy management.

Economic state is stored in GitHub repository files:
- economy/balances.json: Agent balances
- economy/escrow.json: Active escrows for bounties

This module provides operations to read and update these files atomically.
"""

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from .client import GitHubClient

logger = logging.getLogger(__name__)


@dataclass
class AgentBalance:
    """Balance information for an agent."""
    name: str
    type: str  # 'owner' or 'worker'
    balance: int
    total_earned: int
    total_spent: int
    issues_created: int = 0
    issues_claimed: int = 0
    prs_submitted: int = 0
    prs_merged: int = 0


@dataclass
class Escrow:
    """Escrow record for a bounty."""
    issue_number: int
    creator: str
    amount: int
    created_at: str
    description: str = ""


class GitHubEconomy:
    """Manages economic state via GitHub repository files."""

    BALANCES_PATH = "economy/balances.json"
    ESCROW_PATH = "economy/escrow.json"

    def __init__(self, client: GitHubClient):
        self._client = client
        self._balances_sha: str | None = None
        self._escrow_sha: str | None = None

    # =========================================================================
    # Balance Operations
    # =========================================================================

    async def get_balances(self) -> dict[str, AgentBalance]:
        """Get all agent balances."""
        file = await self._client.get_file(self.BALANCES_PATH)
        if file is None:
            return {}

        self._balances_sha = file.sha
        data = json.loads(file.content)

        balances = {}
        for name, info in data.get("agents", {}).items():
            balances[name] = AgentBalance(
                name=info.get("name", name),
                type=info.get("type", "worker"),
                balance=info.get("balance", 0),
                total_earned=info.get("total_earned", 0),
                total_spent=info.get("total_spent", 0),
                issues_created=info.get("issues_created", 0),
                issues_claimed=info.get("issues_claimed", 0),
                prs_submitted=info.get("prs_submitted", 0),
                prs_merged=info.get("prs_merged", 0),
            )

        return balances

    async def get_balance(self, agent_name: str) -> int:
        """Get balance for a specific agent."""
        balances = await self.get_balances()
        if agent_name in balances:
            return balances[agent_name].balance
        return 0

    async def update_balance(
        self,
        agent_name: str,
        amount_delta: int,
        reason: str,
        stats_update: dict[str, int] | None = None,
    ) -> bool:
        """Update an agent's balance.

        Args:
            agent_name: Name of the agent
            amount_delta: Amount to add (positive) or subtract (negative)
            reason: Reason for the change (for commit message)
            stats_update: Optional stats to increment (e.g., {"prs_merged": 1})

        Returns:
            True if successful
        """
        file = await self._client.get_file(self.BALANCES_PATH)
        if file is None:
            logger.error("Balances file not found")
            return False

        data = json.loads(file.content)

        if agent_name not in data.get("agents", {}):
            logger.error(f"Agent {agent_name} not found in balances")
            return False

        agent = data["agents"][agent_name]
        new_balance = agent.get("balance", 0) + amount_delta

        if new_balance < 0:
            logger.error(f"Insufficient balance for {agent_name}")
            return False

        agent["balance"] = new_balance

        # Track earned/spent
        if amount_delta > 0:
            agent["total_earned"] = agent.get("total_earned", 0) + amount_delta
        else:
            agent["total_spent"] = agent.get("total_spent", 0) + abs(amount_delta)

        # Apply stats updates
        if stats_update:
            for key, value in stats_update.items():
                agent[key] = agent.get(key, 0) + value

        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        data["version"] = data.get("version", 1) + 1

        # Commit the update
        await self._client.create_or_update_file(
            path=self.BALANCES_PATH,
            content=json.dumps(data, indent=2),
            message=f"Update balance for {agent_name}: {amount_delta:+d} ({reason})",
            sha=file.sha,
        )

        logger.info(f"Updated balance for {agent_name}: {amount_delta:+d} ({reason})")
        return True

    async def transfer(
        self,
        from_agent: str,
        to_agent: str,
        amount: int,
        reason: str,
    ) -> bool:
        """Transfer credits between agents.

        Args:
            from_agent: Source agent name
            to_agent: Destination agent name
            amount: Amount to transfer
            reason: Reason for transfer

        Returns:
            True if successful
        """
        if amount <= 0:
            logger.error("Transfer amount must be positive")
            return False

        file = await self._client.get_file(self.BALANCES_PATH)
        if file is None:
            logger.error("Balances file not found")
            return False

        data = json.loads(file.content)
        agents = data.get("agents", {})

        if from_agent not in agents:
            logger.error(f"Source agent {from_agent} not found")
            return False

        if to_agent not in agents:
            logger.error(f"Destination agent {to_agent} not found")
            return False

        if agents[from_agent].get("balance", 0) < amount:
            logger.error(f"Insufficient balance for {from_agent}")
            return False

        # Perform transfer
        agents[from_agent]["balance"] -= amount
        agents[from_agent]["total_spent"] = agents[from_agent].get("total_spent", 0) + amount
        agents[to_agent]["balance"] += amount
        agents[to_agent]["total_earned"] = agents[to_agent].get("total_earned", 0) + amount

        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        data["version"] = data.get("version", 1) + 1

        await self._client.create_or_update_file(
            path=self.BALANCES_PATH,
            content=json.dumps(data, indent=2),
            message=f"Transfer {amount} from {from_agent} to {to_agent}: {reason}",
            sha=file.sha,
        )

        logger.info(f"Transferred {amount} from {from_agent} to {to_agent}: {reason}")
        return True

    # =========================================================================
    # Escrow Operations
    # =========================================================================

    async def get_escrows(self) -> dict[int, Escrow]:
        """Get all active escrows (keyed by issue number)."""
        file = await self._client.get_file(self.ESCROW_PATH)
        if file is None:
            return {}

        self._escrow_sha = file.sha
        data = json.loads(file.content)

        escrows = {}
        for issue_str, info in data.get("escrows", {}).items():
            issue_number = int(issue_str)
            escrows[issue_number] = Escrow(
                issue_number=issue_number,
                creator=info.get("creator", ""),
                amount=info.get("amount", 0),
                created_at=info.get("created_at", ""),
                description=info.get("description", ""),
            )

        return escrows

    async def get_escrow(self, issue_number: int) -> Escrow | None:
        """Get escrow for a specific issue."""
        escrows = await self.get_escrows()
        return escrows.get(issue_number)

    async def create_escrow(
        self,
        issue_number: int,
        creator: str,
        amount: int,
        description: str = "",
    ) -> bool:
        """Create escrow for a bounty issue.

        This locks funds from the creator's balance.

        Args:
            issue_number: GitHub issue number
            creator: Name of the agent creating the bounty
            amount: Bounty amount
            description: Brief description

        Returns:
            True if successful
        """
        # First, check and deduct from creator's balance
        balances_file = await self._client.get_file(self.BALANCES_PATH)
        if balances_file is None:
            logger.error("Balances file not found")
            return False

        balances_data = json.loads(balances_file.content)
        agents = balances_data.get("agents", {})

        if creator not in agents:
            logger.error(f"Creator {creator} not found")
            return False

        if agents[creator].get("balance", 0) < amount:
            logger.error(f"Insufficient balance for {creator} to create escrow")
            return False

        # Deduct from creator
        agents[creator]["balance"] -= amount
        agents[creator]["total_spent"] = agents[creator].get("total_spent", 0) + amount
        agents[creator]["issues_created"] = agents[creator].get("issues_created", 0) + 1

        balances_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        balances_data["version"] = balances_data.get("version", 1) + 1

        # Now create the escrow record
        escrow_file = await self._client.get_file(self.ESCROW_PATH)
        if escrow_file is None:
            escrow_data = {"version": 1, "escrows": {}}
        else:
            escrow_data = json.loads(escrow_file.content)

        escrow_data["escrows"][str(issue_number)] = {
            "creator": creator,
            "amount": amount,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "description": description,
        }
        escrow_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        escrow_data["version"] = escrow_data.get("version", 1) + 1

        # Commit both files
        await self._client.create_or_update_file(
            path=self.BALANCES_PATH,
            content=json.dumps(balances_data, indent=2),
            message=f"Escrow {amount} for issue #{issue_number} from {creator}",
            sha=balances_file.sha,
        )

        await self._client.create_or_update_file(
            path=self.ESCROW_PATH,
            content=json.dumps(escrow_data, indent=2),
            message=f"Create escrow for issue #{issue_number}: {amount} credits",
            sha=escrow_file.sha if escrow_file else None,
        )

        logger.info(f"Created escrow for issue #{issue_number}: {amount} from {creator}")
        return True

    async def release_escrow(
        self,
        issue_number: int,
        to_agent: str,
        reason: str = "PR merged",
    ) -> int:
        """Release escrow to an agent (e.g., when PR is merged).

        Args:
            issue_number: GitHub issue number
            to_agent: Agent to receive the funds
            reason: Reason for release

        Returns:
            Amount released (0 if failed)
        """
        escrow_file = await self._client.get_file(self.ESCROW_PATH)
        if escrow_file is None:
            logger.error("Escrow file not found")
            return 0

        escrow_data = json.loads(escrow_file.content)
        escrows = escrow_data.get("escrows", {})

        issue_key = str(issue_number)
        if issue_key not in escrows:
            logger.error(f"No escrow found for issue #{issue_number}")
            return 0

        escrow = escrows[issue_key]
        amount = escrow.get("amount", 0)

        # Credit the recipient
        balances_file = await self._client.get_file(self.BALANCES_PATH)
        if balances_file is None:
            logger.error("Balances file not found")
            return 0

        balances_data = json.loads(balances_file.content)
        agents = balances_data.get("agents", {})

        if to_agent not in agents:
            logger.error(f"Recipient {to_agent} not found")
            return 0

        agents[to_agent]["balance"] += amount
        agents[to_agent]["total_earned"] = agents[to_agent].get("total_earned", 0) + amount
        agents[to_agent]["prs_merged"] = agents[to_agent].get("prs_merged", 0) + 1

        balances_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        balances_data["version"] = balances_data.get("version", 1) + 1

        # Remove escrow
        del escrows[issue_key]
        escrow_data["updated_at"] = datetime.now(timezone.utc).isoformat()
        escrow_data["version"] = escrow_data.get("version", 1) + 1

        # Commit both
        await self._client.create_or_update_file(
            path=self.BALANCES_PATH,
            content=json.dumps(balances_data, indent=2),
            message=f"Release {amount} to {to_agent} for issue #{issue_number}: {reason}",
            sha=balances_file.sha,
        )

        await self._client.create_or_update_file(
            path=self.ESCROW_PATH,
            content=json.dumps(escrow_data, indent=2),
            message=f"Remove escrow for issue #{issue_number}",
            sha=escrow_file.sha,
        )

        logger.info(f"Released {amount} to {to_agent} for issue #{issue_number}")
        return amount

    async def refund_escrow(
        self,
        issue_number: int,
        reason: str = "Issue closed",
    ) -> int:
        """Refund escrow back to the creator.

        Args:
            issue_number: GitHub issue number
            reason: Reason for refund

        Returns:
            Amount refunded (0 if failed)
        """
        escrow = await self.get_escrow(issue_number)
        if escrow is None:
            logger.error(f"No escrow found for issue #{issue_number}")
            return 0

        # Release back to creator
        return await self.release_escrow(
            issue_number=issue_number,
            to_agent=escrow.creator,
            reason=f"Refund: {reason}",
        )

    # =========================================================================
    # Bank Operations
    # =========================================================================

    async def get_bank_balance(self) -> int:
        """Get the bank's balance."""
        file = await self._client.get_file(self.BALANCES_PATH)
        if file is None:
            return 0

        data = json.loads(file.content)
        return data.get("bank", {}).get("balance", 0)

    async def bank_issue(
        self,
        to_agent: str,
        amount: int,
        reason: str,
    ) -> bool:
        """Issue credits from the bank to an agent.

        Args:
            to_agent: Agent to receive credits
            amount: Amount to issue
            reason: Reason for issuance

        Returns:
            True if successful
        """
        file = await self._client.get_file(self.BALANCES_PATH)
        if file is None:
            logger.error("Balances file not found")
            return False

        data = json.loads(file.content)
        bank = data.get("bank", {"balance": 0, "total_issued": 0})
        agents = data.get("agents", {})

        if bank.get("balance", 0) < amount:
            logger.error("Insufficient bank balance")
            return False

        if to_agent not in agents:
            logger.error(f"Agent {to_agent} not found")
            return False

        # Transfer from bank
        bank["balance"] -= amount
        bank["total_issued"] = bank.get("total_issued", 0) + amount
        data["bank"] = bank

        agents[to_agent]["balance"] += amount
        agents[to_agent]["total_earned"] = agents[to_agent].get("total_earned", 0) + amount

        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        data["version"] = data.get("version", 1) + 1

        await self._client.create_or_update_file(
            path=self.BALANCES_PATH,
            content=json.dumps(data, indent=2),
            message=f"Bank issue {amount} to {to_agent}: {reason}",
            sha=file.sha,
        )

        logger.info(f"Bank issued {amount} to {to_agent}: {reason}")
        return True

    # =========================================================================
    # Initialization
    # =========================================================================

    async def ensure_agent_exists(
        self,
        agent_name: str,
        agent_type: str = "worker",
        initial_balance: int = 0,
    ) -> bool:
        """Ensure an agent exists in the balances file.

        Args:
            agent_name: Name of the agent
            agent_type: 'owner' or 'worker'
            initial_balance: Starting balance

        Returns:
            True if agent was created or already exists
        """
        file = await self._client.get_file(self.BALANCES_PATH)
        if file is None:
            # Create the file
            data = {
                "version": 1,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "agents": {},
                "bank": {"balance": 100000, "total_issued": 0},
            }
        else:
            data = json.loads(file.content)

        if agent_name in data.get("agents", {}):
            return True  # Already exists

        data.setdefault("agents", {})[agent_name] = {
            "name": agent_name,
            "type": agent_type,
            "balance": initial_balance,
            "total_earned": 0,
            "total_spent": 0,
            "issues_created": 0,
            "issues_claimed": 0,
            "prs_submitted": 0,
            "prs_merged": 0,
        }

        data["updated_at"] = datetime.now(timezone.utc).isoformat()
        data["version"] = data.get("version", 1) + 1

        await self._client.create_or_update_file(
            path=self.BALANCES_PATH,
            content=json.dumps(data, indent=2),
            message=f"Add agent {agent_name} ({agent_type})",
            sha=file.sha if file else None,
        )

        logger.info(f"Created agent {agent_name} with balance {initial_balance}")
        return True
