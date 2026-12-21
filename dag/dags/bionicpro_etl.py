"""Загрузка и проверка одного отчётного дня. Все границы интервалов в UTC."""

import fcntl
import json
import os
from contextlib import closing, contextmanager
from datetime import UTC, date, datetime, time, timedelta
from itertools import batched
from uuid import uuid4

import boto3
import psycopg2
import requests
from botocore.config import Config


def clickhouse(sql, data=b""):
    response = requests.post(
        os.environ["CLICKHOUSE_URL"],
        auth=(os.environ["CLICKHOUSE_USER"], os.environ["CLICKHOUSE_PASSWORD"]),
        params={"query": sql, "wait_end_of_query": 1},
        data=data,
        timeout=(10, 180),
    )
    if not response.ok:
        # В теле ошибки INSERT могут оказаться исходные строки с данными клиентов.
        raise RuntimeError(f"ClickHouse HTTP {response.status_code}, "
                           f"code {response.headers.get('X-ClickHouse-Exception-Code')}")
    return response.text.strip()


def load_staging(rows):
    # Одновременные запуски ограничены в DAG. Повтор задачи удаляет неполную загрузку.
    clickhouse("TRUNCATE TABLE staging.telemetry")
    count = 0
    for batch in batched(rows, 5000):
        payload = "\n".join(json.dumps(row) for row in batch).encode()
        clickhouse("INSERT INTO staging.telemetry FORMAT JSONEachRow", payload)
        count += len(batch)
    if int(clickhouse("SELECT count() FROM staging.telemetry")) != count:
        raise ValueError("Неполная загрузка staging.telemetry")
    return count


def utc_timestamp(value):
    if value.tzinfo is None:
        raise ValueError("Источник должен указывать часовой пояс")
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def telemetry_rows(start, end):
    with closing(psycopg2.connect(os.environ["TELEMETRY_DSN"], connect_timeout=10)) as conn:
        conn.set_session(readonly=True)
        with conn.cursor(name="daily_events") as cursor:
            cursor.itersize = 5000
            cursor.execute("""
                SELECT event_id, prosthesis_id, event_time, event_type
                FROM telemetry_events
                WHERE event_time >= %s AND event_time < %s
            """, (start, end))
            for event_id, device, timestamp, kind in cursor:
                if event_id is None or not str(event_id).strip() or device is None:
                    raise ValueError("В телеметрии нет идентификатора события или протеза")
                yield {
                    "event_id": str(event_id),
                    "prosthesis_id": str(device),
                    "event_time": utc_timestamp(timestamp),
                    "event_type": kind,
                }


def load_day(day):
    start = datetime.combine(date.fromisoformat(day), time.min, tzinfo=UTC)
    return load_staging(telemetry_rows(start, start + timedelta(days=1)))


def revision_store():
    return boto3.client(
        "s3", endpoint_url="http://minio:9000", region_name="us-east-1",
        aws_access_key_id="mart-publisher", aws_secret_access_key=os.environ["AIRFLOW_S3_SECRET"],
        config=Config(signature_version="s3v4", s3={"addressing_style": "path"},
                      connect_timeout=3, read_timeout=5, retries={"total_max_attempts": 2}),
    )


MANIFEST = {"Bucket": "bionicpro", "Key": "mart/revisions.json"}


def read_revisions(storage):
    try:
        return json.loads(storage.get_object(**MANIFEST)["Body"].read())
    except storage.exceptions.NoSuchKey:
        return {}


@contextmanager
def publication_lock():
    # The scheduler and CDC worker share this Docker volume. The kernel releases
    # flock on process exit, including a failed/retried Airflow task.
    with open("/opt/airflow/logs/.report-publish.lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def replace_day(target, source, partition, rows):
    if rows:
        clickhouse(f"ALTER TABLE {target} REPLACE PARTITION {partition} FROM {source}")
    else:
        clickhouse(f"ALTER TABLE {target} DROP PARTITION {partition}")


def aggregate_day(day):
    partition = date.fromisoformat(day).strftime("%Y%m%d")
    clickhouse("TRUNCATE TABLE staging.daily_blocks")
    # INSERT triggers cdc.aggregate_daily. Unassigned events remain in the
    # archive, but disappear from the report until the CRM mapping is restored.
    clickhouse(f"""
        INSERT INTO staging.report_input
        SELECT * FROM cdc.telemetry WHERE toYYYYMMDD(event_time) = {partition}
    """)
    # One MV result per input block. Fold blocks before replacing the day.
    clickhouse("TRUNCATE TABLE staging.daily_cdc")
    clickhouse("""
        INSERT INTO staging.daily_cdc
        SELECT owner_id, client_id, report_date, prosthesis_id,
               sum(movement_count), sum(error_count)
        FROM staging.daily_blocks
        GROUP BY owner_id, client_id, report_date, prosthesis_id
    """)
    checks = clickhouse(f"""
        SELECT count(), uniqExact(owner_id, report_date, prosthesis_id),
               countIf(toYYYYMMDD(report_date) != {partition})
        FROM staging.daily_cdc
    """)
    rows, unique, other_days = map(int, checks.split())
    if rows != unique or other_days:
        raise ValueError("Витрина не прошла проверку ключей и даты")
    replace_day("mart.prosthesis_daily_cdc", "staging.daily_cdc", partition, rows)
    return rows


def publish_days(days, *, next_offset=None, telemetry_count=None):
    """Caller owns publication_lock. A failed batch stays closed until replay."""
    storage = revision_store()
    revisions = read_revisions(storage)
    if days:
        # Only a successful telemetry load may establish a published day.
        # A null revision reserves an already published day for CDC retries.
        for day in days:
            if telemetry_count is not None:
                revisions.pop(day, None)
            else:
                revisions[day] = None
        storage.put_object(**MANIFEST, Body=json.dumps(revisions).encode())
    rows = 0
    for day in days:
        if telemetry_count is not None:
            partition = date.fromisoformat(day).strftime("%Y%m%d")
            replace_day("cdc.telemetry", "staging.telemetry_day", partition, telemetry_count)
        rows += aggregate_day(day)
        # A successfully processed day with zero rows is also complete.
        revisions[day] = uuid4().hex
    if next_offset is not None:
        revisions["_crm_next_offset"] = next_offset
    storage.put_object(**MANIFEST, Body=json.dumps(revisions).encode())
    return rows


def publish_mart(day, expected_events):
    partition = date.fromisoformat(day).strftime("%Y%m%d")
    with publication_lock():
        checks = clickhouse(f"""
            SELECT (SELECT count() FROM staging.telemetry),
                   count(), uniqExact(event_id), countIf(toYYYYMMDD(event_time) != {partition})
            FROM staging.events
        """)
        loaded, events, unique, other_days = map(int, checks.split())
        if loaded != expected_events or other_days:
            raise ValueError("Рабочие данные изменились. Повторите выгрузку за отчётный день")
        if events != unique:
            raise ValueError("Проверьте ID событий телеметрии")
        clickhouse("TRUNCATE TABLE staging.telemetry_day")
        clickhouse("INSERT INTO staging.telemetry_day SELECT * FROM staging.events")
        if int(clickhouse("SELECT count() FROM staging.telemetry_day")) != events:
            raise ValueError("Неполная загрузка телеметрии")
        return publish_days([day], telemetry_count=events)


def reconcile():
    """Rebuild only dates touched by the old or new CRM interval."""
    with publication_lock():
        revisions = read_revisions(revision_store())
        start = int(revisions.get("_crm_next_offset", 0))
        end = int(clickhouse("SELECT stream_offset + 1 FROM cdc.ownership_changes "
                             "ORDER BY stream_offset DESC LIMIT 1") or 0)
        if end <= start:
            return []
        days = clickhouse(f"""
            SELECT DISTINCT toDate(t.event_time)
            FROM cdc.telemetry AS t
            ALL INNER JOIN (
                SELECT period.1 AS device, period.2 AS since, period.3 AS until
                FROM cdc.ownership_changes
                ARRAY JOIN [(prosthesis_id, toNullable(valid_from), valid_to),
                            (old_device, old_from, old_to)] AS period
                WHERE stream_offset >= {start} AND stream_offset < {end}
            ) AS c ON t.prosthesis_id = c.device
            WHERE t.event_time >= c.since AND (c.until IS NULL OR t.event_time < c.until)
            ORDER BY 1
        """).splitlines()
        # The archive may contain telemetry from an interrupted Airflow run.
        # Its next successful publication will use the latest CRM ownership.
        days = [day for day in days if day in revisions]
        publish_days(days, next_offset=end)
        return days
