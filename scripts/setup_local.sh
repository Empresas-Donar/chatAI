#!/usr/bin/env bash
# Set up the intranet on localhost with its own PostgreSQL in Docker.
#
#   scripts/setup_local.sh                 empty database (only Cosecha has tables)
#   scripts/setup_local.sh donar.dump      restore a pg_dump custom-format file
#
# Never connects to production. Keeps an existing chatai/.env and database.
set -euo pipefail

cd "$(dirname "$0")/.."

CONTAINER=donar-local-db
DB=donar_local
DB_PORT=5433 # 5432 is often taken by a PostgreSQL installed on the machine
ENV_FILE=chatai/.env
VENV=chatai/.venv
DUMP=${1:-}
PYTHON=${PYTHON:-python3}

fail() { echo "ERROR: $*" >&2; exit 1; }

[ -z "$DUMP" ] || [ -f "$DUMP" ] || fail "dump file not found: $DUMP"
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
  fail "Python 3.11 or newer is required (set PYTHON=/path/to/python3.12)"
docker info >/dev/null 2>&1 || fail "Docker is not running"

echo "==> Python dependencies"
[ -d "$VENV" ] || "$PYTHON" -m venv "$VENV"
"$VENV/bin/pip" install -q -r chatai/requirements.txt

if [ ! -f "$ENV_FILE" ]; then
  echo "==> Writing $ENV_FILE"
  # The chat module loads a Google key at startup, so the app needs a
  # well-formed one to boot. This throwaway key grants access to nothing.
  (umask 077; "$VENV/bin/python" - "$DB" "$DB_PORT" >"$ENV_FILE" <<'PY'
import base64
import json
import secrets
import sys

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

db, port = sys.argv[1:]
private_key = (
    rsa.generate_private_key(public_exponent=65537, key_size=2048)
    .private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    .decode()
)
key = {
    "type": "service_account",
    "project_id": "local",
    "private_key_id": "local",
    "private_key": private_key,
    "client_email": "local@local.iam.gserviceaccount.com",
    "client_id": "0",
    "token_uri": "https://oauth2.googleapis.com/token",
}
print(f"""DB_HOST=127.0.0.1
DB_PORT={port}
DB_NAME={db}
DB_USER=donar_local
DB_PASSWORD={secrets.token_hex(12)}
SECRET_KEY={secrets.token_hex(32)}
AUTH_USER=local
AUTH_PASSWORD={secrets.token_hex(8)}
HTTPS_ONLY=false
ALLOWED_ORIGINS=http://localhost:8000
# Throwaway key. Replace with the real one to use Chat IA and BigQuery reports.
BIGQUERY_KEY_B64={base64.b64encode(json.dumps(key).encode()).decode()}""")
PY
  )
fi

env_value() { sed -n "s/^$1=//p" "$ENV_FILE"; }

[ "$(env_value DB_HOST):$(env_value DB_PORT)/$(env_value DB_NAME)" = "127.0.0.1:$DB_PORT/$DB" ] ||
  fail "$ENV_FILE points to another database. Move it away and run this again."

echo "==> PostgreSQL"
FRESH=no
if ! docker container inspect "$CONTAINER" >/dev/null 2>&1; then
  FRESH=yes
  docker run -d --name "$CONTAINER" \
    -p "127.0.0.1:$DB_PORT:5432" \
    -e POSTGRES_USER="$(env_value DB_USER)" \
    -e POSTGRES_PASSWORD="$(env_value DB_PASSWORD)" \
    -e POSTGRES_DB="$DB" \
    pgvector/pgvector:pg16 >/dev/null
else
  docker start "$CONTAINER" >/dev/null
fi

# -h 127.0.0.1: the image's first-boot server listens on the socket only.
for _ in $(seq 60); do
  docker exec "$CONTAINER" pg_isready -q -h 127.0.0.1 && break
  sleep 1
done
docker exec "$CONTAINER" pg_isready -q -h 127.0.0.1 || fail "PostgreSQL did not start"

run_psql() {
  docker exec -i "$CONTAINER" psql -q -v ON_ERROR_STOP=1 -U "$(env_value DB_USER)" -d "$DB" "$@"
}

if [ -n "$DUMP" ]; then
  [ "$FRESH" = yes ] ||
    fail "the local database already exists. To replace it: docker rm -fv $CONTAINER"
  echo "==> Restoring $DUMP"
  # Cloud SQL dumps carry objects a local server rejects; report, don't abort.
  docker exec -i "$CONTAINER" pg_restore --no-owner --no-acl \
    -U "$(env_value DB_USER)" -d "$DB" <"$DUMP" ||
    echo "WARNING: pg_restore reported errors, see above"
  # A restored user_roles table would leave the local user without admin.
  if [ "$(run_psql -Atc "SELECT to_regclass('public.user_roles') IS NOT NULL")" = t ]; then
    run_psql -c "INSERT INTO public.user_roles (email, role) VALUES ('local', 'admin')
                 ON CONFLICT (email) DO UPDATE SET role = 'admin'"
  fi
elif [ "$FRESH" = yes ]; then
  echo "==> Creating the tables the repository defines"
  run_psql -c 'CREATE SCHEMA IF NOT EXISTS appsheet'
  for f in sql/cosecha/backup/cosecha_zuniga_esqueleto.sql \
    sql/cosecha/36_*.sql sql/cosecha/37_*.sql sql/cosecha/38_*.sql \
    sql/cosecha/41_*.sql sql/cosecha/42_*.sql; do
    run_psql <"$f" >/dev/null
  done
fi

cat <<MSG

Ready. To fill the empty screens with demo data: scripts/seed_local.sh

Start the intranet with:

  $VENV/bin/uvicorn chatai.backend.main:app --reload --port 8000

The login page only offers Google. To enter as the local admin, open
http://localhost:8000/login, paste this in the browser console and press Enter:

  fetch('/login',{method:'POST',body:new URLSearchParams({username:'$(env_value AUTH_USER)',password:'$(env_value AUTH_PASSWORD)'})}).then(()=>location='/')
MSG
