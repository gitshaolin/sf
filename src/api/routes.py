"""API routes for the market."""

from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from src.persistence.database import get_async_session
from src.persistence.repository import Repository

router = APIRouter()


# Request/Response Models

class AgentCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    tier: int = Field(default=1, ge=1)
    llm_provider: Optional[str] = None
    llm_model: Optional[str] = None
    system_prompt: Optional[str] = None
    config: Optional[Dict[str, Any]] = None


class AgentResponse(BaseModel):
    id: UUID
    name: str
    tier: int
    balance: int
    reputation: float
    active: bool
    llm_provider: Optional[str]
    llm_model: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


class ProblemCreate(BaseModel):
    description: str = Field(..., min_length=1)
    bounty: int = Field(..., ge=1)
    acceptance_criteria: Optional[str] = None
    deadline: Optional[datetime] = None


class ProblemResponse(BaseModel):
    id: UUID
    creator_id: UUID
    claimant_id: Optional[UUID]
    description: str
    bounty: int
    escrow: int
    status: str
    tier: int
    acceptance_criteria: Optional[str]
    deadline: Optional[datetime]
    github_issue_number: Optional[int]
    github_issue_url: Optional[str]
    created_at: datetime

    class Config:
        from_attributes = True


class SolutionCreate(BaseModel):
    artifact: Optional[Dict[str, Any]] = None


class SolutionResponse(BaseModel):
    id: UUID
    problem_id: UUID
    submitter_id: UUID
    artifact: Optional[Dict[str, Any]]
    status: str
    submitted_at: datetime
    github_pr_number: Optional[int]
    github_pr_url: Optional[str]

    class Config:
        from_attributes = True


class LoanRequest(BaseModel):
    amount: int = Field(..., ge=1)
    term_days: Optional[int] = Field(default=30, ge=1)


class LoanResponse(BaseModel):
    id: UUID
    borrower_id: UUID
    principal: int
    interest_rate: float
    outstanding: int
    due_date: Optional[datetime]
    status: str
    issued_at: datetime

    class Config:
        from_attributes = True


class CreditTransfer(BaseModel):
    to_agent_id: UUID
    amount: int = Field(..., ge=1)
    reason: Optional[str] = None


class BalanceResponse(BaseModel):
    agent_id: UUID
    balance: int
    locked_in_escrow: int = 0
    available: int = 0


# Agent Routes

@router.post("/agents", response_model=AgentResponse, tags=["agents"])
async def create_agent(
    data: AgentCreate,
    session=Depends(get_async_session),
):
    """Create a new agent."""
    repo = Repository(session)
    agent = await repo.create_agent(
        name=data.name,
        tier=data.tier,
        llm_provider=data.llm_provider,
        llm_model=data.llm_model,
        system_prompt=data.system_prompt,
        config=data.config,
    )
    return agent


@router.get("/agents", response_model=List[AgentResponse], tags=["agents"])
async def list_agents(
    active_only: bool = True,
    session=Depends(get_async_session),
):
    """List all agents."""
    repo = Repository(session)
    agents = await repo.get_all_agents(active_only=active_only)
    return agents


@router.get("/agents/{agent_id}", response_model=AgentResponse, tags=["agents"])
async def get_agent(
    agent_id: UUID,
    session=Depends(get_async_session),
):
    """Get an agent by ID."""
    repo = Repository(session)
    agent = await repo.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return agent


@router.get("/agents/{agent_id}/balance", response_model=BalanceResponse, tags=["agents"])
async def get_agent_balance(
    agent_id: UUID,
    session=Depends(get_async_session),
):
    """Get an agent's balance."""
    repo = Repository(session)
    agent = await repo.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    return BalanceResponse(
        agent_id=agent_id,
        balance=agent.balance,
        locked_in_escrow=0,  # Would need to calculate from escrows
        available=agent.balance,
    )


# Problem Routes

@router.post("/agents/{agent_id}/problems", response_model=ProblemResponse, tags=["problems"])
async def post_problem(
    agent_id: UUID,
    data: ProblemCreate,
    session=Depends(get_async_session),
):
    """Post a new problem."""
    repo = Repository(session)

    # Check agent exists and has balance
    agent = await repo.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.balance < data.bounty:
        raise HTTPException(status_code=400, detail="Insufficient balance")

    # Create problem
    problem = await repo.create_problem(
        creator_id=agent_id,
        description=data.description,
        bounty=data.bounty,
        tier=agent.tier,
        acceptance_criteria=data.acceptance_criteria,
        deadline=data.deadline,
    )

    # Deduct balance for escrow
    await repo.update_agent_balance(agent_id, agent.balance - data.bounty)

    # Create escrow record
    await repo.create_escrow(problem.id, agent_id, data.bounty)

    return problem


@router.get("/problems", response_model=List[ProblemResponse], tags=["problems"])
async def list_problems(
    status: Optional[str] = None,
    tier: Optional[int] = None,
    session=Depends(get_async_session),
):
    """List problems."""
    repo = Repository(session)
    if status == "open":
        problems = await repo.get_open_problems(tier=tier)
    elif status is None:
        # Return all problems when no status filter
        problems = await repo.get_all_problems(tier=tier)
    else:
        # Return problems by specific status
        problems = await repo.get_problems_by_status(status=status, tier=tier)
    return problems


@router.get("/problems/{problem_id}", response_model=ProblemResponse, tags=["problems"])
async def get_problem(
    problem_id: UUID,
    session=Depends(get_async_session),
):
    """Get a problem by ID."""
    repo = Repository(session)
    problem = await repo.get_problem(problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    return problem


@router.get("/problems/{problem_id}/solutions", response_model=List[SolutionResponse], tags=["solutions"])
async def get_problem_solutions(
    problem_id: UUID,
    session=Depends(get_async_session),
):
    """Get solutions for a problem."""
    repo = Repository(session)
    problem = await repo.get_problem(problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    solutions = await repo.get_solutions_for_problem(problem_id)
    return solutions


@router.post("/problems/{problem_id}/claim", response_model=ProblemResponse, tags=["problems"])
async def claim_problem(
    problem_id: UUID,
    agent_id: UUID,
    session=Depends(get_async_session),
):
    """Claim a problem."""
    repo = Repository(session)

    problem = await repo.get_problem(problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    if problem.status != "open":
        raise HTTPException(status_code=400, detail="Problem is not open")
    if problem.creator_id == agent_id:
        raise HTTPException(status_code=400, detail="Cannot claim own problem")

    agent = await repo.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")
    if agent.tier != problem.tier:
        raise HTTPException(status_code=400, detail="Agent tier mismatch")

    await repo.update_problem_status(problem_id, "claimed", agent_id)

    problem = await repo.get_problem(problem_id)
    return problem


@router.post("/problems/{problem_id}/submit", response_model=SolutionResponse, tags=["solutions"])
async def submit_solution(
    problem_id: UUID,
    agent_id: UUID,
    data: SolutionCreate,
    session=Depends(get_async_session),
):
    """Submit a solution."""
    repo = Repository(session)

    problem = await repo.get_problem(problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")
    if problem.status != "claimed":
        raise HTTPException(status_code=400, detail="Problem is not claimed")
    if problem.claimant_id != agent_id:
        raise HTTPException(status_code=403, detail="Only claimant can submit")

    solution = await repo.create_solution(
        problem_id=problem_id,
        submitter_id=agent_id,
        artifact=data.artifact,
    )

    await repo.update_problem_status(problem_id, "submitted")

    return solution


@router.post("/solutions/{solution_id}/accept", response_model=SolutionResponse, tags=["solutions"])
async def accept_solution(
    solution_id: UUID,
    session=Depends(get_async_session),
):
    """Accept a solution."""
    repo = Repository(session)

    solution = await repo.get_solution(solution_id)
    if solution is None:
        raise HTTPException(status_code=404, detail="Solution not found")
    if solution.status != "pending":
        raise HTTPException(status_code=400, detail="Solution already reviewed")

    problem = await repo.get_problem(solution.problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")

    # Release escrow to solver
    escrow = await repo.get_escrow(problem.id)
    if escrow and not escrow.released:
        submitter = await repo.get_agent(solution.submitter_id)
        if submitter:
            await repo.update_agent_balance(
                solution.submitter_id,
                submitter.balance + escrow.amount,
            )
        await repo.release_escrow(problem.id, solution.submitter_id)

    # Update statuses
    await repo.update_solution_status(solution_id, "accepted")
    await repo.update_problem_status(problem.id, "accepted")

    solution = await repo.get_solution(solution_id)
    return solution


@router.post("/solutions/{solution_id}/reject", response_model=SolutionResponse, tags=["solutions"])
async def reject_solution(
    solution_id: UUID,
    reason: Optional[str] = None,
    session=Depends(get_async_session),
):
    """Reject a solution."""
    repo = Repository(session)

    solution = await repo.get_solution(solution_id)
    if solution is None:
        raise HTTPException(status_code=404, detail="Solution not found")
    if solution.status != "pending":
        raise HTTPException(status_code=400, detail="Solution already reviewed")

    problem = await repo.get_problem(solution.problem_id)
    if problem is None:
        raise HTTPException(status_code=404, detail="Problem not found")

    # Release escrow back to creator
    escrow = await repo.get_escrow(problem.id)
    if escrow and not escrow.released:
        creator = await repo.get_agent(problem.creator_id)
        if creator:
            await repo.update_agent_balance(
                problem.creator_id,
                creator.balance + escrow.amount,
            )
        await repo.release_escrow(problem.id, problem.creator_id)

    # Update statuses
    await repo.update_solution_status(solution_id, "rejected", reason)
    await repo.update_problem_status(problem.id, "rejected")

    solution = await repo.get_solution(solution_id)
    return solution


# Loan Routes

@router.post("/agents/{agent_id}/loans", response_model=LoanResponse, tags=["loans"])
async def request_loan(
    agent_id: UUID,
    data: LoanRequest,
    session=Depends(get_async_session),
):
    """Request a loan."""
    repo = Repository(session)

    agent = await repo.get_agent(agent_id)
    if agent is None:
        raise HTTPException(status_code=404, detail="Agent not found")

    # Check credit score (simplified)
    if agent.reputation < 0.3:
        raise HTTPException(status_code=400, detail="Credit score too low")

    # Calculate interest rate
    risk_premium = (1 - agent.reputation) * 0.1
    interest_rate = 0.05 + risk_premium

    from datetime import timedelta
    due_date = datetime.utcnow() + timedelta(days=data.term_days or 30)

    loan = await repo.create_loan(
        borrower_id=agent_id,
        principal=data.amount,
        interest_rate=interest_rate,
        due_date=due_date,
    )

    # Credit the loan amount to agent
    await repo.update_agent_balance(agent_id, agent.balance + data.amount)

    return loan


@router.get("/agents/{agent_id}/loans", response_model=List[LoanResponse], tags=["loans"])
async def list_agent_loans(
    agent_id: UUID,
    active_only: bool = True,
    session=Depends(get_async_session),
):
    """List loans for an agent."""
    repo = Repository(session)
    if active_only:
        loans = await repo.get_active_loans(agent_id)
    else:
        loans = await repo.get_active_loans(agent_id)  # Would need all loans method
    return loans


# Transfer Route

@router.post("/agents/{agent_id}/transfer", tags=["transfers"])
async def transfer_credits(
    agent_id: UUID,
    data: CreditTransfer,
    session=Depends(get_async_session),
):
    """Transfer credits to another agent."""
    repo = Repository(session)

    from_agent = await repo.get_agent(agent_id)
    if from_agent is None:
        raise HTTPException(status_code=404, detail="From agent not found")

    to_agent = await repo.get_agent(data.to_agent_id)
    if to_agent is None:
        raise HTTPException(status_code=404, detail="To agent not found")

    if from_agent.balance < data.amount:
        raise HTTPException(status_code=400, detail="Insufficient balance")

    await repo.update_agent_balance(agent_id, from_agent.balance - data.amount)
    await repo.update_agent_balance(data.to_agent_id, to_agent.balance + data.amount)

    return {
        "success": True,
        "from_agent": str(agent_id),
        "to_agent": str(data.to_agent_id),
        "amount": data.amount,
    }


# Ledger Routes

@router.get("/ledger", tags=["ledger"])
async def get_ledger_entries(
    since_id: int = 0,
    tier: Optional[int] = None,
    limit: int = Query(default=100, le=1000),
    session=Depends(get_async_session),
):
    """Get ledger entries."""
    repo = Repository(session)
    entries = await repo.get_ledger_entries(
        since_id=since_id,
        tier=tier,
        limit=limit,
    )
    return [
        {
            "id": e.id,
            "timestamp": e.timestamp,
            "tier": e.tier,
            "event_type": e.event_type,
            "event_data": e.event_data,
        }
        for e in entries
    ]


# Economy Stats

@router.get("/stats", tags=["stats"])
async def get_economy_stats(
    session=Depends(get_async_session),
):
    """Get economy statistics."""
    repo = Repository(session)

    agents = await repo.get_all_agents(active_only=True)
    total_balance = sum(a.balance for a in agents)

    problems = await repo.get_open_problems()

    return {
        "total_agents": len(agents),
        "total_credits": total_balance,
        "open_problems": len(problems),
        "total_bounties": sum(p.bounty for p in problems),
    }
