#!/usr/bin/env bash
# Deploy the alerta-tarjas Cloud Run Job.
# Does not touch the chatai service and does not create Cloud Scheduler.
# The daily run is 0 8 * * * America/Santiago, calling this job. Create that
# schedule with the Donar gcloud configuration (gestion@empresasdonar.cl),
# the same way harvest-quality-hourly is managed. This account cannot create
# Scheduler jobs. A missing scheduler does not fail this deploy.
set -euo pipefail

PROJECT=integraciones-484915
REGION=southamerica-west1
JOB=alerta-tarjas-registro
IMAGE=southamerica-west1-docker.pkg.dev/integraciones-484915/integraciones/alerta-tarjas-registro:${IMAGE_TAG:?IMAGE_TAG is required}
RUNTIME_SA=github-actions-deploy@integraciones-484915.iam.gserviceaccount.com
ENV_FILE=/tmp/alerta-tarjas-env.yaml

cleanup() { rm -f "${ENV_FILE}"; }
trap cleanup EXIT

if [ -z "${WHAPI_TOKEN:-}" ] || [ -z "${WHAPI_URL:-}" ] || [ -z "${DATABASE_URL:-}" ]; then
  echo "WHAPI_TOKEN, WHAPI_URL or DATABASE_URL is empty" >&2
  exit 1
fi

python3 - << 'PY'
import json
import os
from pathlib import Path

path = Path("/tmp/alerta-tarjas-env.yaml")
values = {
    "DATABASE_URL": os.environ["DATABASE_URL"],
    "WHAPI_URL": os.environ["WHAPI_URL"],
    "WHAPI_TOKEN": os.environ["WHAPI_TOKEN"],
    "TZ": "America/Santiago",
}
for key in ("WHAPI_CHANNEL_ID", "WHAPI_PHONE"):
    if os.environ.get(key):
        values[key] = os.environ[key]
path.write_text("".join(f"{key}: {json.dumps(value)}\n" for key, value in values.items()))
PY

gcloud run jobs deploy "${JOB}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --image="${IMAGE}" \
  --command=python \
  --args=-m,alerta_tarjas,run \
  --service-account="${RUNTIME_SA}" \
  --env-vars-file="${ENV_FILE}" \
  --memory=512Mi \
  --cpu=1 \
  --task-timeout=300 \
  --max-retries=0 \
  --quiet

gcloud run jobs add-iam-policy-binding "${JOB}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --member="serviceAccount:${RUNTIME_SA}" \
  --role=roles/run.invoker \
  --quiet >/dev/null
