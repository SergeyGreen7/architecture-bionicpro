CREATE DATABASE IF NOT EXISTS staging;
CREATE DATABASE IF NOT EXISTS mart;

-- Рабочие таблицы содержат один обрабатываемый интервал.
CREATE TABLE IF NOT EXISTS staging.telemetry (
    event_id String,
    prosthesis_id String,
    event_time DateTime64(6, 'UTC'),
    event_type Enum8('movement' = 1, 'error' = 2)
) ENGINE = MergeTree ORDER BY (prosthesis_id, event_time);

CREATE VIEW IF NOT EXISTS staging.events AS
    SELECT DISTINCT event_id, prosthesis_id, event_time, event_type
    FROM staging.telemetry;
