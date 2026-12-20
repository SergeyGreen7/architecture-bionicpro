#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

# Тесты работают только со своими томами и демонстрационными источниками.
unset TELEMETRY_DSN DEMO_PILOT_A_SUB DEMO_PILOT_B_SUB \
  CRM_DB_PASSWORD CRM_REPLICATION_PASSWORD \
  CLICKHOUSE_URL CLICKHOUSE_USER CLICKHOUSE_PASSWORD \
  MINIO_ROOT_PASSWORD AIRFLOW_S3_SECRET REPORTS_S3_SECRET

test_compose() {
  docker compose -f compose.yaml --env-file /dev/null -p "bionicpro-dag-test-$$" "$@"
}
trap 'test_compose down --volumes' EXIT
test_compose up -d --wait --wait-timeout 240 cdc-publisher
test_compose run --no-deps --rm --entrypoint python -e DAG_TEST_STACK=1 airflow \
  -m unittest discover -s tests -v
