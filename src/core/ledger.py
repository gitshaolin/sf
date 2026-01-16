"""Append-only event log with tier filtering."""

from datetime import datetime
from threading import Lock
from typing import Iterator
from uuid import UUID

from .types import (
    AgentID,
    Event,
    LedgerEntry,
)


class Ledger:
    """Append-only event log with tier-based visibility."""

    def __init__(self):
        self._entries: list[LedgerEntry] = []
        self._next_id: int = 1
        self._lock = Lock()
        self._agent_tiers: dict[AgentID, int] = {}
        self._agent_parents: dict[AgentID, AgentID | None] = {}

    def register_agent(
        self, agent_id: AgentID, tier: int, parent: AgentID | None = None
    ) -> None:
        """Register an agent's tier and parent for visibility calculations."""
        with self._lock:
            self._agent_tiers[agent_id] = tier
            self._agent_parents[agent_id] = parent

    def append(self, event: Event, tier: int) -> LedgerEntry:
        """Append an event to the ledger."""
        with self._lock:
            entry = LedgerEntry(
                id=self._next_id,
                timestamp=datetime.now(),
                tier=tier,
                event=event,
            )
            self._entries.append(entry)
            self._next_id += 1
            return entry

    def get_entries(
        self,
        viewer_id: AgentID,
        since_id: int = 0,
        limit: int | None = None,
    ) -> list[LedgerEntry]:
        """Get entries visible to a specific agent."""
        with self._lock:
            viewer_tier = self._agent_tiers.get(viewer_id, 1)
            visible = []

            for entry in self._entries:
                if entry.id <= since_id:
                    continue

                if self._is_visible(entry, viewer_id, viewer_tier):
                    visible.append(entry)

                if limit and len(visible) >= limit:
                    break

            return visible

    def get_entries_by_tier(
        self,
        tier: int,
        since_id: int = 0,
        limit: int | None = None,
    ) -> list[LedgerEntry]:
        """Get all entries at a specific tier."""
        with self._lock:
            entries = [
                e for e in self._entries if e.tier == tier and e.id > since_id
            ]
            if limit:
                entries = entries[:limit]
            return entries

    def get_all_entries(self) -> list[LedgerEntry]:
        """Get all entries (admin view)."""
        with self._lock:
            return list(self._entries)

    def _is_visible(
        self, entry: LedgerEntry, viewer_id: AgentID, viewer_tier: int
    ) -> bool:
        """Check if an entry is visible to a viewer.

        Visibility rules:
        - Tier-1 agents see all tier-1 transactions (public market)
        - For tier > 1 (private tiers), agents only see transactions
          they're involved in or that are in their subtree
        - Agents see all subtiers in their own subtree
        """
        if entry.tier < viewer_tier:
            return False

        if entry.tier == viewer_tier:
            if viewer_tier == 1:
                return True
            return self._is_involved_or_subtree(entry, viewer_id)

        if entry.tier > viewer_tier:
            return self._is_in_subtree(entry, viewer_id)

        return False

    def _is_involved_or_subtree(
        self, entry: LedgerEntry, viewer_id: AgentID
    ) -> bool:
        """Check if viewer is involved in event or event is in their subtree."""
        event = entry.event
        if event is None:
            return False

        involved_agents = self._get_involved_agents(event)

        for agent_id in involved_agents:
            if agent_id == viewer_id:
                return True
            if self._is_descendant_of(agent_id, viewer_id):
                return True

        return False

    def _is_in_subtree(self, entry: LedgerEntry, viewer_id: AgentID) -> bool:
        """Check if an entry is in the viewer's subtree."""
        event = entry.event
        if event is None:
            return False

        involved_agents = self._get_involved_agents(event)

        for agent_id in involved_agents:
            if self._is_descendant_of(agent_id, viewer_id):
                return True

        return False

    def _is_descendant_of(self, agent_id: AgentID, ancestor_id: AgentID) -> bool:
        """Check if agent_id is a descendant of ancestor_id."""
        current = agent_id
        visited: set[AgentID] = set()

        while current is not None:
            if current in visited:
                break
            visited.add(current)

            if current == ancestor_id:
                return True

            current = self._agent_parents.get(current)

        return False

    def _get_involved_agents(self, event: Event) -> list[AgentID]:
        """Extract agent IDs involved in an event."""
        agents: list[AgentID] = []

        if hasattr(event, "from_agent") and event.from_agent is not None:
            agents.append(event.from_agent)
        if hasattr(event, "to_agent"):
            agents.append(event.to_agent)
        if hasattr(event, "creator"):
            agents.append(event.creator)
        if hasattr(event, "claimant"):
            agents.append(event.claimant)
        if hasattr(event, "submitter"):
            agents.append(event.submitter)
        if hasattr(event, "parent"):
            agents.append(event.parent)
        if hasattr(event, "child"):
            agents.append(event.child)
        if hasattr(event, "borrower"):
            agents.append(event.borrower)

        return agents

    def stream(
        self, viewer_id: AgentID, since_id: int = 0
    ) -> Iterator[LedgerEntry]:
        """Stream entries visible to a viewer."""
        for entry in self.get_entries(viewer_id, since_id):
            yield entry

    def __len__(self) -> int:
        with self._lock:
            return len(self._entries)
