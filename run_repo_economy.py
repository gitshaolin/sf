#!/usr/bin/env python3
"""Run the repo-centric agent economy.

This script starts the Owner Agent and Worker Agents that collaborate
through GitHub issues and PRs. All state is stored in GitHub.

Usage:
    python run_repo_economy.py

Environment Variables:
    GITHUB_TOKEN - GitHub personal access token (required)
    GITHUB_ORG - GitHub organization (default: gitshaolin)
    GITHUB_REPO - GitHub repository (default: sf)
    ANTHROPIC_API_KEY - Anthropic API key (required for Claude)
    DEFAULT_LLM_PROVIDER - LLM provider (default: anthropic)
    DEFAULT_LLM_MODEL - LLM model (default: claude-sonnet-4-20250514)
"""

import asyncio
import logging
import os
import sys

# Add src to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from src.orchestrator.repo_orchestrator import (
    RepoOrchestrator,
    RepoOrchestratorConfig,
    run_repo_orchestrator,
)


def main():
    """Main entry point."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
    )
    logger = logging.getLogger(__name__)

    # Check required environment variables
    if not os.getenv("GITHUB_TOKEN"):
        logger.error("GITHUB_TOKEN environment variable is required")
        sys.exit(1)

    if not os.getenv("ANTHROPIC_API_KEY") and not os.getenv("FIREWORKS_API_KEY"):
        logger.error("At least one LLM API key is required (ANTHROPIC_API_KEY or FIREWORKS_API_KEY)")
        sys.exit(1)

    # Load configuration
    config = RepoOrchestratorConfig(
        github_token=os.getenv("GITHUB_TOKEN", ""),
        github_org=os.getenv("GITHUB_ORG", "gitshaolin"),
        github_repo=os.getenv("GITHUB_REPO", "sf"),
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        fireworks_api_key=os.getenv("FIREWORKS_API_KEY", ""),
        default_llm_provider=os.getenv("DEFAULT_LLM_PROVIDER", "anthropic"),
        default_llm_model=os.getenv("DEFAULT_LLM_MODEL", "claude-sonnet-4-20250514"),
        owner_name=os.getenv("OWNER_NAME", "owner-sf"),
        enable_owner=os.getenv("ENABLE_OWNER", "true").lower() == "true",
        enable_workers=os.getenv("ENABLE_WORKERS", "true").lower() == "true",
        worker_configs=[
            {"name": "worker-python", "preset": "python-dev"},
            {"name": "worker-frontend", "preset": "frontend-dev"},
        ],
    )

    logger.info("Starting repo-centric agent economy")
    logger.info(f"GitHub: {config.github_org}/{config.github_repo}")
    logger.info(f"Owner: {config.owner_name} (enabled: {config.enable_owner})")
    logger.info(f"Workers enabled: {config.enable_workers}")

    # Run the orchestrator
    asyncio.run(run_repo_orchestrator(config))


if __name__ == "__main__":
    main()
