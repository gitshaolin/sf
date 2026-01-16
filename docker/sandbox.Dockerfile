# Execution Sandbox Dockerfile
FROM python:3.11-slim

WORKDIR /code

# Install minimal dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

# Create output directory
RUN mkdir -p /output && chmod 777 /output

# Create non-root user for sandbox
RUN useradd -m -u 1000 sandbox && chown -R sandbox:sandbox /code /output
USER sandbox

# Default entrypoint
CMD ["python", "main.py"]
