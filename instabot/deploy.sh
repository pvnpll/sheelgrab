#!/usr/bin/env bash
# Run from this repo in Google Cloud Shell. No credentials in command arguments.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
export IG_LOGIN=${IG_LOGIN:-instagram}
[[ $IG_LOGIN == instagram || $IG_LOGIN == unified ]] || exit 2
: "${PROJECT_ID:?Choose a Google Cloud project}"
: "${IG_ACCOUNT_ID:?Set the Instagram professional account ID from Instagram Login}"
: "${GRAPH_VERSION:?Set the app Graph API version, including v}"
[[ $IG_ACCOUNT_ID =~ ^[0-9]+$ && $GRAPH_VERSION =~ ^v[0-9]+\.[0-9]+$ ]] || exit 2
region=${REGION:-us-central1}
name=sheelgrab-instabot
sa="$name@$PROJECT_ID.iam.gserviceaccount.com"
bucket="$PROJECT_ID-sheelgrab-media"
export CLOUDSDK_CORE_PROJECT="$PROJECT_ID"
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com cloudtasks.googleapis.com storage.googleapis.com iamcredentials.googleapis.com secretmanager.googleapis.com iam.googleapis.com
gcloud iam service-accounts describe "$sa" >/dev/null 2>&1 || gcloud iam service-accounts create "$name"
for var in META_APP_SECRET VERIFY_TOKEN IG_TOKEN TASK_SECRET; do
  id="sheelgrab-${var//_/-}"
  if [[ "$var" == IG_TOKEN ]]; then id="sheelgrab-IG-TOKEN-$IG_ACCOUNT_ID"; fi
  if ! gcloud secrets describe "$id" >/dev/null 2>&1; then
    if [[ "$var" == IG_TOKEN && -n "${ig_input:-}" ]]; then
      value=$ig_input
    elif [[ "$var" == TASK_SECRET ]]; then
      value=$(openssl rand -hex 32)
    else
      read -rs -p "Enter $var (hidden): " value
      echo
    fi
    [[ -n "$value" ]] || exit 2
    printf %s "$value" | gcloud secrets create "$id" --data-file=- --replication-policy=automatic
    unset value
  fi
  gcloud secrets add-iam-policy-binding "$id" --member="serviceAccount:$sa" --role=roles/secretmanager.secretAccessor >/dev/null
done
python3 subscribe.py --verify-only
if ! gcloud storage buckets describe "gs://$bucket" >/dev/null 2>&1; then
  gcloud storage buckets create "gs://$bucket" --location="$region" --uniform-bucket-level-access --public-access-prevention --soft-delete-duration=0s
  gcloud storage buckets update "gs://$bucket" --lifecycle-file=lifecycle.json --public-access-prevention --update-labels=application=sheelgrab-instabot
elif [[ $(gcloud storage buckets describe "gs://$bucket" --format="value(labels.application)") != sheelgrab-instabot ]]; then
  echo "Refusing to reuse a bucket without the sheelgrab-instabot label." >&2
  exit 1
fi
gcloud storage buckets add-iam-policy-binding "gs://$bucket" --member="serviceAccount:$sa" --role=roles/storage.objectUser >/dev/null
gcloud iam service-accounts add-iam-policy-binding "$sa" --member="serviceAccount:$sa" --role=roles/iam.serviceAccountTokenCreator >/dev/null
gcloud tasks queues describe sheelgrab --location="$region" >/dev/null 2>&1 || gcloud tasks queues create sheelgrab --location="$region" --max-concurrent-dispatches=2 --max-dispatches-per-second=2 --max-attempts=4 --min-backoff=15s
gcloud tasks queues add-iam-policy-binding sheelgrab --location="$region" --member="serviceAccount:$sa" --role=roles/cloudtasks.enqueuer >/dev/null
gcloud run deploy "$name" --source=. --region="$region" --service-account="$sa" --allow-unauthenticated --cpu=2 --memory=4Gi --concurrency=3 --max-instances=3 --min-instances=0 --timeout=900s \
  --update-env-vars="IG_LOGIN=$IG_LOGIN,DAILY_LIMIT=30,BOT_BUCKET=$bucket,BOT_REGION=$region,IG_ACCOUNT_ID=$IG_ACCOUNT_ID,GRAPH_VERSION=$GRAPH_VERSION,BOT_SERVICE_ACCOUNT=$sa,GOOGLE_CLOUD_PROJECT=$PROJECT_ID" \
  --set-secrets="META_APP_SECRET=sheelgrab-META-APP-SECRET:latest,VERIFY_TOKEN=sheelgrab-VERIFY-TOKEN:latest,IG_TOKEN=sheelgrab-IG-TOKEN-${IG_ACCOUNT_ID}:latest,TASK_SECRET=sheelgrab-TASK-SECRET:latest"
url=$(gcloud run services describe "$name" --region="$region" --format='value(status.url)')
[[ "$url" == https://* ]]
gcloud run services update "$name" --region="$region" --update-env-vars="BOT_URL=$url"
curl -fsS "$url/health"
printf '\nMeta callback URL: %s/webhook\n' "$url"
