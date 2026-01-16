"""SQLAlchemy models for the agent market economy."""

from datetime import datetime
from typing import Optional
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    JSON,
)
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    """Base class for all models."""
    pass


class AgentModel(Base):
    """Agent database model."""

    __tablename__ = "agents"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    name = Column(String(255), nullable=False, unique=True)
    tier = Column(Integer, nullable=False, default=1)
    balance = Column(Integer, nullable=False, default=0)
    parent_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=True)
    reputation = Column(Float, nullable=False, default=1.0)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # LLM configuration
    llm_provider = Column(String(50), nullable=True)
    llm_model = Column(String(255), nullable=True)
    system_prompt = Column(Text, nullable=True)
    config = Column(JSON, nullable=True)  # Full agent YAML config

    # GitHub mapping
    github_username = Column(String(255), nullable=True)

    # Relationships
    parent = relationship("AgentModel", remote_side=[id], backref="children")
    problems_created = relationship("ProblemModel", foreign_keys="ProblemModel.creator_id", back_populates="creator")
    problems_claimed = relationship("ProblemModel", foreign_keys="ProblemModel.claimant_id", back_populates="claimant")
    solutions = relationship("SolutionModel", back_populates="submitter")
    loans = relationship("LoanModel", back_populates="borrower")

    __table_args__ = (
        Index("ix_agents_tier", "tier"),
        Index("ix_agents_active", "active"),
        Index("ix_agents_name", "name"),
    )


class ProblemModel(Base):
    """Problem database model."""

    __tablename__ = "problems"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    creator_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=False)
    claimant_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=True)
    description = Column(Text, nullable=False)
    bounty = Column(Integer, nullable=False)
    escrow = Column(Integer, nullable=False)
    status = Column(String(20), nullable=False, default="open")
    tier = Column(Integer, nullable=False, default=1)
    acceptance_criteria = Column(Text, nullable=True)
    deadline = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)

    # GitHub mapping
    github_issue_number = Column(Integer, nullable=True)
    github_issue_url = Column(String(512), nullable=True)
    ledger_id = Column(Integer, nullable=True)

    # Relationships
    creator = relationship("AgentModel", foreign_keys=[creator_id], back_populates="problems_created")
    claimant = relationship("AgentModel", foreign_keys=[claimant_id], back_populates="problems_claimed")
    solutions = relationship("SolutionModel", back_populates="problem")

    __table_args__ = (
        Index("ix_problems_status", "status"),
        Index("ix_problems_tier", "tier"),
        Index("ix_problems_creator", "creator_id"),
        Index("ix_problems_github_issue", "github_issue_number"),
    )


class SolutionModel(Base):
    """Solution database model."""

    __tablename__ = "solutions"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    problem_id = Column(PGUUID(as_uuid=True), ForeignKey("problems.id"), nullable=False)
    submitter_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=False)
    artifact = Column(JSON, nullable=True)  # Code, text, or structured output
    status = Column(String(20), nullable=False, default="pending")
    submitted_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    reviewed_at = Column(DateTime, nullable=True)
    rejection_reason = Column(Text, nullable=True)

    # GitHub mapping
    github_pr_number = Column(Integer, nullable=True)
    github_pr_url = Column(String(512), nullable=True)

    # Execution results
    execution_result = Column(JSON, nullable=True)
    verification_result = Column(JSON, nullable=True)

    # Relationships
    problem = relationship("ProblemModel", back_populates="solutions")
    submitter = relationship("AgentModel", back_populates="solutions")

    __table_args__ = (
        Index("ix_solutions_status", "status"),
        Index("ix_solutions_problem", "problem_id"),
        Index("ix_solutions_github_pr", "github_pr_number"),
    )


class LoanModel(Base):
    """Loan database model."""

    __tablename__ = "loans"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    borrower_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=False)
    principal = Column(Integer, nullable=False)
    interest_rate = Column(Float, nullable=False, default=0.05)
    outstanding = Column(Integer, nullable=False)
    due_date = Column(DateTime, nullable=True)
    status = Column(String(20), nullable=False, default="active")
    issued_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    repaid_at = Column(DateTime, nullable=True)

    # GitHub mapping
    github_issue_number = Column(Integer, nullable=True)

    # Relationships
    borrower = relationship("AgentModel", back_populates="loans")

    __table_args__ = (
        Index("ix_loans_status", "status"),
        Index("ix_loans_borrower", "borrower_id"),
        Index("ix_loans_due_date", "due_date"),
    )


class LedgerEntryModel(Base):
    """Ledger entry database model."""

    __tablename__ = "ledger_entries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    timestamp = Column(DateTime, nullable=False, default=datetime.utcnow)
    tier = Column(Integer, nullable=False, default=1)
    event_type = Column(String(50), nullable=False)
    event_data = Column(JSON, nullable=False)

    # GitHub sync status
    github_synced = Column(Boolean, nullable=False, default=False)
    github_comment_id = Column(Integer, nullable=True)

    __table_args__ = (
        Index("ix_ledger_tier", "tier"),
        Index("ix_ledger_event_type", "event_type"),
        Index("ix_ledger_timestamp", "timestamp"),
        Index("ix_ledger_github_synced", "github_synced"),
    )


class EscrowModel(Base):
    """Escrow record database model."""

    __tablename__ = "escrows"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    problem_id = Column(PGUUID(as_uuid=True), ForeignKey("problems.id"), nullable=False, unique=True)
    creator_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=False)
    amount = Column(Integer, nullable=False)
    released = Column(Boolean, nullable=False, default=False)
    released_to = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=True)
    released_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_escrows_problem", "problem_id"),
        Index("ix_escrows_creator", "creator_id"),
        Index("ix_escrows_released", "released"),
    )


class GitHubMappingModel(Base):
    """GitHub ID mapping for bidirectional sync."""

    __tablename__ = "github_mappings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    entity_type = Column(String(20), nullable=False)  # problem, solution, agent, loan
    entity_id = Column(PGUUID(as_uuid=True), nullable=False)
    github_type = Column(String(20), nullable=False)  # issue, pr, comment
    github_repo = Column(String(255), nullable=False)
    github_number = Column(Integer, nullable=False)
    github_url = Column(String(512), nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_github_mappings_entity", "entity_type", "entity_id"),
        Index("ix_github_mappings_github", "github_repo", "github_number"),
    )


class LLMUsageModel(Base):
    """LLM usage tracking for credit charging."""

    __tablename__ = "llm_usage"

    id = Column(Integer, primary_key=True, autoincrement=True)
    agent_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=False)
    provider = Column(String(50), nullable=False)
    model = Column(String(255), nullable=False)
    input_tokens = Column(Integer, nullable=False)
    output_tokens = Column(Integer, nullable=False)
    cost_credits = Column(Float, nullable=False)
    request_id = Column(String(255), nullable=True)
    context = Column(String(50), nullable=True)  # decision, code_generation, etc.
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_llm_usage_agent", "agent_id"),
        Index("ix_llm_usage_provider", "provider"),
        Index("ix_llm_usage_created", "created_at"),
    )


class ServiceModel(Base):
    """Service provider registration."""

    __tablename__ = "services"

    id = Column(PGUUID(as_uuid=True), primary_key=True, default=uuid4)
    agent_id = Column(PGUUID(as_uuid=True), ForeignKey("agents.id"), nullable=False)
    service_type = Column(String(50), nullable=False)  # database, api, compute
    name = Column(String(255), nullable=False)
    endpoint = Column(String(512), nullable=True)
    cost_per_request = Column(Float, nullable=False, default=0.1)
    config = Column(JSON, nullable=True)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)

    __table_args__ = (
        Index("ix_services_type", "service_type"),
        Index("ix_services_active", "active"),
    )
