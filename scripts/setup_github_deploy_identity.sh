#!/usr/bin/env bash
# One-time setup: lets GitHub Actions deploy to Cloud Run and Firebase Hosting without a stored key
# (Workload Identity Federation). Safe to re-run: resources that exist are kept, bindings are idempotent.
#
#   bash scripts/setup_github_deploy_identity.sh
#
# Then set the three repository variables it prints (Settings > Secrets and variables > Actions > Variables).
set -euo pipefail

PROJECT_ID="${PROJECT_ID:-gen-lang-client-0384513977}"
REPO_ID="${REPO_ID:-1138449658}"     # purvanshbhatt/AIRS; numeric ids survive a rename or transfer
OWNER_ID="${OWNER_ID:-48984515}"
POOL=github
PROVIDER=github-oidc
SA_NAME=github-deployer

PN="$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')"
SA="$SA_NAME@$PROJECT_ID.iam.gserviceaccount.com"
RUNTIME_SA="$PN-compute@developer.gserviceaccount.com"   # Cloud Run runtime account; Cloud Build also runs as it
g() { gcloud --project "$PROJECT_ID" --quiet "$@"; }

g services enable sts.googleapis.com iamcredentials.googleapis.com

g iam service-accounts describe "$SA" >/dev/null 2>&1 \
  || g iam service-accounts create "$SA_NAME" --display-name="GitHub Actions deployer"

g iam workload-identity-pools describe "$POOL" --location=global >/dev/null 2>&1 \
  || g iam workload-identity-pools create "$POOL" --location=global --display-name="GitHub Actions"

g iam workload-identity-pools providers describe "$PROVIDER" --location=global --workload-identity-pool="$POOL" >/dev/null 2>&1 \
  || g iam workload-identity-pools providers create-oidc "$PROVIDER" --location=global --workload-identity-pool="$POOL" \
       --display-name="GitHub OIDC" --issuer-uri="https://token.actions.githubusercontent.com" \
       --attribute-mapping="google.subject=assertion.sub,attribute.repository_id=assertion.repository_id,attribute.environment=assertion.environment,attribute.ref=assertion.ref" \
       --attribute-condition="assertion.repository_id=='$REPO_ID' && assertion.repository_owner_id=='$OWNER_ID'"

# Only jobs of this repository that run in the GitHub environment "staging" or "production" may act as the deployer.
for ENV in staging production; do
  g iam service-accounts add-iam-policy-binding "$SA" --role=roles/iam.workloadIdentityUser \
    --member="principalSet://iam.googleapis.com/projects/$PN/locations/global/workloadIdentityPools/$POOL/attribute.environment/$ENV" >/dev/null
done

# Deploy from source and move traffic (no IAM changes on services), deploy hosting, run as the runtime account.
for ROLE in roles/run.sourceDeveloper roles/firebasehosting.admin; do
  g projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$SA" --role="$ROLE" --condition=None >/dev/null
done
g iam service-accounts add-iam-policy-binding "$RUNTIME_SA" --member="serviceAccount:$SA" --role=roles/iam.serviceAccountUser >/dev/null

echo "GCP_PROJECT_ID=$PROJECT_ID"
echo "GCP_DEPLOY_SA=$SA"
echo "GCP_WIF_PROVIDER=projects/$PN/locations/global/workloadIdentityPools/$POOL/providers/$PROVIDER"
