# 2.1. Архитектура отчётности

[Схема в draw.io](task2.1/BionicPRO_reports.drawio) · [Схема в PNG](task2.1/BionicPRO_reports.drawio.png) · [Модель C4](task1.1/BionicPRO_C4_model.png)

На схеме задания 2 Airflow загружает телеметрию из PostgreSQL и историю владения протезами из CRM. Для каждого события определяется владелец на момент измерения. В ClickHouse сохраняются суточные итоги по владельцу и протезу. Запрос отчёта через API читает готовые данные без запуска DAG.

В итоговой версии [Debezium и Kafka](README_4.md) доставляют изменения CRM, [Airflow](README_2.2.md) загружает телеметрию, а ClickHouse объединяет данные. [API](README_2.3.md) возвращает ссылку на файл в [MinIO через CDN](README_3.md).
