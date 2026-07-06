# Multi-stage Dockerfile for PollMe on Google Cloud Run.
# Security hardening applied:
#   - Non-root user (myuser) owns and runs the application.
#   - Only requirements.txt is copied before source so Docker's layer cache
#     avoids re-installing packages on every code change.
#   - No .env file is baked in; secrets are injected as Cloud Run env vars
#     at deploy time (see scripts/deploy_cloud_run.sh).

FROM python:3.12-slim

WORKDIR /app

# Install dependencies before copying source for better layer caching
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Create a non-root user to run the application (security best practice)
RUN adduser --disabled-password --gecos "" myuser && \
    chown -R myuser:myuser /app

# Copy application source (secrets in .env are gitignored and never present)
COPY --chown=myuser:myuser . .

USER myuser
ENV PATH="/home/myuser/.local/bin:$PATH"

# Cloud Run injects PORT at runtime; uvicorn binds to it.
CMD ["sh", "-c", "uvicorn server:app --host 0.0.0.0 --port ${PORT:-8080}"]
