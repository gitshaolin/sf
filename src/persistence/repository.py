"""Repository pattern for database operations."""

from datetime import datetime
from typing import List, Optional
from uuid import UUID

from sqlalchemy import select, update, and_, or_
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from .models import (
    AgentModel,
    EscrowModel,
    GitHubMappingModel,
    LedgerEntryModel,
    LLMUsageModel,
    LoanModel,
    ProblemModel,
    ServiceModel,
    SolutionModel,
)


class Repository:
    """Repository for database operations."""

    def __init__(self, session: Session | AsyncSession):
        self.session = session
        self._is_async = isinstance(session, AsyncSession)

    # Agent operations

    async def create_agent(
        self,
        name: str,
        tier: int = 1,
        balance: int = 0,
        parent_id: UUID | None = None,
        reputation: float = 1.0,
        llm_provider: str | None = None,
        llm_model: str | None = None,
        system_prompt: str | None = None,
        config: dict | None = None,
    ) -> AgentModel:
        """Create a new agent."""
        agent = AgentModel(
            name=name,
            tier=tier,
            balance=balance,
            parent_id=parent_id,
            reputation=reputation,
            llm_provider=llm_provider,
            llm_model=llm_model,
            system_prompt=system_prompt,
            config=config,
        )
        self.session.add(agent)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return agent

    async def get_agent(self, agent_id: UUID) -> AgentModel | None:
        """Get agent by ID."""
        if self._is_async:
            result = await self.session.execute(
                select(AgentModel).where(AgentModel.id == agent_id)
            )
            return result.scalar_one_or_none()
        return self.session.get(AgentModel, agent_id)

    async def get_agent_by_name(self, name: str) -> AgentModel | None:
        """Get agent by name."""
        stmt = select(AgentModel).where(AgentModel.name == name)
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.scalar_one_or_none()
        return self.session.execute(stmt).scalar_one_or_none()

    async def get_all_agents(self, active_only: bool = True) -> List[AgentModel]:
        """Get all agents."""
        stmt = select(AgentModel)
        if active_only:
            stmt = stmt.where(AgentModel.active == True)
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def update_agent_balance(self, agent_id: UUID, balance: int) -> bool:
        """Update agent's balance."""
        stmt = (
            update(AgentModel)
            .where(AgentModel.id == agent_id)
            .values(balance=balance, updated_at=datetime.utcnow())
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.rowcount > 0
        result = self.session.execute(stmt)
        return result.rowcount > 0

    async def update_agent_reputation(self, agent_id: UUID, reputation: float) -> bool:
        """Update agent's reputation."""
        stmt = (
            update(AgentModel)
            .where(AgentModel.id == agent_id)
            .values(reputation=max(0.0, min(1.0, reputation)), updated_at=datetime.utcnow())
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.rowcount > 0
        result = self.session.execute(stmt)
        return result.rowcount > 0

    # Problem operations

    async def create_problem(
        self,
        creator_id: UUID,
        description: str,
        bounty: int,
        tier: int = 1,
        acceptance_criteria: str | None = None,
        deadline: datetime | None = None,
    ) -> ProblemModel:
        """Create a new problem."""
        problem = ProblemModel(
            creator_id=creator_id,
            description=description,
            bounty=bounty,
            escrow=bounty,
            tier=tier,
            acceptance_criteria=acceptance_criteria,
            deadline=deadline,
        )
        self.session.add(problem)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return problem

    async def get_problem(self, problem_id: UUID) -> ProblemModel | None:
        """Get problem by ID."""
        if self._is_async:
            result = await self.session.execute(
                select(ProblemModel).where(ProblemModel.id == problem_id)
            )
            return result.scalar_one_or_none()
        return self.session.get(ProblemModel, problem_id)

    async def get_open_problems(self, tier: int | None = None) -> List[ProblemModel]:
        """Get all open problems."""
        stmt = select(ProblemModel).where(ProblemModel.status == "open")
        if tier is not None:
            stmt = stmt.where(ProblemModel.tier == tier)
        stmt = stmt.order_by(ProblemModel.created_at.desc())
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def get_all_problems(self, tier: int | None = None) -> List[ProblemModel]:
        """Get all problems regardless of status."""
        stmt = select(ProblemModel)
        if tier is not None:
            stmt = stmt.where(ProblemModel.tier == tier)
        stmt = stmt.order_by(ProblemModel.created_at.desc())
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def get_problems_by_status(self, status: str, tier: int | None = None) -> List[ProblemModel]:
        """Get problems by status."""
        stmt = select(ProblemModel).where(ProblemModel.status == status)
        if tier is not None:
            stmt = stmt.where(ProblemModel.tier == tier)
        stmt = stmt.order_by(ProblemModel.created_at.desc())
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def get_problems_by_creator(self, creator_id: UUID) -> List[ProblemModel]:
        """Get problems created by an agent."""
        stmt = select(ProblemModel).where(ProblemModel.creator_id == creator_id)
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def get_claimed_problems(self, claimant_id: UUID) -> List[ProblemModel]:
        """Get problems claimed by an agent."""
        stmt = select(ProblemModel).where(
            and_(
                ProblemModel.claimant_id == claimant_id,
                ProblemModel.status.in_(["claimed", "submitted"])
            )
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def update_problem_status(
        self,
        problem_id: UUID,
        status: str,
        claimant_id: UUID | None = None,
    ) -> bool:
        """Update problem status."""
        values = {"status": status, "updated_at": datetime.utcnow()}
        if claimant_id is not None:
            values["claimant_id"] = claimant_id
        stmt = update(ProblemModel).where(ProblemModel.id == problem_id).values(**values)
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.rowcount > 0
        result = self.session.execute(stmt)
        return result.rowcount > 0

    async def set_problem_github_issue(
        self,
        problem_id: UUID,
        issue_number: int,
        issue_url: str,
    ) -> bool:
        """Set GitHub issue for a problem."""
        stmt = (
            update(ProblemModel)
            .where(ProblemModel.id == problem_id)
            .values(github_issue_number=issue_number, github_issue_url=issue_url)
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.rowcount > 0
        result = self.session.execute(stmt)
        return result.rowcount > 0

    # Solution operations

    async def create_solution(
        self,
        problem_id: UUID,
        submitter_id: UUID,
        artifact: dict | None = None,
    ) -> SolutionModel:
        """Create a new solution."""
        solution = SolutionModel(
            problem_id=problem_id,
            submitter_id=submitter_id,
            artifact=artifact,
        )
        self.session.add(solution)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return solution

    async def get_solution(self, solution_id: UUID) -> SolutionModel | None:
        """Get solution by ID."""
        if self._is_async:
            result = await self.session.execute(
                select(SolutionModel).where(SolutionModel.id == solution_id)
            )
            return result.scalar_one_or_none()
        return self.session.get(SolutionModel, solution_id)

    async def get_solutions_for_problem(self, problem_id: UUID) -> List[SolutionModel]:
        """Get all solutions for a problem."""
        stmt = select(SolutionModel).where(SolutionModel.problem_id == problem_id)
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def update_solution_status(
        self,
        solution_id: UUID,
        status: str,
        rejection_reason: str | None = None,
    ) -> bool:
        """Update solution status."""
        values = {"status": status, "reviewed_at": datetime.utcnow()}
        if rejection_reason:
            values["rejection_reason"] = rejection_reason
        stmt = update(SolutionModel).where(SolutionModel.id == solution_id).values(**values)
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.rowcount > 0
        result = self.session.execute(stmt)
        return result.rowcount > 0

    # Loan operations

    async def create_loan(
        self,
        borrower_id: UUID,
        principal: int,
        interest_rate: float,
        due_date: datetime,
    ) -> LoanModel:
        """Create a new loan."""
        loan = LoanModel(
            borrower_id=borrower_id,
            principal=principal,
            interest_rate=interest_rate,
            outstanding=principal,
            due_date=due_date,
        )
        self.session.add(loan)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return loan

    async def get_loan(self, loan_id: UUID) -> LoanModel | None:
        """Get loan by ID."""
        if self._is_async:
            result = await self.session.execute(
                select(LoanModel).where(LoanModel.id == loan_id)
            )
            return result.scalar_one_or_none()
        return self.session.get(LoanModel, loan_id)

    async def get_active_loans(self, borrower_id: UUID) -> List[LoanModel]:
        """Get active loans for a borrower."""
        stmt = select(LoanModel).where(
            and_(LoanModel.borrower_id == borrower_id, LoanModel.status == "active")
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def get_overdue_loans(self) -> List[LoanModel]:
        """Get all overdue loans."""
        stmt = select(LoanModel).where(
            and_(
                LoanModel.status == "active",
                LoanModel.due_date < datetime.utcnow(),
                LoanModel.outstanding > 0,
            )
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    # Ledger operations

    async def create_ledger_entry(
        self,
        event_type: str,
        event_data: dict,
        tier: int = 1,
    ) -> LedgerEntryModel:
        """Create a new ledger entry."""
        entry = LedgerEntryModel(
            event_type=event_type,
            event_data=event_data,
            tier=tier,
        )
        self.session.add(entry)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return entry

    async def get_ledger_entries(
        self,
        since_id: int = 0,
        tier: int | None = None,
        limit: int = 100,
    ) -> List[LedgerEntryModel]:
        """Get ledger entries."""
        stmt = select(LedgerEntryModel).where(LedgerEntryModel.id > since_id)
        if tier is not None:
            stmt = stmt.where(LedgerEntryModel.tier == tier)
        stmt = stmt.order_by(LedgerEntryModel.id).limit(limit)
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    async def get_unsynced_ledger_entries(self, limit: int = 100) -> List[LedgerEntryModel]:
        """Get ledger entries not yet synced to GitHub."""
        stmt = (
            select(LedgerEntryModel)
            .where(LedgerEntryModel.github_synced == False)
            .order_by(LedgerEntryModel.id)
            .limit(limit)
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    # Escrow operations

    async def create_escrow(
        self,
        problem_id: UUID,
        creator_id: UUID,
        amount: int,
    ) -> EscrowModel:
        """Create an escrow record."""
        escrow = EscrowModel(
            problem_id=problem_id,
            creator_id=creator_id,
            amount=amount,
        )
        self.session.add(escrow)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return escrow

    async def get_escrow(self, problem_id: UUID) -> EscrowModel | None:
        """Get escrow for a problem."""
        stmt = select(EscrowModel).where(EscrowModel.problem_id == problem_id)
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.scalar_one_or_none()
        return self.session.execute(stmt).scalar_one_or_none()

    async def release_escrow(
        self,
        problem_id: UUID,
        released_to: UUID,
    ) -> bool:
        """Release escrow."""
        stmt = (
            update(EscrowModel)
            .where(and_(EscrowModel.problem_id == problem_id, EscrowModel.released == False))
            .values(released=True, released_to=released_to, released_at=datetime.utcnow())
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.rowcount > 0
        result = self.session.execute(stmt)
        return result.rowcount > 0

    # GitHub mapping operations

    async def create_github_mapping(
        self,
        entity_type: str,
        entity_id: UUID,
        github_type: str,
        github_repo: str,
        github_number: int,
        github_url: str | None = None,
    ) -> GitHubMappingModel:
        """Create a GitHub mapping."""
        mapping = GitHubMappingModel(
            entity_type=entity_type,
            entity_id=entity_id,
            github_type=github_type,
            github_repo=github_repo,
            github_number=github_number,
            github_url=github_url,
        )
        self.session.add(mapping)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return mapping

    async def get_github_mapping_by_entity(
        self,
        entity_type: str,
        entity_id: UUID,
    ) -> GitHubMappingModel | None:
        """Get GitHub mapping by entity."""
        stmt = select(GitHubMappingModel).where(
            and_(
                GitHubMappingModel.entity_type == entity_type,
                GitHubMappingModel.entity_id == entity_id,
            )
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.scalar_one_or_none()
        return self.session.execute(stmt).scalar_one_or_none()

    async def get_github_mapping_by_github(
        self,
        github_repo: str,
        github_number: int,
    ) -> GitHubMappingModel | None:
        """Get GitHub mapping by GitHub issue/PR."""
        stmt = select(GitHubMappingModel).where(
            and_(
                GitHubMappingModel.github_repo == github_repo,
                GitHubMappingModel.github_number == github_number,
            )
        )
        if self._is_async:
            result = await self.session.execute(stmt)
            return result.scalar_one_or_none()
        return self.session.execute(stmt).scalar_one_or_none()

    # LLM usage operations

    async def record_llm_usage(
        self,
        agent_id: UUID,
        provider: str,
        model: str,
        input_tokens: int,
        output_tokens: int,
        cost_credits: float,
        request_id: str | None = None,
        context: str | None = None,
    ) -> LLMUsageModel:
        """Record LLM usage."""
        usage = LLMUsageModel(
            agent_id=agent_id,
            provider=provider,
            model=model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_credits=cost_credits,
            request_id=request_id,
            context=context,
        )
        self.session.add(usage)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return usage

    async def get_agent_llm_usage(
        self,
        agent_id: UUID,
        since: datetime | None = None,
    ) -> List[LLMUsageModel]:
        """Get LLM usage for an agent."""
        stmt = select(LLMUsageModel).where(LLMUsageModel.agent_id == agent_id)
        if since:
            stmt = stmt.where(LLMUsageModel.created_at >= since)
        stmt = stmt.order_by(LLMUsageModel.created_at.desc())
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())

    # Service operations

    async def register_service(
        self,
        agent_id: UUID,
        service_type: str,
        name: str,
        cost_per_request: float,
        endpoint: str | None = None,
        config: dict | None = None,
    ) -> ServiceModel:
        """Register a service."""
        service = ServiceModel(
            agent_id=agent_id,
            service_type=service_type,
            name=name,
            cost_per_request=cost_per_request,
            endpoint=endpoint,
            config=config,
        )
        self.session.add(service)
        if self._is_async:
            await self.session.flush()
        else:
            self.session.flush()
        return service

    async def get_active_services(self, service_type: str | None = None) -> List[ServiceModel]:
        """Get active services."""
        stmt = select(ServiceModel).where(ServiceModel.active == True)
        if service_type:
            stmt = stmt.where(ServiceModel.service_type == service_type)
        if self._is_async:
            result = await self.session.execute(stmt)
            return list(result.scalars().all())
        return list(self.session.execute(stmt).scalars().all())
