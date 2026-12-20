CREATE DATABASE IF NOT EXISTS staging;
CREATE DATABASE IF NOT EXISTS mart;

-- Рабочие таблицы содержат один обрабатываемый интервал.
CREATE TABLE IF NOT EXISTS staging.crm_ownership (
    prosthesis_id String,
    client_id UInt64,
    owner_id String,
    valid_from DateTime64(6, 'UTC'),
    valid_to Nullable(DateTime64(6, 'UTC'))
) ENGINE = MergeTree ORDER BY (prosthesis_id, valid_from);

CREATE TABLE IF NOT EXISTS staging.telemetry (
    event_id String,
    prosthesis_id String,
    event_time DateTime64(6, 'UTC'),
    event_type Enum8('movement' = 1, 'error' = 2)
) ENGINE = MergeTree ORDER BY (prosthesis_id, event_time);

CREATE VIEW IF NOT EXISTS staging.events AS
    SELECT DISTINCT event_id, prosthesis_id, event_time, event_type
    FROM staging.telemetry;

-- ALL сохраняет все совпадения, чтобы проверка могла обнаружить пересечения.
CREATE VIEW IF NOT EXISTS staging.owned_events AS
    SELECT e.event_id AS event_id, e.prosthesis_id AS prosthesis_id,
           e.event_time AS event_time, e.event_type AS event_type,
           c.client_id AS client_id, c.owner_id AS owner_id
    FROM staging.events AS e
    ALL INNER JOIN staging.crm_ownership AS c ON e.prosthesis_id = c.prosthesis_id
    WHERE c.valid_from <= e.event_time
      AND (c.valid_to IS NULL OR e.event_time < c.valid_to);

CREATE TABLE IF NOT EXISTS mart.prosthesis_daily (
    owner_id String,
    client_id UInt64,
    report_date Date,
    prosthesis_id String,
    movement_count UInt64,
    error_count UInt64
) ENGINE = MergeTree
PARTITION BY toYYYYMMDD(report_date)
ORDER BY (owner_id, report_date, prosthesis_id);

CREATE TABLE IF NOT EXISTS staging.prosthesis_daily AS mart.prosthesis_daily;
