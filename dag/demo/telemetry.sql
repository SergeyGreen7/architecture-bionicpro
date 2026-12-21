CREATE DATABASE telemetry;
\connect telemetry

CREATE TABLE telemetry_events (
    event_id text NOT NULL,
    prosthesis_id text NOT NULL,
    event_time timestamptz NOT NULL,
    event_type text NOT NULL CHECK (event_type IN ('movement', 'error'))
);
CREATE INDEX ON telemetry_events (event_time);

CREATE ROLE telemetry_reader LOGIN PASSWORD 'local-reader';
GRANT CONNECT ON DATABASE telemetry TO telemetry_reader;
GRANT USAGE ON SCHEMA public TO telemetry_reader;
GRANT SELECT ON telemetry_events TO telemetry_reader;

-- Данные для первого планового запуска после создания базы.
INSERT INTO telemetry_events VALUES
    ('demo-1', 'P-01', CURRENT_DATE - 1 + TIME '08:00', 'movement'),
    ('demo-2', 'P-01', CURRENT_DATE - 1 + TIME '09:00', 'error'),
    ('demo-3', 'P-02', CURRENT_DATE - 1 + TIME '10:00', 'movement'),
    ('demo-4', 'P-02', CURRENT_DATE - 1 + TIME '11:00', 'movement');

-- Контрольный день. P-01 передан другому клиенту ровно в 12:00 UTC.
INSERT INTO telemetry_events VALUES
    ('before', 'P-01', '2025-01-14 23:59:59+00', 'error'),
    ('a', 'P-01', '2025-01-15 00:00:00+00', 'movement'),
    ('a', 'P-01', '2025-01-15 00:00:00+00', 'movement'),
    ('b', 'P-01', '2025-01-15 11:59:59.999999+00', 'error'),
    ('c', 'P-01', '2025-01-15 12:00:00+00', 'movement'),
    ('d', 'P-01', '2025-01-15 23:59:59+00', 'movement'),
    ('e', 'P-02', '2025-01-15 14:00:00+00', 'movement'),
    ('after', 'P-01', '2025-01-16 00:00:00+00', 'error');
