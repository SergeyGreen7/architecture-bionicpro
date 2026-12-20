# 4. Изменения CRM через Debezium и Kafka

[Debezium](dag/cdc/connector.json) один раз считывает начальный снимок [таблицы CRM](dag/cdc/crm.sql) `public.ownership`. Затем он читает вставки, изменения и удаления из журнала WAL PostgreSQL. Плановые выгрузки всей CRM больше не нужны.

1. Debezium отправляет события в топик Kafka `crm.public.ownership`. [ClickHouse](dag/cdc/schema.sql) принимает их через таблицу `cdc.crm_kafka` с движком `Kafka`. Материализованное представление `cdc.capture_ownership` записывает изменения в `cdc.ownership_changes`.
2. Представление `cdc.ownership` восстанавливает актуальные интервалы владения. При загрузке телеметрии из [Airflow](README_2.2.md) материализованное представление `cdc.aggregate_daily` определяет владельца на момент события и считает движения и ошибки.
3. [Обработчик CDC](dag/cdc/worker.py) каждые пять секунд проверяет новые изменения CRM. Он запускает пересчёт затронутых дней из архива телеметрии в ClickHouse и [обновляет версии отчётов](README_3.md). До завершения обработки данные могут отставать от CRM.
4. [API](backend/reports.py) читает готовые показатели из `mart.prosthesis_daily_cdc`.

## Проверка

После [запуска стенда](README.md) проверьте состояние коннектора и отставание потребителя.

```sh
docker compose -f dag/compose.yaml exec -T connect curl -fsS \
  http://localhost:8083/connectors/crm-ownership/status

docker compose -f dag/compose.yaml exec -T kafka \
  /opt/kafka/bin/kafka-consumer-groups.sh --bootstrap-server kafka:9092 \
  --describe --group bionicpro-ownership-v1
```

У коннектора и его задачи ожидается статус `RUNNING`. После обработки всех событий значение `LAG` равно `0`.

Команда `sh dag/tests/run.sh` проверяет смену владельца, удаление и восстановление связи с протезом, обновление витрины и версий кеша на отдельном стенде.
