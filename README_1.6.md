# 1.6. Яндекс ID и согласие на сохранение профиля

## Настройка

1. В [настройках приложения Яндекс OAuth](https://yandex.ru/dev/id/doc/ru/register-auth) выберите **Веб-сервисы**. Разрешите доступ к электронной почте (`login:email`) и к логину, имени, фамилии и полу (`login:info`). Укажите адрес возврата без завершающего слеша.

   ```text
   http://localhost:8080/realms/reports-realm/broker/yandex/endpoint
   ```

2. Перед [запуском](README.md) заполните `YANDEX_CLIENT_ID` и `YANDEX_CLIENT_SECRET` в корневом `.env`. Используйте `YANDEX_SCOPE="login:email login:info"`. Оба права должны быть разрешены и на стороне Яндекса.
3. При обновлении существующего стенда выполните `docker compose up -d --build`, дождитесь запуска Keycloak и [обновите realm](README_1.5.md#обновление-существующего-realm). Повторный запуск пропускает импорт существующего realm. Если изменились реквизиты Яндекса, обновите их в **Identity providers → Яндекс ID** в [Keycloak](http://localhost:8080/admin/).

## Вход и сохранение данных

Откройте [BionicPRO](http://localhost:3000) и выберите **Login → Яндекс ID**. При входе [Keycloak](keycloak/realm-export.json) сам запрашивает данные для идентификации. Для новой учётной записи проверьте в **Users → Details**, что поля **First name** и **Last name** заполнены из [`first_name` и `last_name`](https://yandex.ru/dev/id/doc/ru/user-information). После [MFA](README_1.5.md) приложение запрашивает отдельное согласие на сохранение профиля.

- **Continue without saving** — приложение не получает токен Яндекса, не делает дополнительного запроса профиля и не меняет записи в БД. В этой сессии `GET /auth/profile` возвращает `403`.
- **Allow and save** — [бэкенд](backend/app.py) получает токен Яндекса из сессии Keycloak через [Identity Brokering API v2](https://www.keycloak.org/docs/latest/server_development/index.html#_identity_broker). Эта версия включена в [Docker Compose](docker-compose.yaml) для запроса `POST /realms/reports-realm/broker/yandex/token`. Затем бэкенд [запрашивает профиль](backend/profiles.py) и сохраняет ID, логин и почту в таблицу `profiles` SQLite по ключу `sub` из Keycloak. [Мой профиль](http://localhost:3000/auth/profile) возвращает сохранённые данные.

Согласие не меняет [права на отчёты](README_2.4.md). Если Keycloak сообщает `cookie_not_found`, начните вход заново из приложения в том же браузере. Используйте `localhost` на всех шагах и не открывайте адрес возврата напрямую.
