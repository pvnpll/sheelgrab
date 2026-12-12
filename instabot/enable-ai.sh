#!/usr/bin/env bash
# Upgrade an existing sheelgrab bot without changing its Instagram credentials.
set -euo pipefail
cd "$(dirname "$0")"
project=${1:?Provide Google Cloud project}
region=${2:-us-central1}
service=sheelgrab-instabot
args=(--project="$project" --region="$region")
bucket="gs://$project-sheelgrab-media"
url=$(gcloud run services describe "$service" "${args[@]}" --format='value(status.url)')
[[ "$url" == https://*.run.app ]] || exit 1
[[ $(gcloud storage buckets describe "$bucket" --project="$project" --format='value(labels.application)') == "$service" ]] || {
  echo "Expected the dedicated sheelgrab bucket." >&2
  exit 1
}
gcloud storage buckets update "$bucket" --project="$project" --lifecycle-file=lifecycle.json
gcloud run deploy "$service" "${args[@]}" --source=. --update-env-vars="AI_INBOX=1,BOT_URL=$url"
curl -fsS "$url/health"
curl -fsS "$url/.well-known/oauth-protected-resource/mcp" | python3 -c 'import json,sys; assert json.load(sys.stdin)["resource"] == sys.argv[1]' "$url/mcp"
[[ $(curl -sS -o /dev/null -w '%{http_code}' -X POST "$url/mcp") == 401 ]]
printf '\nConnect your AI client to %s/mcp using OAuth.\n' "$url"
