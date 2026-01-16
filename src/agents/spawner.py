"""Sub-agent spawning and management."""

from typing import Callable, Type
from uuid import uuid4

from src.core.types import Agent, AgentID, AgentSpawned
from src.core.ledger import Ledger
from src.market.controller import MarketController

from .base import BaseAgent, SimpleAgent


class AgentSpawner:
    """Manages spawning of sub-agents."""

    MAX_TIER_DEPTH = 5

    def __init__(self, ledger: Ledger, market: MarketController):
        self._ledger = ledger
        self._market = market
        self._spawned: dict[AgentID, list[AgentID]] = {}

    def spawn(
        self,
        parent: BaseAgent,
        name: str,
        allocation: int,
        agent_class: Type[BaseAgent] = SimpleAgent,
        **agent_kwargs,
    ) -> BaseAgent | None:
        """Spawn a sub-agent under a parent.

        Args:
            parent: The parent agent
            name: Name for the new agent
            allocation: Initial credit allocation from parent
            agent_class: Class to instantiate for the agent
            **agent_kwargs: Additional kwargs for agent_class

        Returns:
            The spawned agent, or None if spawn failed
        """
        new_tier = parent.tier + 1
        if new_tier > self.MAX_TIER_DEPTH:
            return None

        parent_balance = self._market.get_agent_balance(parent.id)
        if parent_balance < allocation:
            return None

        child_agent = Agent(
            id=uuid4(),
            name=name,
            tier=new_tier,
            balance=0,
            parent=parent.id,
            reputation=parent.agent.reputation * 0.9,
            ledger_access=[new_tier],
        )

        self._market.register_agent(child_agent, initial_balance=0)

        transferred = self._market.transfer_credits(
            parent.id,
            child_agent.id,
            allocation,
            reason=f"Initial allocation to sub-agent {name}",
        )

        if not transferred:
            return None

        self._ledger.append(
            AgentSpawned(
                parent=parent.id,
                child=child_agent.id,
                allocation=allocation,
            ),
            tier=parent.tier,
        )

        if agent_class == SimpleAgent:
            child_wrapper = SimpleAgent(
                agent=child_agent,
                market=self._market,
                **agent_kwargs,
            )
        else:
            child_wrapper = agent_class(
                agent=child_agent,
                market=self._market,
                **agent_kwargs,
            )

        parent.add_subagent(child_wrapper)

        if parent.id not in self._spawned:
            self._spawned[parent.id] = []
        self._spawned[parent.id].append(child_agent.id)

        return child_wrapper

    def despawn(self, parent: BaseAgent, child: BaseAgent) -> int:
        """Despawn a sub-agent and reclaim credits.

        Returns the credits reclaimed.
        """
        child_balance = self._market.get_agent_balance(child.id)

        if child_balance > 0:
            self._market.transfer_credits(
                child.id,
                parent.id,
                child_balance,
                reason=f"Despawn reclaim from {child.agent.name}",
            )

        child.stop()
        parent.remove_subagent(child)

        if parent.id in self._spawned:
            if child.id in self._spawned[parent.id]:
                self._spawned[parent.id].remove(child.id)

        return child_balance

    def get_children(self, parent_id: AgentID) -> list[AgentID]:
        """Get IDs of all children spawned by a parent."""
        return self._spawned.get(parent_id, [])

    def get_spawn_count(self, parent_id: AgentID) -> int:
        """Get number of children spawned by a parent."""
        return len(self._spawned.get(parent_id, []))
