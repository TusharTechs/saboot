#!/usr/bin/env bash
# Deploy Saboot to Cloud Run: the voice agent (public, behind the demo code) and the back-office ADK agents
# (private, A2A, called by the voice agent with a Google ID token). Scales to zero when idle.
#
#   scripts/deploy.sh            # both services
#   scripts/deploy.sh voice      # just the voice service
#
# Reads DEMO_CODE, MEMORY_ENGINE and SEARCH_DATASTORE from .env (never printed).
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

PROJECT=${GOOGLE_CLOUD_PROJECT:-saboot-gemini-2611}
# us-east4: next to the Live model (us-central1), Memory Bank and the Firestore database. (This project's asia-south1
# control plane still rejects writes after the project was restored; caller round-trip time is about the same.)
REGION=${REGION:-us-east4}
OPS_REGION=${OPS_REGION:-$REGION}
NUM=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
VOICE_SA=saboot-run@$PROJECT.iam.gserviceaccount.com
OPS_SA=saboot-ops@$PROJECT.iam.gserviceaccount.com
VOICE_URL=https://saboot-$NUM.$REGION.run.app
OPS_URL=https://saboot-ops-$NUM.$OPS_REGION.run.app
what=${1:-all}

retry() {  # IAM policy edits are rate-limited (429): try a few times
  for i in 1 2 3 4; do "$@" && return 0; sleep $((i * 15)); done
  return 1
}

setup_iam() {
  gcloud iam service-accounts describe "$OPS_SA" --project "$PROJECT" >/dev/null 2>&1 ||
    gcloud iam service-accounts create saboot-ops --project "$PROJECT" --display-name "Saboot back-office agents"
  for role in roles/aiplatform.user roles/datastore.user roles/discoveryengine.viewer; do   # Live, Memory Bank, Firestore, Agent Search
    retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$VOICE_SA" --role "$role" --condition None >/dev/null
  done
  retry gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:$OPS_SA" --role roles/aiplatform.user --condition None >/dev/null
}

deploy_ops() {
  gcloud run deploy saboot-ops --project "$PROJECT" --region "$OPS_REGION" --source ops \
    --service-account "$OPS_SA" --no-allow-unauthenticated \
    --min-instances 0 --max-instances 3 --timeout 300 --cpu 1 --memory 1Gi \
    --labels app=saboot,component=ops-agents \
    --set-env-vars "GOOGLE_CLOUD_PROJECT=$PROJECT,GOOGLE_CLOUD_LOCATION=global,OPS_MODEL=${OPS_MODEL:-gemini-4-hydrogen},SABOOT_API=$VOICE_URL,OPS_PUBLIC_URL=$OPS_URL,SABOOT_API_TOKEN=$DEMO_CODE"
  # only the voice service may call the agents
  retry gcloud run services add-iam-policy-binding saboot-ops --project "$PROJECT" --region "$OPS_REGION" \
    --member "serviceAccount:$VOICE_SA" --role roles/run.invoker >/dev/null
}

deploy_voice() {
  local phone_env=""  # the phone line (docs/PHONE.md) turns on when .env has TWILIO_AUTH_TOKEN
  [ -n "${TWILIO_AUTH_TOKEN:-}" ] && phone_env=",TWILIO_AUTH_TOKEN=$TWILIO_AUTH_TOKEN,SABOOT_PUBLIC_URL=$VOICE_URL"
  gcloud run deploy saboot --project "$PROJECT" --region "$REGION" --source . \
    --service-account "$VOICE_SA" --allow-unauthenticated \
    --min-instances 0 --max-instances 5 --timeout 3600 --session-affinity --concurrency 20 --cpu 1 --memory 1Gi \
    --labels app=saboot,component=voice-agent \
    --set-env-vars "GOOGLE_CLOUD_PROJECT=$PROJECT,LIVE_MODEL=${LIVE_MODEL:-gemini-3.8-live},LIVE_LOCATION=us-central1,DEMO_CODE=$DEMO_CODE,MEMORY_ENGINE=$MEMORY_ENGINE,SEARCH_DATASTORE=$SEARCH_DATASTORE,KNOWLEDGE_BACKEND=agent_search,FIRESTORE_DATABASE=${FIRESTORE_DATABASE:-saboot},OPS_NETWORK_A2A_URL=$OPS_URL/network-ops,OPS_DISPATCH_A2A_URL=$OPS_URL/dispatch$phone_env"
}

case "$what" in
  iam) setup_iam ;;
  ops) deploy_ops ;;
  voice) deploy_voice ;;
  all) setup_iam; deploy_ops; deploy_voice ;;
esac
echo "voice: $VOICE_URL   dispatcher: $VOICE_URL/dispatcher   insights: $VOICE_URL/insights   ops (private): $OPS_URL"
