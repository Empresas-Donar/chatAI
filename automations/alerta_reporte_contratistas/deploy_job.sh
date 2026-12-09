#!/usr/bin/env bash
# Deploy the alerta-reporte-contratistas Cloud Run Job.
# Does not touch the chatai service and does not create Cloud Scheduler.
# Does not execute the job.
#
# Scheduler, created by hand with the Donar gcloud configuration
# (gestion@empresasdonar.cl), same account that owns harvest-quality-hourly:
#   project integraciones-484915
#   location southamerica-east1
#   schedule: 30 11 * * 3
#   time zone: America/Santiago
# It calls the Cloud Run Job alerta-reporte-contratistas in
# southamerica-west1 the same way alerta-tarjas-registro is called
# (POST the job :run URI with the runtime service account).
# This script cannot create that schedule. A missing scheduler does not
# fail the deploy. The stored send time defaults to 11:30; if an admin
# changes it, the schedule above has to be updated by hand to match.
set -euo pipefail

PROJECT=integraciones-484915
REGION=southamerica-west1
JOB=alerta-reporte-contratistas
IMAGE=southamerica-west1-docker.pkg.dev/integraciones-484915/integraciones/alerta-reporte-contratistas:${IMAGE_TAG:?IMAGE_TAG is required}
RUNTIME_SA=github-actions-deploy@integraciones-484915.iam.gserviceaccount.com
ENV_FILE=/tmp/alerta-reporte-contratistas-env.yaml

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

path = Path("/tmp/alerta-reporte-contratistas-env.yaml")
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
  --args=-m,alerta_reporte_contratistas,run \
  --service-account="${RUNTIME_SA}" \
  --env-vars-file="${ENV_FILE}" \
  --memory=2Gi \
  --cpu=2 \
  --task-timeout=900 \
  --max-retries=0 \
  --quiet

gcloud run jobs add-iam-policy-binding "${JOB}" \
  --project="${PROJECT}" \
  --region="${REGION}" \
  --member="serviceAccount:${RUNTIME_SA}" \
  --role=roles/run.invoker \
  --quiet >/dev/null
