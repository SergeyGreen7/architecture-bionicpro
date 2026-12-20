#!/bin/sh
set -eu
cd "$(dirname "$0")/.."

# Тесты работают только со своими томами и демонстрационными источниками.
unset TELEMETRY_DSN DEMO_PILOT_A_SUB DEMO_PILOT_B_SUB \
  BITRIX_URL BITRIX_ENTITY_TYPE_ID BITRIX_DEVICE_FIELD \
  BITRIX_OWNER_FIELD BITRIX_FROM_FIELD BITRIX_TO_FIELD \
  CLICKHOUSE_URL CLICKHOUSE_USER CLICKHOUSE_PASSWORD \
  MINIO_ROOT_PASSWORD AIRFLOW_S3_SECRET REPORTS_S3_SECRET

test_compose() {
  docker compose -f compose.yaml --env-file /dev/null -p "bionicpro-dag-test-$$" "$@"
}
trap 'test_compose down --volumes' EXIT
test_compose run --rm --entrypoint python -e DAG_TEST_STACK=1 airflow \
  -m unittest discover -s tests -v
