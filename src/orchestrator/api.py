"""Orchestrator HTTP API."""

from typing import Any, Dict, List, Optional
from uuid import UUID

from fastapi import FastAPI, HTTPException, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from src.github.webhooks import WebhookHandler


class WebhookPayload(BaseModel):
    """GitHub webhook payload."""
    action: Optional[str] = None
    repository: Optional[Dict[str, Any]] = None
    sender: Optional[Dict[str, Any]] = None


class LLMRequest(BaseModel):
    """LLM completion request."""
    agent_id: str
    messages: List[Dict[str, str]]
    provider: Optional[str] = None
    model: Optional[str] = None
    max_tokens: int = Field(default=4096, ge=1, le=100000)
    temperature: float = Field(default=0.7, ge=0, le=2)


class AgentActionRequest(BaseModel):
    """Request to perform an action on an agent."""
    agent_id: str


def create_orchestrator_app(orchestrator=None) -> FastAPI:
    """Create the orchestrator FastAPI application."""
    app = FastAPI(
        title="Agent Market Orchestrator",
        version="1.0.0",
        description="Orchestrator API for the Agent Market Economy",
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Store orchestrator reference
    app.state.orchestrator = orchestrator

    # Health check
    @app.get("/health")
    async def health_check():
        orch = app.state.orchestrator
        if orch:
            return {
                "status": "healthy",
                "orchestrator": orch.get_status(),
            }
        return {"status": "healthy", "orchestrator": None}

    # Status endpoint
    @app.get("/status")
    async def get_status():
        orch = app.state.orchestrator
        if orch is None:
            raise HTTPException(status_code=503, detail="Orchestrator not initialized")
        return orch.get_status()

    # GitHub webhook endpoint
    @app.post("/webhooks/github")
    async def handle_github_webhook(request: Request):
        orch = app.state.orchestrator
        if orch is None or orch.webhook_handler is None:
            raise HTTPException(status_code=503, detail="Webhook handler not available")

        # Get event type and signature
        event_type = request.headers.get("X-GitHub-Event", "")
        signature = request.headers.get("X-Hub-Signature-256", "")

        # Get payload
        payload_bytes = await request.body()
        payload = await request.json()

        # Verify signature
        if not orch.webhook_handler.verify_signature(payload_bytes, signature):
            raise HTTPException(status_code=401, detail="Invalid signature")

        # Handle event
        result = await orch.webhook_handler.handle(event_type, payload)
        return result

    # LLM proxy endpoint
    @app.post("/llm/complete")
    async def llm_complete(data: LLMRequest):
        orch = app.state.orchestrator
        if orch is None or orch.llm_proxy is None:
            raise HTTPException(status_code=503, detail="LLM proxy not available")

        from src.llm.providers import LLMMessage, MessageRole

        # Convert messages
        messages = []
        for msg in data.messages:
            role = MessageRole(msg.get("role", "user"))
            messages.append(LLMMessage(role=role, content=msg.get("content", "")))

        response = await orch.llm_proxy.complete(
            agent_id=UUID(data.agent_id),
            messages=messages,
            provider=data.provider,
            model=data.model,
            max_tokens=data.max_tokens,
            temperature=data.temperature,
        )

        if not response.success:
            raise HTTPException(status_code=500, detail=response.error)

        return {
            "content": response.response.content if response.response else "",
            "input_tokens": response.response.input_tokens if response.response else 0,
            "output_tokens": response.response.output_tokens if response.response else 0,
            "cost_credits": response.cost_credits,
        }

    # LLM usage endpoint
    @app.get("/llm/usage/{agent_id}")
    async def get_llm_usage(agent_id: str):
        orch = app.state.orchestrator
        if orch is None or orch.llm_proxy is None:
            raise HTTPException(status_code=503, detail="LLM proxy not available")

        return orch.llm_proxy.get_agent_usage(UUID(agent_id))

    # Agent management endpoints
    @app.get("/agents")
    async def list_agents():
        orch = app.state.orchestrator
        if orch is None or orch.scheduler is None:
            raise HTTPException(status_code=503, detail="Scheduler not available")

        agents = []
        for agent_id, scheduled in orch.scheduler.agents.items():
            health = await scheduled.runner.health_check()
            agents.append({
                "id": str(agent_id),
                "name": scheduled.name,
                "running": scheduled.runner.running,
                "healthy": health["healthy"],
                "metrics": health["metrics"],
            })
        return agents

    @app.get("/agents/{agent_id}")
    async def get_agent(agent_id: str):
        orch = app.state.orchestrator
        if orch is None or orch.scheduler is None:
            raise HTTPException(status_code=503, detail="Scheduler not available")

        scheduled = orch.scheduler.get_agent(UUID(agent_id))
        if scheduled is None:
            raise HTTPException(status_code=404, detail="Agent not found")

        health = await scheduled.runner.health_check()
        return {
            "id": str(scheduled.agent_id),
            "name": scheduled.name,
            "config": scheduled.config.to_dict(),
            "running": scheduled.runner.running,
            "health": health,
        }

    @app.post("/agents/{agent_id}/start")
    async def start_agent(agent_id: str):
        orch = app.state.orchestrator
        if orch is None or orch.scheduler is None:
            raise HTTPException(status_code=503, detail="Scheduler not available")

        success = await orch.scheduler.start_agent(UUID(agent_id))
        if not success:
            raise HTTPException(status_code=400, detail="Failed to start agent")
        return {"status": "started"}

    @app.post("/agents/{agent_id}/stop")
    async def stop_agent(agent_id: str):
        orch = app.state.orchestrator
        if orch is None or orch.scheduler is None:
            raise HTTPException(status_code=503, detail="Scheduler not available")

        success = await orch.scheduler.stop_agent(UUID(agent_id))
        if not success:
            raise HTTPException(status_code=400, detail="Failed to stop agent")
        return {"status": "stopped"}

    @app.post("/agents/{agent_id}/restart")
    async def restart_agent(agent_id: str):
        orch = app.state.orchestrator
        if orch is None or orch.scheduler is None:
            raise HTTPException(status_code=503, detail="Scheduler not available")

        success = await orch.scheduler.restart_agent(UUID(agent_id))
        if not success:
            raise HTTPException(status_code=400, detail="Failed to restart agent")
        return {"status": "restarted"}

    # Service registry endpoints
    @app.get("/services")
    async def list_services():
        orch = app.state.orchestrator
        if orch is None or orch.service_registry is None:
            raise HTTPException(status_code=503, detail="Service registry not available")

        return orch.service_registry.list_all_services()

    @app.get("/services/stats")
    async def get_service_stats():
        orch = app.state.orchestrator
        if orch is None or orch.service_registry is None:
            raise HTTPException(status_code=503, detail="Service registry not available")

        return orch.service_registry.get_stats()

    return app
