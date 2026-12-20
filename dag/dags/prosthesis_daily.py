"""Ежедневный расчёт витрины по клиентам и протезам."""

from datetime import UTC, date, datetime, timedelta

from airflow.sdk import Param, dag, get_current_context, task
from airflow.timetables.interval import CronDataIntervalTimetable

import bionicpro_etl as etl


@dag(
    dag_id="prosthesis_daily",
    start_date=datetime(2025, 1, 1, tzinfo=UTC),
    schedule=CronDataIntervalTimetable("0 0 * * *", timezone="UTC"),
    catchup=False,
    max_active_runs=1,
    default_args={"retries": 2, "retry_delay": timedelta(minutes=1)},
    params={
        "report_date": Param(
            None,
            type=["null", "string"],
            format="date",
            description="Дата пересчёта в UTC, по умолчанию предыдущие сутки",
        )
    },
    tags=["bionicpro", "reports"],
)
def prosthesis_daily():
    @task(retries=0)
    def report_day():
        context = get_current_context()
        run = context["dag_run"]
        override = context["params"]["report_date"]
        if override:
            day = date.fromisoformat(override)
        elif run.data_interval_start:
            day = run.data_interval_start.astimezone(UTC).date()
        else:
            # Ручной запуск Airflow 3 может не иметь логического интервала.
            day = run.run_after.astimezone(UTC).date() - timedelta(days=1)
        if day >= datetime.now(UTC).date():
            raise ValueError("Можно пересчитать только завершённые сутки")
        return day.isoformat()

    @task
    def extract_crm(day):
        return etl.load_day(day, "crm_ownership", etl.crm_rows)

    @task
    def extract_telemetry(day):
        return etl.load_day(day, "telemetry", etl.telemetry_rows)

    @task
    def aggregate(crm_count, telemetry_count):
        return etl.build_mart(crm_count, telemetry_count)

    @task
    def validate_and_publish(day, event_count):
        return etl.publish_mart(day, event_count)

    day = report_day()
    events = aggregate(extract_crm(day), extract_telemetry(day))
    validate_and_publish(day, events)


daily_dag = prosthesis_daily()
