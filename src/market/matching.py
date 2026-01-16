"""Problem-agent matching logic."""

from dataclasses import dataclass
from typing import Callable

from src.core.types import Agent, AgentID, Problem, ProblemID


@dataclass
class MatchScore:
    """Score for a problem-agent match."""

    agent_id: AgentID
    problem_id: ProblemID
    score: float
    reasons: list[str]


class ProblemMatcher:
    """Matches problems with suitable agents."""

    def __init__(self):
        self._agent_capabilities: dict[AgentID, set[str]] = {}
        self._agent_preferences: dict[AgentID, dict[str, float]] = {}

    def register_capabilities(
        self, agent_id: AgentID, capabilities: set[str]
    ) -> None:
        """Register an agent's capabilities."""
        self._agent_capabilities[agent_id] = capabilities

    def register_preferences(
        self, agent_id: AgentID, preferences: dict[str, float]
    ) -> None:
        """Register an agent's preferences (topic -> weight)."""
        self._agent_preferences[agent_id] = preferences

    def extract_requirements(self, problem: Problem) -> set[str]:
        """Extract capability requirements from problem description."""
        keywords = set()
        description_lower = problem.description.lower()

        common_keywords = [
            "python",
            "javascript",
            "api",
            "database",
            "testing",
            "frontend",
            "backend",
            "ml",
            "data",
            "security",
            "devops",
            "design",
        ]

        for kw in common_keywords:
            if kw in description_lower:
                keywords.add(kw)

        return keywords

    def calculate_match_score(
        self,
        agent: Agent,
        problem: Problem,
        get_balance: Callable[[AgentID], int] | None = None,
    ) -> MatchScore:
        """Calculate how well an agent matches a problem."""
        reasons = []
        score = 0.0

        capabilities = self._agent_capabilities.get(agent.id, set())
        requirements = self.extract_requirements(problem)

        if requirements:
            overlap = len(capabilities & requirements)
            capability_score = overlap / len(requirements)
            score += capability_score * 0.4
            if capability_score > 0.5:
                reasons.append(f"Matches {overlap}/{len(requirements)} requirements")

        reputation_score = agent.reputation * 0.3
        score += reputation_score
        if agent.reputation > 0.8:
            reasons.append("High reputation")

        if get_balance:
            balance = get_balance(agent.id)
            if balance >= problem.bounty:
                score += 0.1
                reasons.append("Sufficient balance")

        preferences = self._agent_preferences.get(agent.id, {})
        if preferences:
            pref_score = 0.0
            for req in requirements:
                if req in preferences:
                    pref_score += preferences[req]
            if pref_score > 0:
                score += min(0.2, pref_score * 0.1)
                reasons.append("Matches preferences")

        return MatchScore(
            agent_id=agent.id,
            problem_id=problem.id,
            score=min(1.0, score),
            reasons=reasons,
        )

    def find_matches(
        self,
        problem: Problem,
        agents: list[Agent],
        get_balance: Callable[[AgentID], int] | None = None,
        min_score: float = 0.3,
        limit: int = 10,
    ) -> list[MatchScore]:
        """Find agents that match a problem."""
        matches = []

        for agent in agents:
            if agent.tier != problem.tier:
                continue
            if not agent.active:
                continue

            match = self.calculate_match_score(agent, problem, get_balance)
            if match.score >= min_score:
                matches.append(match)

        matches.sort(key=lambda m: m.score, reverse=True)
        return matches[:limit]

    def recommend_problems(
        self,
        agent: Agent,
        problems: list[Problem],
        get_balance: Callable[[AgentID], int] | None = None,
        limit: int = 10,
    ) -> list[MatchScore]:
        """Recommend problems for an agent."""
        matches = []

        for problem in problems:
            if problem.tier != agent.tier:
                continue

            match = self.calculate_match_score(agent, problem, get_balance)
            if match.score > 0:
                matches.append(match)

        matches.sort(key=lambda m: m.score, reverse=True)
        return matches[:limit]
