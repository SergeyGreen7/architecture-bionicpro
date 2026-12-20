# 1.4. Вход через LDAP

В [Keycloak](keycloak/realm-export.json) провайдер `bionicpro-branch-ldap` читает пользователей из OpenLDAP в режиме `READ_ONLY`. Маппер `branch-realm-roles` сопоставляет [группы каталога](ldap/config.ldif) с одноимёнными ролями `reports-realm`.

| Логин | Роль |
| --- | --- |
| `john.doe`, `alex.johnson` | `prothetic_user` |
| `jane.smith` | `user` |

Войдите в [BionicPRO](http://localhost:3000) с паролем `password` и пройдите [MFA](README_1.5.md). У `john.doe` есть право на отчёт, но в демонстрационной CRM за ним нет протезов. Интерфейс покажет отсутствие данных. Для `jane.smith` API вернёт `403`.
