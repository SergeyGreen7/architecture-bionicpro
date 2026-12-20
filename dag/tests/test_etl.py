"""Интеграционные проверки на отдельном стенде с PostgreSQL, CRM и ClickHouse."""

import os
import unittest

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
        self.crm_count = etl.load_day(DAY, "crm_ownership", etl.crm_rows)
        self.telemetry_count = etl.load_day(DAY, "telemetry", etl.telemetry_rows)
        self.assertEqual((self.crm_count, self.telemetry_count), (3, 6))

    def publish(self):
        return etl.publish_mart(DAY, etl.build_mart(self.crm_count, self.telemetry_count))

    def results(self):
        return etl.clickhouse("""
            SELECT owner_id, client_id, prosthesis_id, movement_count, error_count
            FROM mart.prosthesis_daily WHERE report_date = '2025-01-15'
            ORDER BY owner_id, prosthesis_id
        """).splitlines()

    def test_transfer_pagination_duplicates_and_replay(self):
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
        self.assertEqual(dict(first, **{DAY: second[DAY]}), second)

    def test_replaced_partition_survives_reload(self):
        self.publish()
        expected = self.results()
        self.publish()
        # Повторное чтение частей с диска, как при рестарте ClickHouse.
        etl.clickhouse("DETACH TABLE mart.prosthesis_daily SYNC")
        etl.clickhouse("ATTACH TABLE mart.prosthesis_daily")
        self.assertEqual(self.results(), expected)

    def test_invalid_ownership_preserves_previous_results(self):
        self.publish()
        previous = self.results()
        for change, count in (
            ("INSERT INTO staging.crm_ownership SELECT * FROM staging.crm_ownership LIMIT 1", 4),
            ("TRUNCATE TABLE staging.crm_ownership", 0),
        ):
            etl.clickhouse(change)
            self.crm_count = count
            with self.assertRaisesRegex(ValueError, "периоды владения"):
                self.publish()
            self.assertEqual(self.results(), previous)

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
        count = etl.build_mart(self.crm_count, self.telemetry_count)
        etl.clickhouse("TRUNCATE TABLE staging.prosthesis_daily")
        with self.assertRaises(ValueError):
            etl.publish_mart(DAY, count)
        self.assertEqual(self.results(), previous)

    def test_partial_rerun_after_empty_day_preserves_published_day(self):
        self.publish()
        previous = self.results()
        # Следующий запуск заменил рабочие данные. Повторяем только последние
        # задачи старого запуска, без повторного извлечения его данных.
        empty_day = "2025-01-17"
        etl.load_day(empty_day, "crm_ownership", etl.crm_rows)
        self.assertEqual(etl.load_day(empty_day, "telemetry", etl.telemetry_rows), 0)
        with self.assertRaisesRegex(ValueError, "Рабочие данные изменились"):
            self.publish()
        self.assertEqual(self.results(), previous)

    def test_empty_day_replaces_only_its_partition(self):
        self.publish()
        other_day = "2025-01-16"
        owners = etl.load_day(other_day, "crm_ownership", etl.crm_rows)
        events = etl.load_day(other_day, "telemetry", etl.telemetry_rows)
        self.assertEqual(etl.publish_mart(other_day, etl.build_mart(owners, events)), 1)
        self.crm_count = etl.load_day(DAY, "crm_ownership", etl.crm_rows)
        etl.clickhouse("TRUNCATE TABLE staging.telemetry")
        self.telemetry_count = 0
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.publish(), 0)
        self.assertEqual(self.results(), [])
        self.assertEqual(etl.clickhouse("""
            SELECT error_count FROM mart.prosthesis_daily WHERE report_date = '2025-01-16'
        """), "1")
