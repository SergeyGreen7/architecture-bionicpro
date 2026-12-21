# 2.3. API отчётов на Python

[Сервис Flask](backend/reports.py) принимает `GET /reports` на `http://localhost:8000`. Требуется заголовок `Authorization: Bearer <access_token>` с аудиторией `reports-api` и ролью `prothetic_user`. [BFF](backend/app.py) передаёт этот токен из серверной сессии.

| Параметр | Граница периода в UTC | По умолчанию |
| --- | --- | --- |
| `start` | Первый день включительно | За 30 дней до `end` |
| `end` | Первый день за пределами периода | Сегодня |

Формат дат — `YYYY-MM-DD`. Допустимы от 1 до 366 завершённых суток. Например, запрос `GET /reports?start=2025-01-15&end=2025-01-16` охватывает только 15 января.

Перед выдачей ссылки и при каждом скачивании API [проверяет версии всех дней](backend/report_storage.py) в `mart/revisions.json`. Дата `end` в проверку не входит.

* Если [Airflow](README_2.2.md) опубликовал весь период, API возвращает `200`, границы периода и защищённую ссылку `url` на [JSON-файл](README_3.md). При отсутствии файла в MinIO API читает `mart.prosthesis_daily_cdc` по [владельцу](README_2.4.md) и датам. В `rows` указаны `movement_count` и `error_count` по дням и протезам. Если у владельца нет событий, файл содержит `"rows": []`.
* Если хотя бы один день пропущен или пересчитывается, API возвращает `503` с кодом `report_not_ready` и списком `missing_dates`. Сервис не формирует частичный файл и не выдаёт ссылку.

Например, для `GET /reports?start=2025-01-15&end=2025-01-18` при опубликованных 15 и 17 января и пропуске 16 января ответ будет таким.

```json
{
  "code": "report_not_ready",
  "error": "Report data is not ready for the requested period",
  "missing_dates": ["2025-01-16"]
}
```
