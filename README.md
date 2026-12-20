# BionicPRO

Веб-приложение для просмотра отчётов о работе протезов. Для локального запуска нужен Docker Compose v2. Выполняйте команды из корня проекта.

## Запуск

1. При первой установке скопируйте шаблон и сгенерируйте секрет.

   ```sh
   cp -n ".env example" .env
   openssl rand -hex 32
   ```

2. Укажите секрет в `BIONICPRO_AUTH_CLIENT_SECRET` в `.env`. Если `reports-realm` уже существует, используйте его текущий секрет клиента `bionicpro-auth`. Для входа через [Яндекс ID](README_1.6.md) укажите реквизиты до первого запуска.
3. Запустите сначала хранилища и обработку данных, затем приложение.

   ```sh
   docker compose -f dag/compose.yaml up -d --wait --wait-timeout 300
   docker compose --profile reports up -d --build
   ```

## Проверка отчёта

Дождитесь запуска [Keycloak](http://localhost:8080) и успешного расчёта [контрольного дня](README_2.2.md). Откройте [BionicPRO](http://localhost:3000), нажмите **Login** и настройте [MFA](README_1.5.md) при первом входе.

| Логин | Пароль для локального стенда | Результат |
| --- | --- | --- |
| `prothetic1`, `prothetic2` | `prothetic123` | Отчёт по своим протезам |
| `user1` | `password123` | Вход разрешён, отчёт недоступен |

Укажите **15.01.2025** в обоих полях и нажмите **Download Report**. Сравните файл с [ожидаемыми данными](README_2.4.md).

## Задания

- **1. Вход и управление доступом** · 1.1. Проектная модель C4 ([PNG](task1.1/BionicPRO_C4_model.png), [draw.io](task1.1/BionicPRO_C4_model.drawio)) · [1.2. PKCE](README_1.2.md) · [1.3. Сессии](README_1.3.md) · [1.4. LDAP](README_1.4.md) · [1.5. MFA](README_1.5.md) · [1.6. Яндекс ID](README_1.6.md)
- **2. Сервис отчётов** · [2.1. Архитектура](README_2.1.md) · [2.2. Airflow](README_2.2.md) · [2.3. API](README_2.3.md) · [2.4. Права доступа](README_2.4.md) · [2.5. Скачивание](README_2.5.md)
- [**3. Хранение отчётов в MinIO и кеширование в Nginx**](README_3.md)
- [**4. Изменения CRM через Debezium и Kafka в ClickHouse**](README_4.md)

## Тесты

Для тестов API нужны Python 3.11+ и [зависимости](backend/requirements.txt), для интерфейса — Node.js и `npm ci` в каталоге `frontend`. Интеграционные тесты запускают отдельный стенд Docker. При нехватке памяти сначала остановите основной стенд.

```sh
PYTHONPATH=backend python3 -m unittest discover -s backend/tests -v
(cd frontend && CI=true npm test -- --watchAll=false --runInBand)
sh dag/tests/run.sh
```

## Остановка с сохранением данных

```sh
docker compose --profile reports down
docker compose -f dag/compose.yaml down
```
