#!/usr/bin/env bash
# Upgrade an existing paired bot. Leave the Instagram and OAuth secrets in place.
set -euo pipefail
cd "$(dirname "$0")"
project=${1:?Provide Google Cloud project}
region=${2:-us-central1}
mode=${3:-light}
[[ "$mode" == light || "$mode" == full ]] || exit 2
name=sheelgrab-instabot
args=(--project="$project" --region="$region")
queue=(--project="$project" --location="$region")
sa=$(gcloud run services describe "$name" "${args[@]}" --format='value(spec.template.spec.serviceAccountName)')
url=$(gcloud run services describe "$name" "${args[@]}" --format='value(status.url)')
[[ "$sa" == *@*.gserviceaccount.com && "$url" == https://*.run.app ]] || exit 1
curl -fsS "$url/.well-known/oauth-protected-resource/mcp" >/dev/null || {
  echo 'Enable the AI inbox before deploying automatic analysis.' >&2
  exit 1
}
gcloud tasks queues describe sheelgrab-analysis "${queue[@]}" >/dev/null 2>&1 ||
  gcloud tasks queues create sheelgrab-analysis "${queue[@]}" --max-concurrent-dispatches=1 --max-dispatches-per-second=1 --max-attempts=4 --min-backoff=30s
gcloud tasks queues add-iam-policy-binding sheelgrab-analysis "${queue[@]}" --member="serviceAccount:$sa" --role=roles/cloudtasks.enqueuer >/dev/null
gcloud run deploy "$name" "${args[@]}" --source=. --timeout=900s --update-env-vars="REEL_ANALYSIS=$mode,SEPARATE_ANALYSIS_QUEUE=1"
curl -fsS "$url/health"
curl -fsS "$url/.well-known/oauth-protected-resource/mcp" >/dev/null
printf '\nAutomatic analysis (%s) deployed. Refresh MCP tools and send a new reel.\n' "$mode"
