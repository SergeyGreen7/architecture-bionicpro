# 1.2. Вход с PKCE

[Бэкенд BionicPRO](backend/oidc.py) использует OpenID Connect Authorization Code Flow с PKCE. В [Keycloak](keycloak/realm-export.json) для клиента `bionicpro-auth` обязателен метод `S256`. Старый клиент `reports-frontend` отключён.

В [приложении](http://localhost:3000) откройте **Network** в инструментах разработчика, включите **Preserve log** и нажмите **Login**. У запроса к `/protocol/openid-connect/auth` проверьте `response_type=code`, `code_challenge_method=S256` и непустой `code_challenge`.

После возврата на `/auth/callback` сервер проверяет `state`, передаёт `code_verifier` в Keycloak при обмене кода и проверяет ID-токен и `nonce`. Обмен токенами происходит на сервере и в браузере не виден.
