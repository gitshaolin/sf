# Agent Container Dockerfile
FROM python:3.11-slim

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl \
    git \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies
COPY requirements-agent.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

# Copy agent runtime code
COPY src/runtime/ ./src/runtime/
COPY src/llm/ ./src/llm/
COPY src/__init__.py ./src/

# Create non-root user
RUN useradd -m -u 1000 agent && chown -R agent:agent /app
USER agent

# Environment variables (set at runtime)
ENV AGENT_ID=""
ENV AGENT_NAME=""
ENV ORCHESTRATOR_URL="http://localhost:8001"

# Expose internal port
EXPOSE 8080

# Health check
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -f http://localhost:8080/health || exit 1

# Run the agent
CMD ["python", "-m", "src.runtime.agent_runner"]
