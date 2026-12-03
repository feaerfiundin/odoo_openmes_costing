#!/usr/bin/env bash
# Runs the module's tests on a throwaway database of the Odoo test stack.
#   ./run-tests.sh [odoo test tag filter]      default: /openmes_costing
set -euo pipefail
repo="$(cd "$(dirname "$0")" && pwd)"
tags="${1:-/openmes_costing}"
db="openmes_costing_test"
dc="docker compose -f /opt/stack/odoo/docker-compose.yml"
docker exec stack-postgres psql -U postgres -c "drop database if exists $db" >/dev/null
trap 'docker exec stack-postgres psql -U postgres -c "drop database if exists '$db'" >/dev/null' EXIT
$dc run --rm --no-deps \
    -v "$repo":/mnt/costing:ro \
    odoo-openmes odoo -d "$db" --db-filter="^$db\$" --addons-path=/usr/lib/python3/dist-packages/odoo/addons,/mnt/extra-addons,/mnt/costing \
    -i openmes_costing --without-demo=all --test-enable --test-tags "$tags" --stop-after-init --log-level=test 2>&1 \
    | grep -E "FAIL|ERROR|Traceback|AssertionError|Error:|tests when loading|WARNING.*openmes_costing" | tail -40
