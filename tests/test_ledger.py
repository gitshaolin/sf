"""Tests for the ledger module."""

import pytest
from uuid import uuid4

from src.core.ledger import Ledger
from src.core.types import (
    CreditTransfer,
    ProblemCreated,
    AgentSpawned,
)


class TestLedger:
    def test_append_and_retrieve(self):
        ledger = Ledger()
        agent_id = uuid4()
        ledger.register_agent(agent_id, tier=1)

        event = CreditTransfer(
            from_agent=None,
            to_agent=agent_id,
            amount=100,
            reason="genesis",
        )

        entry = ledger.append(event, tier=1)

        assert entry.id == 1
        assert entry.tier == 1
        assert entry.event == event

    def test_sequential_ids(self):
        ledger = Ledger()
        agent_id = uuid4()
        ledger.register_agent(agent_id, tier=1)

        for i in range(5):
            event = CreditTransfer(
                from_agent=None,
                to_agent=agent_id,
                amount=10,
            )
            entry = ledger.append(event, tier=1)
            assert entry.id == i + 1

    def test_tier_visibility_same_tier(self):
        ledger = Ledger()
        agent1 = uuid4()
        agent2 = uuid4()

        ledger.register_agent(agent1, tier=1)
        ledger.register_agent(agent2, tier=1)

        event = CreditTransfer(from_agent=agent1, to_agent=agent2, amount=50)
        ledger.append(event, tier=1)

        entries = ledger.get_entries(agent1)
        assert len(entries) == 1

        entries = ledger.get_entries(agent2)
        assert len(entries) == 1

    def test_tier_visibility_parent_sees_child(self):
        ledger = Ledger()
        parent = uuid4()
        child = uuid4()

        ledger.register_agent(parent, tier=1)
        ledger.register_agent(child, tier=2, parent=parent)

        event = CreditTransfer(from_agent=parent, to_agent=child, amount=100)
        ledger.append(event, tier=2)

        entries = ledger.get_entries(parent)
        assert len(entries) == 1

    def test_tier_visibility_child_cannot_see_sibling(self):
        ledger = Ledger()
        parent = uuid4()
        child1 = uuid4()
        child2 = uuid4()

        ledger.register_agent(parent, tier=1)
        ledger.register_agent(child1, tier=2, parent=parent)
        ledger.register_agent(child2, tier=2, parent=parent)

        event = CreditTransfer(from_agent=parent, to_agent=child1, amount=50)
        ledger.append(event, tier=2)

        entries = ledger.get_entries(child2)
        assert len(entries) == 0

    def test_get_entries_since_id(self):
        ledger = Ledger()
        agent_id = uuid4()
        ledger.register_agent(agent_id, tier=1)

        for i in range(5):
            event = CreditTransfer(from_agent=None, to_agent=agent_id, amount=10)
            ledger.append(event, tier=1)

        entries = ledger.get_entries(agent_id, since_id=3)
        assert len(entries) == 2
        assert entries[0].id == 4
        assert entries[1].id == 5

    def test_get_entries_with_limit(self):
        ledger = Ledger()
        agent_id = uuid4()
        ledger.register_agent(agent_id, tier=1)

        for i in range(10):
            event = CreditTransfer(from_agent=None, to_agent=agent_id, amount=10)
            ledger.append(event, tier=1)

        entries = ledger.get_entries(agent_id, limit=3)
        assert len(entries) == 3

    def test_get_entries_by_tier(self):
        ledger = Ledger()

        event1 = ProblemCreated(problem=uuid4(), creator=uuid4(), bounty=100)
        event2 = ProblemCreated(problem=uuid4(), creator=uuid4(), bounty=200)

        ledger.append(event1, tier=1)
        ledger.append(event2, tier=2)

        tier1_entries = ledger.get_entries_by_tier(tier=1)
        assert len(tier1_entries) == 1
        assert tier1_entries[0].event == event1

        tier2_entries = ledger.get_entries_by_tier(tier=2)
        assert len(tier2_entries) == 1
        assert tier2_entries[0].event == event2

    def test_len(self):
        ledger = Ledger()
        assert len(ledger) == 0

        for i in range(3):
            event = CreditTransfer(from_agent=None, to_agent=uuid4(), amount=10)
            ledger.append(event, tier=1)

        assert len(ledger) == 3
