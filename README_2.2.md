# 2.2. Ежедневная подготовка витрины

[DAG `prosthesis_daily`](dag/dags/prosthesis_daily.py) запускается ежедневно в **00:00 UTC** за предыдущие сутки. Демонстрационная база содержит [события](dag/demo/telemetry.sql) за день до её создания и контрольные данные за январь 2025 года.

В версии задания 2 (коммит `3f5ad47`) Airflow загружал данные из CRM и базы телеметрии. После [задания 4](README_4.md) историю владения доставляет Debezium. Airflow [загружает телеметрию](dag/dags/bionicpro_etl.py), удаляет точные дубли и запускает расчёт в ClickHouse.

[Витрина](dag/cdc/schema.sql) `mart.prosthesis_daily_cdc` хранит число движений и ошибок по клиенту, дате и протезу. Ключ сортировки `(owner_id, report_date, prosthesis_id)` ускоряет выборку по владельцу и периоду.

## Контрольный день

После [запуска стенда](README.md) дождитесь готовности Airflow и выполните команды из корня проекта.

```sh
docker compose -f dag/compose.yaml exec airflow airflow dags trigger prosthesis_daily -c '{"report_date":"2025-01-15"}'
docker compose -f dag/compose.yaml exec airflow airflow dags list-runs prosthesis_daily
```

Повторяйте вторую команду до статуса `success` у нового ручного запуска. Проверьте [отчёты за 15 января](README_2.4.md). Повторный запуск заменяет раздел за этот день без дублирования строк и обновляет [версию кеша](README_3.md).
