"""Интеграционные проверки на отдельном стенде с PostgreSQL, CRM и ClickHouse."""

import os
import time
import unittest

import psycopg2

import bionicpro_etl as etl

DAY = "2025-01-15"


class ScheduleTest(unittest.TestCase):
    def test_midnight_run_covers_previous_day(self):
        import pendulum
        from airflow.timetables.base import TimeRestriction
        from prosthesis_daily import daily_dag

        start = pendulum.datetime(2025, 1, 15, tz="UTC")
        end = start.add(days=1)
        run = daily_dag.timetable.next_dagrun_info(
            last_automated_data_interval=None,
            restriction=TimeRestriction(earliest=start, latest=None, catchup=True),
        )
        self.assertEqual(run.data_interval.start, start)
        self.assertEqual(run.data_interval.end, end)
        self.assertEqual(run.run_after, end)
        self.assertEqual(daily_dag.max_active_runs, 1)


@unittest.skipUnless(os.getenv("DAG_TEST_STACK") == "1", "Запустите sh tests/run.sh")
class DailyMartTest(unittest.TestCase):
    def setUp(self):
        self.telemetry_count = etl.load_day(DAY)
        self.assertEqual(self.telemetry_count, 6)

    def publish(self):
        return etl.publish_mart(DAY, self.telemetry_count)

    def results(self):
        return etl.clickhouse("""
            SELECT owner_id, client_id, prosthesis_id, movement_count, error_count
            FROM mart.prosthesis_daily_cdc WHERE report_date = '2025-01-15'
            ORDER BY owner_id, prosthesis_id
        """).splitlines()

    def test_transfer_duplicates_and_replay(self):
        for _ in range(2):
            self.assertEqual(self.publish(), 3)
            self.assertEqual(self.results(), [
                "pilot-a\t101\tP-01\t1\t1",
                "pilot-a\t101\tP-02\t1\t0",
                "pilot-b\t102\tP-01\t2\t0",
            ])

    def test_publication_versions_change_only_after_validation(self):
        storage = etl.revision_store()
        self.publish()
        first = etl.read_revisions(storage)
        self.assertTrue(first[DAY])
        with self.assertRaises(ValueError):
            etl.publish_mart(DAY, 999)
        self.assertEqual(etl.read_revisions(storage), first)
        self.publish()
        second = etl.read_revisions(storage)
        self.assertNotEqual(second[DAY], first[DAY])
        self.assertEqual({**first, DAY: second[DAY]}, second)

    def test_replaced_partition_survives_reload(self):
        self.publish()
        expected = self.results()
        self.publish()
        # Повторное чтение частей с диска, как при рестарте ClickHouse.
        etl.clickhouse("DETACH TABLE mart.prosthesis_daily_cdc SYNC")
        etl.clickhouse("ATTACH TABLE mart.prosthesis_daily_cdc")
        self.assertEqual(self.results(), expected)

    def test_ownership_changes_republish_and_invalidate_cache(self):
        # Only the disposable PostgreSQL instance created by tests/run.sh.
        conn = psycopg2.connect("postgresql://crm_admin:local-crm-admin@crm/crm")
        self.addCleanup(conn.close)
        conn.autocommit = True
        cursor = conn.cursor()
        self.publish()
        storage = etl.revision_store()
        initial = self.results()
        first = etl.read_revisions(storage)
        cursor.execute("UPDATE ownership SET owner_id='pilot-b', client_id=102 WHERE id=3")
        updated = self.wait_for_publication(storage, first)
        self.assertIn("pilot-b\t102\tP-02\t1\t0", self.results())
        self.assertNotIn("pilot-a\t101\tP-02\t1\t0", self.results())

        cursor.execute("DELETE FROM ownership WHERE id=3")
        deleted = self.wait_for_publication(storage, updated)
        self.assertFalse(any("P-02" in row for row in self.results()))
        cursor.execute("""
            INSERT INTO ownership VALUES
                (3, 101, 'pilot-a', 'P-02', '2024-01-01 00:00+00', NULL)
        """)
        self.wait_for_publication(storage, deleted)
        self.assertEqual(self.results(), initial)
        self.assertEqual(etl.clickhouse("""
            SELECT groupArray(op) FROM
              (SELECT op FROM cdc.ownership_changes FINAL WHERE id=3 ORDER BY stream_offset)
        """), "['r','u','d','c']")

    def wait_for_publication(self, storage, previous):
        deadline = time.monotonic() + 90
        while time.monotonic() < deadline:
            current = etl.read_revisions(storage)
            if current.get(DAY) and current[DAY] != previous[DAY]:
                self.assertGreater(current["_crm_next_offset"], previous["_crm_next_offset"])
                return current
            time.sleep(1)
        self.fail("CDC update did not reach the report mart and S3 manifest")

    def test_overlap_rejected_at_source(self):
        conn = psycopg2.connect("postgresql://crm_admin:local-crm-admin@crm/crm")
        self.addCleanup(conn.close)
        with self.assertRaises(psycopg2.errors.ExclusionViolation):
            conn.cursor().execute("""
                INSERT INTO ownership (client_id, owner_id, prosthesis_id, valid_from)
                VALUES (101, 'pilot-a', 'P-01', '2025-01-01 00:00+00')
            """)

    def test_replayed_kafka_envelope_does_not_duplicate_totals(self):
        self.publish()
        expected = self.results()
        etl.clickhouse("""
            INSERT INTO cdc.ownership_changes
            SELECT * FROM cdc.ownership_changes ORDER BY stream_offset LIMIT 1
        """)
        self.publish()
        self.assertEqual(self.results(), expected)

    def test_conflicting_event_ids(self):
        etl.clickhouse("""
            INSERT INTO staging.telemetry VALUES ('a', 'P-02', '2025-01-15 05:00:00', 'error')
        """)
        self.telemetry_count += 1
        with self.assertRaisesRegex(ValueError, "ID событий"):
            self.publish()

    def test_incomplete_aggregate_is_not_published(self):
        self.publish()
        previous = self.results()
        etl.clickhouse("TRUNCATE TABLE staging.telemetry")
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.results(), previous)

    def test_partial_rerun_after_empty_day_preserves_published_day(self):
        self.publish()
        previous = self.results()
        # Следующий запуск заменил рабочие данные. Повторяем только последние
        # задачи старого запуска, без повторного извлечения его данных.
        empty_day = "2025-01-17"
        self.assertEqual(etl.load_day(empty_day), 0)
        with self.assertRaisesRegex(ValueError, "Рабочие данные изменились"):
            self.publish()
        self.assertEqual(self.results(), previous)

    def test_empty_day_replaces_only_its_partition(self):
        self.publish()
        other_day = "2025-01-16"
        self.assertEqual(etl.publish_mart(other_day, etl.load_day(other_day)), 1)
        etl.clickhouse("TRUNCATE TABLE staging.telemetry")
        self.telemetry_count = 0
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.results(), [])
        self.assertEqual(etl.clickhouse("""
            SELECT error_count FROM mart.prosthesis_daily_cdc WHERE report_date = '2025-01-16'
        """), "1")
