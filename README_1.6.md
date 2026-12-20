# 1.6. Яндекс ID и согласие на сохранение профиля

## Настройка

1. [Зарегистрируйте приложение для авторизации в Яндекс OAuth](https://yandex.ru/dev/id/doc/ru/register-auth). Выберите платформу **Веб-сервисы**, разрешите доступ к почте (`login:email`) и укажите адрес возврата в Keycloak без завершающего слеша.

   ```text
   http://localhost:8080/realms/reports-realm/broker/yandex/endpoint
   ```

2. Перед [запуском](README.md) заполните `YANDEX_CLIENT_ID` и `YANDEX_CLIENT_SECRET` в корневом `.env`. Оставьте `YANDEX_SCOPE=login:email`. Если `reports-realm` уже создан, обновите реквизиты и в **Identity providers → Яндекс ID** в [Keycloak](http://localhost:8080/admin/). Повторный запуск пропускает импорт существующего realm.

## Проверка

Нажмите **Login → Яндекс ID**. [Keycloak](keycloak/realm-export.json) выполняет вход через Identity Brokering. После возврата [BionicPRO](http://localhost:3000) спрашивает, можно ли сохранить профиль.

- **Allow and save** — [бэкенд](backend/app.py) получает токен Яндекса через Keycloak, [запрашивает профиль](backend/profiles.py) и сохраняет ID, логин при наличии и почту в таблицу `profiles` SQLite. Ключ записи — `sub` из Keycloak. [Мой профиль](http://localhost:3000/auth/profile) возвращает сохранённые данные.
- **Continue without saving** — бэкенд пропускает запрос в Яндекс и оставляет прежние записи без изменений. В этой сессии `/auth/profile` возвращает `403`.

Согласие на сохранение профиля не даёт прав на [просмотр отчётов](README_2.4.md).
