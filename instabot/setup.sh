#!/usr/bin/env bash
# Interactive Cloud Shell setup. Keep credentials out of history and argv.
set -euo pipefail
set +x
cd "$(dirname "$0")"
export PROJECT_ID=${1:?Provide project ID}
export IG_HANDLE=${2:?Provide Instagram handle without @}
export REGION=${3:-us-central1}
[[ $PROJECT_ID =~ ^[a-z][a-z0-9-]+$ && $IG_HANDLE =~ ^[A-Za-z0-9._]+$ && $REGION =~ ^[a-z0-9-]+$ ]] || exit 2
gcloud projects describe "$PROJECT_ID" --format='value(projectId)'
billing=$(gcloud billing projects describe "$PROJECT_ID" --format='value(billingEnabled)')
[[ "${billing,,}" == true ]] || { echo "This project needs active billing."; exit 1; }
read -rp 'Graph API version shown in Meta (including v): ' GRAPH_VERSION
export GRAPH_VERSION
[[ $GRAPH_VERSION =~ ^v[0-9]+\.[0-9]+$ ]] || exit 2
export IG_LOGIN=instagram
if [[ -n ${4:-} ]]; then
  [[ $4 =~ ^[0-9]+$ ]] || exit 2
  export IG_LOGIN=unified IG_ACCOUNT_ID="$4"
fi
read -rsp "$IG_LOGIN messaging token for @$IG_HANDLE (hidden): " ig_input
echo
IG_ACCOUNT_ID=$(printf %s "$ig_input" | python3 subscribe.py --identify)
export IG_ACCOUNT_ID
echo "Verified @$IG_HANDLE ($IG_ACCOUNT_ID). Deploy to $PROJECT_ID in $REGION."
echo "Creates a public Cloud Run endpoint with signed webhooks, private storage, queue and secrets. Google Cloud charges may apply."
read -rp 'Type deploy to proceed: ' answer
[[ $answer == deploy ]] || exit 1
source ./deploy.sh
unset ig_input
echo "Configure the printed URL in Meta with the same VERIFY_TOKEN and select messages."
read -rp 'After saving the callback, type subscribe to enable messages, or press Enter to stop: ' answer
if [[ $answer == subscribe ]]; then
  python3 subscribe.py --subscribe
fi
