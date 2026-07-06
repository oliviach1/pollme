#!/usr/bin/env bash
# Deploy PollMe to Google Cloud Run.
#
# Usage:
#   GOOGLE_CLOUD_PROJECT=my-project \
#   GOOGLE_CLOUD_LOCATION=us-central1 \
#   CORS_ALLOWED_ORIGINS=https://your-service-url.run.app \
#   ./scripts/deploy_cloud_run.sh [--public]
#
# SECURITY NOTES:
#   - Secrets (GEMINI_API_KEY, BRAVE_SEARCH_API_KEY) are passed via
#     --update-secrets, NOT baked into the container image.
#     Create the secrets first:
#       gcloud secrets create GEMINI_API_KEY --replication-policy=automatic
#       echo -n "YOUR_KEY" | gcloud secrets versions add GEMINI_API_KEY --data-file=-
#       gcloud secrets create BRAVE_SEARCH_API_KEY --replication-policy=automatic
#       echo -n "YOUR_KEY" | gcloud secrets versions add BRAVE_SEARCH_API_KEY --data-file=-
#   - By default the service is private (--no-allow-unauthenticated).
#     Pass --public only for a live demo/judging session.
set -euo pipefail

cd "$(dirname "$0")/.."

: "${GOOGLE_CLOUD_PROJECT:?Set GOOGLE_CLOUD_PROJECT}"
: "${GOOGLE_CLOUD_LOCATION:=us-central1}"
: "${CORS_ALLOWED_ORIGINS:=}"

SERVICE_NAME="pollme"
IMAGE="gcr.io/${GOOGLE_CLOUD_PROJECT}/${SERVICE_NAME}:latest"
ALLOW_UNAUTH="--no-allow-unauthenticated"

for arg in "$@"; do
  [[ "$arg" == "--public" ]] && ALLOW_UNAUTH="--allow-unauthenticated" && \
    echo "WARNING: deploying with public unauthenticated access." >&2
done

echo "Building and pushing container image..."
gcloud builds submit \
  --tag "$IMAGE" \
  --project "$GOOGLE_CLOUD_PROJECT"

echo "Deploying to Cloud Run..."
gcloud run deploy "$SERVICE_NAME" \
  --image "$IMAGE" \
  --platform managed \
  --region "$GOOGLE_CLOUD_LOCATION" \
  --project "$GOOGLE_CLOUD_PROJECT" \
  --set-env-vars "^|^ENV_MODE=prod|CORS_ALLOWED_ORIGINS=${CORS_ALLOWED_ORIGINS}" \
  --update-secrets "GEMINI_API_KEY=GEMINI_API_KEY:latest" \
  --update-secrets "BRAVE_SEARCH_API_KEY=BRAVE_SEARCH_API_KEY:latest" \
  --memory 1Gi \
  --timeout 120 \
  $ALLOW_UNAUTH

echo "Deployment complete."
