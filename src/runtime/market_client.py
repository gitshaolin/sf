"""HTTP client for interacting with the Market API."""

import logging
from typing import Any, Dict, List, Optional
from uuid import UUID

import httpx

logger = logging.getLogger(__name__)


class MarketAPIClient:
    """Client for interacting with the Market API."""

    def __init__(
        self,
        base_url: str = "http://localhost:8000",
        timeout: float = 30.0,
    ):
        self.base_url = base_url.rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            timeout=timeout,
            headers={"Content-Type": "application/json"},
        )

    async def close(self) -> None:
        """Close the HTTP client."""
        await self._client.aclose()

    # Agent operations

    async def get_balance(self, agent_id: str) -> int:
        """Get agent's balance."""
        try:
            response = await self._client.get(f"/api/v1/agents/{agent_id}/balance")
            response.raise_for_status()
            data = response.json()
            return data.get("balance", 0)
        except Exception as e:
            logger.error(f"Error getting balance for {agent_id}: {e}")
            return 0

    async def get_agent(self, agent_id: str) -> Optional[Dict[str, Any]]:
        """Get agent details."""
        try:
            response = await self._client.get(f"/api/v1/agents/{agent_id}")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Error getting agent {agent_id}: {e}")
            return None

    # Problem operations

    async def get_open_problems(self, tier: int = 1) -> List[Dict[str, Any]]:
        """Get open problems for a tier."""
        try:
            response = await self._client.get(
                "/api/v1/problems",
                params={"status": "open", "tier": tier},
            )
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Error getting open problems: {e}")
            return []

    async def get_problem(self, problem_id: str) -> Optional[Dict[str, Any]]:
        """Get a specific problem."""
        try:
            response = await self._client.get(f"/api/v1/problems/{problem_id}")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Error getting problem {problem_id}: {e}")
            return None

    async def get_claimed_problems(self, agent_id: str) -> List[Dict[str, Any]]:
        """Get problems claimed by an agent."""
        try:
            # Get all problems and filter by claimant
            response = await self._client.get("/api/v1/problems")
            response.raise_for_status()
            problems = response.json()
            return [
                p for p in problems
                if p.get("claimant_id") == agent_id and p.get("status") == "claimed"
            ]
        except Exception as e:
            logger.error(f"Error getting claimed problems for {agent_id}: {e}")
            return []

    async def get_posted_problems(self, agent_id: str) -> List[Dict[str, Any]]:
        """Get problems posted by an agent."""
        try:
            response = await self._client.get("/api/v1/problems")
            response.raise_for_status()
            problems = response.json()
            return [p for p in problems if p.get("creator_id") == agent_id]
        except Exception as e:
            logger.error(f"Error getting posted problems for {agent_id}: {e}")
            return []

    async def claim_problem(
        self,
        problem_id: str,
        agent_id: str,
    ) -> Dict[str, Any]:
        """Claim a problem."""
        try:
            response = await self._client.post(
                f"/api/v1/problems/{problem_id}/claim",
                params={"agent_id": agent_id},
            )
            response.raise_for_status()
            return {"success": True, "problem": response.json()}
        except httpx.HTTPStatusError as e:
            error_detail = e.response.json().get("detail", str(e))
            logger.error(f"Error claiming problem {problem_id}: {error_detail}")
            return {"success": False, "error": error_detail}
        except Exception as e:
            logger.error(f"Error claiming problem {problem_id}: {e}")
            return {"success": False, "error": str(e)}

    async def submit_solution(
        self,
        problem_id: str,
        agent_id: str,
        artifact: Any,
    ) -> Dict[str, Any]:
        """Submit a solution."""
        try:
            response = await self._client.post(
                f"/api/v1/problems/{problem_id}/submit",
                params={"agent_id": agent_id},
                json={"artifact": artifact},
            )
            response.raise_for_status()
            return {"success": True, "solution": response.json()}
        except httpx.HTTPStatusError as e:
            error_detail = e.response.json().get("detail", str(e))
            logger.error(f"Error submitting solution: {error_detail}")
            return {"success": False, "error": error_detail}
        except Exception as e:
            logger.error(f"Error submitting solution: {e}")
            return {"success": False, "error": str(e)}

    async def post_problem(
        self,
        creator_id: str,
        description: str,
        bounty: int,
        acceptance_criteria: str | None = None,
    ) -> Dict[str, Any]:
        """Post a new problem."""
        try:
            response = await self._client.post(
                f"/api/v1/agents/{creator_id}/problems",
                json={
                    "description": description,
                    "bounty": bounty,
                    "acceptance_criteria": acceptance_criteria,
                },
            )
            response.raise_for_status()
            return {"success": True, "problem": response.json()}
        except httpx.HTTPStatusError as e:
            error_detail = e.response.json().get("detail", str(e))
            logger.error(f"Error posting problem: {error_detail}")
            return {"success": False, "error": error_detail}
        except Exception as e:
            logger.error(f"Error posting problem: {e}")
            return {"success": False, "error": str(e)}

    # Loan operations

    async def get_active_loans(self, agent_id: str) -> List[Dict[str, Any]]:
        """Get active loans for an agent."""
        try:
            response = await self._client.get(
                f"/api/v1/agents/{agent_id}/loans",
                params={"active_only": True},
            )
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Error getting loans for {agent_id}: {e}")
            return []

    async def request_loan(
        self,
        agent_id: str,
        amount: int,
        term_days: int = 30,
    ) -> Dict[str, Any]:
        """Request a loan."""
        try:
            response = await self._client.post(
                f"/api/v1/agents/{agent_id}/loans",
                json={"amount": amount, "term_days": term_days},
            )
            response.raise_for_status()
            return {"success": True, "loan": response.json()}
        except httpx.HTTPStatusError as e:
            error_detail = e.response.json().get("detail", str(e))
            logger.error(f"Error requesting loan: {error_detail}")
            return {"success": False, "error": error_detail}
        except Exception as e:
            logger.error(f"Error requesting loan: {e}")
            return {"success": False, "error": str(e)}

    # Solution operations

    async def get_solutions_pending_review(self, agent_id: str) -> List[Dict[str, Any]]:
        """Get pending solutions for problems posted by the agent."""
        try:
            # Get problems posted by this agent that have status 'submitted'
            response = await self._client.get("/api/v1/problems")
            response.raise_for_status()
            problems = response.json()

            # Find problems posted by agent with submitted status
            posted_submitted = [
                p for p in problems
                if p.get("creator_id") == agent_id and p.get("status") == "submitted"
            ]

            # Get solutions for these problems
            solutions = []
            for problem in posted_submitted:
                try:
                    sol_response = await self._client.get(
                        f"/api/v1/problems/{problem['id']}/solutions"
                    )
                    if sol_response.status_code == 200:
                        for sol in sol_response.json():
                            if sol.get("status") == "pending":
                                sol["problem_description"] = problem.get("description", "")
                                sol["bounty"] = problem.get("bounty", 0)
                                solutions.append(sol)
                except Exception:
                    # Fallback: create synthetic solution info from problem
                    solutions.append({
                        "id": f"pending-{problem['id']}",
                        "problem_id": problem["id"],
                        "problem_description": problem.get("description", ""),
                        "bounty": problem.get("bounty", 0),
                        "submitter_name": "worker",
                        "submitter_reputation": 1.0,
                        "status": "pending",
                    })

            return solutions
        except Exception as e:
            logger.error(f"Error getting pending solutions for {agent_id}: {e}")
            return []

    async def accept_solution(self, solution_id: str) -> Dict[str, Any]:
        """Accept a solution."""
        try:
            response = await self._client.post(f"/api/v1/solutions/{solution_id}/accept")
            response.raise_for_status()
            return {"success": True, "solution": response.json()}
        except httpx.HTTPStatusError as e:
            error_detail = e.response.json().get("detail", str(e))
            logger.error(f"Error accepting solution {solution_id}: {error_detail}")
            return {"success": False, "error": error_detail}
        except Exception as e:
            logger.error(f"Error accepting solution {solution_id}: {e}")
            return {"success": False, "error": str(e)}

    async def reject_solution(
        self,
        solution_id: str,
        reason: str | None = None,
    ) -> Dict[str, Any]:
        """Reject a solution."""
        try:
            params = {}
            if reason:
                params["reason"] = reason
            response = await self._client.post(
                f"/api/v1/solutions/{solution_id}/reject",
                params=params,
            )
            response.raise_for_status()
            return {"success": True, "solution": response.json()}
        except httpx.HTTPStatusError as e:
            error_detail = e.response.json().get("detail", str(e))
            logger.error(f"Error rejecting solution {solution_id}: {error_detail}")
            return {"success": False, "error": error_detail}
        except Exception as e:
            logger.error(f"Error rejecting solution {solution_id}: {e}")
            return {"success": False, "error": str(e)}

    # Event operations

    async def get_recent_events(self, limit: int = 20) -> List[Dict[str, Any]]:
        """Get recent ledger events."""
        try:
            response = await self._client.get(
                "/api/v1/ledger",
                params={"limit": limit},
            )
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Error getting events: {e}")
            return []

    # Stats

    async def get_stats(self) -> Dict[str, Any]:
        """Get economy stats."""
        try:
            response = await self._client.get("/api/v1/stats")
            response.raise_for_status()
            return response.json()
        except Exception as e:
            logger.error(f"Error getting stats: {e}")
            return {}
