"""Install the schema on both fresh and existing volumes, then start Debezium."""

import json
import os
import time
from pathlib import Path

import requests

import bionicpro_etl as etl


HERE = Path(__file__).parent
CONNECTOR = "http://connect:8083/connectors/crm-ownership"


def configure():
    # Keep an already running connector (and its offsets) when Compose starts again.
    config = json.loads(Path("/debezium/connector.json").read_text())
    config["database.password"] = os.environ["CRM_REPLICATION_PASSWORD"]
    current = requests.get(CONNECTOR + "/config", timeout=10)
    if current.status_code != 404:
        current.raise_for_status()
        actual = current.json()
        if all(actual.get(k) == v for k, v in config.items()):
            return
    requests.put(CONNECTOR + "/config", json=config, timeout=60).raise_for_status()


def wait_for_snapshot():
    for _ in range(90):
        status = requests.get(CONNECTOR + "/status", timeout=10)
        if status.ok:
            state = status.json()
            tasks = state["tasks"]
            if any(task["state"] == "FAILED" for task in tasks):
                raise RuntimeError("Debezium task failed. Check the connect service logs.")
            if (state["connector"]["state"] == "RUNNING" and tasks
                    and all(task["state"] == "RUNNING" for task in tasks)
                    and etl.clickhouse("SELECT count() FROM cdc.ownership_changes "
                                       "WHERE snapshot = 'last' OR op != 'r' LIMIT 1") != "0"):
                return
        time.sleep(2)
    raise RuntimeError("Timed out waiting for the initial CRM snapshot in ClickHouse")


def bootstrap():
    configure()
    for statement in (HERE / "schema.sql").read_text().split(";"):
        if statement.strip():
            etl.clickhouse(statement)
    wait_for_snapshot()
    # Pre-CDC installations contain daily counts, not event timestamps. Reload
    # only the previously published telemetry dates, never the CRM database.
    if ("_crm_next_offset" not in etl.read_revisions(etl.revision_store())
            and etl.clickhouse("EXISTS TABLE mart.prosthesis_daily") == "1"):
        for day in etl.clickhouse("SELECT DISTINCT report_date FROM mart.prosthesis_daily").splitlines():
            etl.publish_mart(day, etl.load_day(day))
            print("Migrated telemetry for", day)
    etl.reconcile()
    print("CRM replication and report mart ready")


if __name__ == "__main__":
    bootstrap()
