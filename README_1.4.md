# 1.4. Вход через LDAP

В [Keycloak](keycloak/realm-export.json) провайдер `bionicpro-branch-ldap` читает пользователей из OpenLDAP в режиме `READ_ONLY`. Маппер `branch-realm-roles` сопоставляет [группы каталога](ldap/config.ldif) с одноимёнными ролями `reports-realm`.

| Логин | Роль |
| --- | --- |
| `john.doe`, `alex.johnson` | `prothetic_user` |
| `jane.smith` | `user` |

Войдите в [BionicPRO](http://localhost:3000) с паролем `password` и пройдите [MFA](README_1.5.md). У `john.doe` есть право на отчёт, но в демонстрационной CRM за ним нет протезов. Интерфейс покажет отсутствие данных. Для `jane.smith` API вернёт `403`.

## Результат синхронизации

В [консоли Keycloak](http://localhost:8080/admin/) выберите **reports-realm → User federation → bionicpro-branch-ldap → Action → Sync all users**. При повторной синхронизации Keycloak обновляет три записи, сохраняя их идентификаторы. В **Users → Role mapping** проверьте роли по таблице.

[Итоговый экспорт](keycloak/keycloak-results-export.json) содержит шесть локальных пользователей и три записи с `federationLink`, LDAP DN и ролями. Из него исключены пароли, данные OTP и секреты клиентов. Для запуска используется [исходный realm](keycloak/realm-export.json).
