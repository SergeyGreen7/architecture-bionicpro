# 4. Изменения CRM через Debezium и Kafka

[Docker Compose](dag/compose.yaml) запускает Kafka и Kafka Connect. Сервис `cdc-init` [автоматически регистрирует](dag/cdc/bootstrap.py) [коннектор Debezium](debezium/connector.json) через REST API Kafka Connect. При первом запуске `snapshot.mode=initial` загружает снимок [таблицы CRM](dag/cdc/crm.sql) `public.ownership`. Затем Debezium передаёт вставки, изменения и удаления из WAL PostgreSQL. Airflow загружает только телеметрию.

1. Debezium отправляет события в топик Kafka `crm.public.ownership`. [ClickHouse](dag/cdc/schema.sql) принимает их через таблицу `cdc.crm_kafka` с движком `Kafka`. Материализованное представление `cdc.capture_ownership` записывает изменения в `cdc.ownership_changes`.
2. Представление `cdc.ownership` восстанавливает актуальные интервалы владения. При загрузке телеметрии из [Airflow](README_2.2.md) материализованное представление `cdc.aggregate_daily` определяет владельца на момент события и считает движения и ошибки.
3. [Обработчик CDC](dag/cdc/worker.py) каждые пять секунд проверяет новые изменения CRM. Он запускает пересчёт затронутых дней из архива телеметрии в ClickHouse и [обновляет версии отчётов](README_3.md). До завершения обработки данные могут отставать от CRM.
4. [API](backend/reports.py) читает готовые показатели из `mart.prosthesis_daily_cdc`.

## Проверка начальной загрузки

После [запуска стенда](README.md) проверьте состояние коннектора и снимок в ClickHouse.

```sh
docker compose -f dag/compose.yaml exec -T connect curl -fsS \
  http://localhost:8083/connectors/crm-ownership/status

docker compose -f dag/compose.yaml exec -T clickhouse sh -c 'clickhouse-client --password "$CLICKHOUSE_PASSWORD"' <<'SQL'
SELECT id, client_id, prosthesis_id, op, snapshot
FROM cdc.ownership_changes FINAL WHERE op = 'r' ORDER BY id;
SQL
```

У коннектора и его задачи ожидается статус `RUNNING`. На новом стенде снимок содержит три записи для клиентов `101` и `102`. Последняя запись имеет признак `snapshot = 'last'`.

## Добавление клиента после запуска

В демонстрационной CRM клиент представлен полем `client_id` в истории владения. Добавьте клиента `103` с протезом `P-03`.

```sh
docker compose -f dag/compose.yaml exec -T crm psql -U crm_admin -d crm <<'SQL'
INSERT INTO public.ownership (client_id, owner_id, prosthesis_id, valid_from)
VALUES (103, 'pilot-c', 'P-03', '2025-01-01 00:00+00')
ON CONFLICT DO NOTHING;
SQL
```

Через несколько секунд проверьте результат без запуска DAG.

```sh
docker compose -f dag/compose.yaml exec -T clickhouse sh -c 'clickhouse-client --password "$CLICKHOUSE_PASSWORD" --multiquery' <<'SQL'
SELECT client_id, op, snapshot FROM cdc.ownership_changes FINAL WHERE client_id = 103;
SELECT client_id, owner_id, prosthesis_id FROM cdc.ownership WHERE client_id = 103;
SQL
```

Для новой записи ожидаются `op = 'c'` и `snapshot = 'false'`. В `cdc.ownership` появится строка `103, pilot-c, P-03`. Если за опубликованный день есть телеметрия `P-03` в интервале владения, обработчик CDC пересчитает отчёт и обновит версию кеша.

Команда `sh dag/tests/run.sh` проверяет смену владельца, удаление и восстановление связи с протезом, обновление витрины и версий кеша на отдельном стенде.
