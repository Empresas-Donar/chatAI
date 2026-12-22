#!/usr/bin/env bash
# Fill the localhost database with fictitious demo data.
#
#   scripts/seed_local.sh
#
# Run scripts/setup_local.sh first. Safe to repeat: it replaces its own rows and
# moves the dates to today. Only talks to the donar-local-db container, and
# stops if that database holds tarjas that this script did not create.
set -euo pipefail

cd "$(dirname "$0")/.."

CONTAINER=donar-local-db
DB=donar_local

fail() { echo "ERROR: $*" >&2; exit 1; }

docker info >/dev/null 2>&1 || fail "Docker is not running"
docker container inspect "$CONTAINER" >/dev/null 2>&1 ||
  fail "the local database does not exist. Run scripts/setup_local.sh first"
docker start "$CONTAINER" >/dev/null

run_psql() {
  docker exec -i -e PGOPTIONS="-c client_min_messages=warning" "$CONTAINER" \
    psql -q -v ON_ERROR_STOP=1 -U donar_local -d "$DB" "$@"
}

for _ in $(seq 60); do
  docker exec "$CONTAINER" pg_isready -q -h 127.0.0.1 && break
  sleep 1
done

exists() { [ "$(run_psql -Atc "SELECT to_regclass('$1') IS NOT NULL")" = t ]; }

# A restored dump has real tarjas. Bonus rows get a random id from a trigger, so
# they count as ours when the bonus that created them is.
if exists appsheet.tarjas_pagos; then
  foreign_rows="SELECT count(*) FROM appsheet.tarjas_pagos p WHERE p.\"id_Resumen\" NOT LIKE 'seed-%'"
  if exists appsheet.tarjas_bono_mensual; then
    foreign_rows+=" AND NOT EXISTS (SELECT 1 FROM appsheet.tarjas_bono_mensual b
      WHERE b.id_resumen_pagos = p.\"id_Resumen\" AND b.id_bono LIKE 'seed-%')"
  fi
  [ "$(run_psql -Atc "$foreign_rows")" = 0 ] ||
    fail "this database has tarjas that are not demo data. Nothing was changed"
fi

# This view is created last, so it marks a finished schema.
if ! exists appsheet.tarjas_reporte_odoo_tractorista; then
  echo "==> Creating the missing tables"
  run_psql <sql/seed/01_base_tables.sql
  for f in sql/intranet/*.sql \
    sql/tarjas/{05,06,19,26,23,35,37,27,28,29,34,44,45,49,51,39,01,02}_*.sql; do
    run_psql <"$f" >/dev/null || fail "could not load $f"
  done
  # Script 26 also inserts the drivers of production.
  run_psql -c "DELETE FROM appsheet.tarjas_esquema_tractorista WHERE id NOT LIKE 'seed-%'"
  run_psql -c '\copy appsheet.tarjas_cc_nombres (id_cc, nombre, tipo, campo, fuente) FROM pstdin CSV HEADER' \
    <sql/tarjas/cc_nombres.csv
  run_psql <sql/tarjas/08_views_odoo_tractorista.sql
fi

echo "==> Loading demo data"
run_psql <sql/seed/02_demo_data.sql

run_psql -c "SELECT
  (SELECT count(*) FROM appsheet.tarjas_pagos) AS tarjas,
  (SELECT count(*) FROM appsheet.cosecha_zuniga_escaneo)
    + (SELECT count(*) FROM appsheet.cosecha_app_escaneo) AS capachos,
  (SELECT count(*) FROM appsheet.despacho_ingreso) AS despachos"

echo "Ready. Restart the intranet (Ctrl+C and start it again) and reload the page."
