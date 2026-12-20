"""Загрузка и проверка одного отчётного дня. Все границы интервалов в UTC."""

import json
import os
from contextlib import closing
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


def load_staging(table, rows):
    # Одновременные запуски ограничены в DAG. Повтор задачи удаляет неполную загрузку.
    clickhouse(f"TRUNCATE TABLE staging.{table}")
    count = 0
    for batch in batched(rows, 5000):
        payload = "\n".join(json.dumps(row) for row in batch).encode()
        clickhouse(f"INSERT INTO staging.{table} FORMAT JSONEachRow", payload)
        count += len(batch)
    if int(clickhouse(f"SELECT count() FROM staging.{table}")) != count:
        raise ValueError(f"Неполная загрузка staging.{table}")
    return count


def utc_timestamp(value):
    if value.tzinfo is None:
        raise ValueError("Источник должен указывать часовой пояс")
    return value.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S.%f")


def crm_rows(start, end):
    device = os.environ["BITRIX_DEVICE_FIELD"]
    owner = os.environ["BITRIX_OWNER_FIELD"]
    since = os.environ["BITRIX_FROM_FIELD"]
    until = os.environ["BITRIX_TO_FIELD"]
    offset = 0
    while True:
        params = {
            "entityTypeId": int(os.environ["BITRIX_ENTITY_TYPE_ID"]),
            "select": ["contactId", device, owner, since, until],
            "filter": {"<" + since: end.isoformat()},
            "order": {"id": "ASC"},
            "start": offset,
        }
        try:
            response = requests.post(os.environ["BITRIX_URL"], json=params, timeout=(10, 60))
            response.raise_for_status()
            page = response.json()
        except requests.RequestException:
            # URL входящего вебхука содержит секрет.
            raise RuntimeError("Не удалось получить страницу crm.item.list") from None
        if "error" in page:
            raise RuntimeError("Битрикс24 вернул ошибку crm.item.list")

        for item in page["result"]["items"]:
            valid_from = datetime.fromisoformat(item[since])
            valid_to = datetime.fromisoformat(item[until]) if item[until] else None
            if valid_to and valid_to <= valid_from:
                raise ValueError("Некорректный период владения в CRM")
            if valid_from >= end or (valid_to and valid_to <= start):
                continue
            client_id = int(item["contactId"])
            owner_id = str(item[owner] or "").strip()
            device_id = str(item[device] or "").strip()
            if client_id <= 0 or not owner_id or not device_id:
                raise ValueError("В CRM нет идентификатора клиента, владельца или протеза")
            yield {
                "prosthesis_id": device_id,
                "client_id": client_id,
                "owner_id": owner_id,
                "valid_from": utc_timestamp(valid_from),
                "valid_to": utc_timestamp(valid_to) if valid_to else None,
            }
        if "next" not in page:
            return
        if page["next"] <= offset:
            raise ValueError("Битрикс24 вернул повторную страницу")
        offset = page["next"]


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


def load_day(day, table, source):
    start = datetime.combine(date.fromisoformat(day), time.min, tzinfo=UTC)
    return load_staging(table, source(start, start + timedelta(days=1)))


def build_mart(crm_count, telemetry_count):
    # При повторе только последних задач staging уже может содержать данные
    # другого запуска. В частности, пустой день не должен стереть старый отчёт.
    loaded = clickhouse("""
        SELECT (SELECT count() FROM staging.crm_ownership),
               (SELECT count() FROM staging.telemetry)
    """)
    if tuple(map(int, loaded.split())) != (crm_count, telemetry_count):
        raise ValueError("Рабочие данные изменились. Повторите обе выгрузки за отчётный день")

    # После удаления точных дублей каждому ID должна соответствовать одна
    # строка исходных данных и ровно одна запись из истории владения.
    counts = clickhouse("""
        SELECT (SELECT count() FROM staging.events), count(), uniqExact(event_id)
        FROM staging.owned_events
    """)
    events, matches, identifiers = map(int, counts.split())
    if not events == matches == identifiers:
        raise ValueError(f"Проверьте ID событий и периоды владения: "
                         f"событий {events}, совпадений {matches}, уникальных ID {identifiers}")

    clickhouse("TRUNCATE TABLE staging.prosthesis_daily")
    clickhouse("""
        INSERT INTO staging.prosthesis_daily
        SELECT owner_id, client_id, toDate(event_time) AS report_date, prosthesis_id,
               countIf(event_type = 'movement'), countIf(event_type = 'error')
        FROM staging.owned_events
        GROUP BY owner_id, client_id, report_date, prosthesis_id
    """)
    return events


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


def publish_mart(day, expected_events):
    partition = date.fromisoformat(day).strftime("%Y%m%d")
    checks = clickhouse(f"""
        SELECT count(), uniqExact(owner_id, report_date, prosthesis_id),
               sum(movement_count + error_count), countIf(toYYYYMMDD(report_date) != {partition})
        FROM staging.prosthesis_daily
    """)
    rows, keys, total, other_days = map(int, checks.split())
    if rows != keys or total != expected_events or other_days:
        raise ValueError("Витрина не прошла проверку ключей, даты и числа событий")

    # Единственный писатель (max_active_runs=1). Во время замены раздела
    # затронутые периоды закрыты для чтения, в том числе из кеша Nginx.
    # При сбое после ALTER повтор задачи завершит публикацию.
    storage = revision_store()
    revisions = read_revisions(storage)
    revisions[day] = None
    storage.put_object(**MANIFEST, Body=json.dumps(revisions).encode())
    if rows:
        clickhouse(f"ALTER TABLE mart.prosthesis_daily REPLACE PARTITION {partition} "
                   "FROM staging.prosthesis_daily")
    else:
        # При пересчёте пустого дня предыдущие итоги должны исчезнуть.
        clickhouse(f"ALTER TABLE mart.prosthesis_daily DROP PARTITION {partition}")
    revisions[day] = uuid4().hex
    storage.put_object(**MANIFEST, Body=json.dumps(revisions).encode())
    return rows
