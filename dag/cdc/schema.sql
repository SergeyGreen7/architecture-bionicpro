CREATE DATABASE IF NOT EXISTS cdc;

-- The connector emits one JSON envelope per Kafka record, without schemas or tombstones.
CREATE TABLE IF NOT EXISTS cdc.crm_kafka (message String)
ENGINE = Kafka
SETTINGS kafka_broker_list = 'kafka:9092',
         kafka_topic_list = 'crm.public.ownership',
         kafka_group_name = 'bionicpro-ownership-v1',
         kafka_format = 'JSONAsString',
         kafka_num_consumers = 1,
         kafka_flush_interval_ms = 1000;

-- The topic has exactly one partition. Its offset is the replay checkpoint.
CREATE TABLE IF NOT EXISTS cdc.ownership_changes (
    stream_offset UInt64,
    lsn UInt64,
    op Enum8('r' = 1, 'c' = 2, 'u' = 3, 'd' = 4),
    snapshot String,
    id UInt64,
    client_id UInt64,
    owner_id String,
    prosthesis_id String,
    valid_from DateTime64(6, 'UTC'),
    valid_to Nullable(DateTime64(6, 'UTC')),
    old_device String,
    old_from Nullable(DateTime64(6, 'UTC')),
    old_to Nullable(DateTime64(6, 'UTC'))
) ENGINE = ReplacingMergeTree ORDER BY stream_offset;

CREATE MATERIALIZED VIEW IF NOT EXISTS cdc.capture_ownership
TO cdc.ownership_changes AS
WITH JSONExtractString(message, 'op') AS operation,
     JSONExtractRaw(message, 'before') AS previous_row,
     if(operation = 'd', previous_row, JSONExtractRaw(message, 'after')) AS current_row
SELECT _offset AS stream_offset,
       JSONExtractUInt(message, 'source', 'lsn') AS lsn,
       operation AS op,
       JSONExtractString(message, 'source', 'snapshot') AS snapshot,
       JSONExtractUInt(current_row, 'id') AS id,
       JSONExtractUInt(current_row, 'client_id') AS client_id,
       JSONExtractString(current_row, 'owner_id') AS owner_id,
       JSONExtractString(current_row, 'prosthesis_id') AS prosthesis_id,
       parseDateTime64BestEffort(JSONExtractString(current_row, 'valid_from'), 6, 'UTC') AS valid_from,
       parseDateTime64BestEffortOrNull(JSONExtractString(current_row, 'valid_to'), 6, 'UTC') AS valid_to,
       JSONExtractString(previous_row, 'prosthesis_id') AS old_device,
       parseDateTime64BestEffortOrNull(JSONExtractString(previous_row, 'valid_from'), 6, 'UTC') AS old_from,
       parseDateTime64BestEffortOrNull(JSONExtractString(previous_row, 'valid_to'), 6, 'UTC') AS old_to
FROM cdc.crm_kafka;

-- Choose one entire row so NULL valid_to survives. Delete filtering must follow argMax.
CREATE VIEW IF NOT EXISTS cdc.ownership AS
SELECT id, state.2 AS client_id, state.3 AS owner_id, state.4 AS prosthesis_id,
       state.5 AS valid_from, state.6 AS valid_to
FROM (
    SELECT id, argMax(tuple(op, client_id, owner_id, prosthesis_id, valid_from, valid_to),
                      tuple(lsn, stream_offset)) AS state
    FROM cdc.ownership_changes GROUP BY id
)
WHERE state.1 != 'd';

-- Preserve deduplicated telemetry for corrections to already published days.
CREATE TABLE IF NOT EXISTS cdc.telemetry (
    event_id String,
    prosthesis_id String,
    event_time DateTime64(6, 'UTC'),
    event_type Enum8('movement' = 1, 'error' = 2)
) ENGINE = MergeTree PARTITION BY toYYYYMMDD(event_time)
ORDER BY (prosthesis_id, event_time, event_id);

CREATE TABLE IF NOT EXISTS staging.telemetry_day AS cdc.telemetry;

CREATE TABLE IF NOT EXISTS mart.prosthesis_daily_cdc (
    owner_id String,
    client_id UInt64,
    report_date Date,
    prosthesis_id String,
    movement_count UInt64,
    error_count UInt64
) ENGINE = MergeTree PARTITION BY toYYYYMMDD(report_date)
ORDER BY (owner_id, report_date, prosthesis_id);

CREATE TABLE IF NOT EXISTS staging.daily_blocks AS mart.prosthesis_daily_cdc;
CREATE TABLE IF NOT EXISTS staging.daily_cdc AS mart.prosthesis_daily_cdc;

-- An incremental MV only reacts to inserts on its left. Replay a changed day
-- through this input both for a new telemetry batch and for CRM corrections.
CREATE TABLE IF NOT EXISTS staging.report_input AS cdc.telemetry ENGINE = Null;

CREATE MATERIALIZED VIEW IF NOT EXISTS cdc.aggregate_daily
TO staging.daily_blocks AS
SELECT o.owner_id AS owner_id, o.client_id AS client_id, toDate(t.event_time) AS report_date,
       t.prosthesis_id AS prosthesis_id,
       countIf(t.event_type = 'movement') AS movement_count,
       countIf(t.event_type = 'error') AS error_count
FROM staging.report_input AS t
ALL INNER JOIN cdc.ownership AS o ON t.prosthesis_id = o.prosthesis_id
WHERE o.valid_from <= t.event_time AND (o.valid_to IS NULL OR t.event_time < o.valid_to)
GROUP BY o.owner_id, o.client_id, report_date, t.prosthesis_id;
