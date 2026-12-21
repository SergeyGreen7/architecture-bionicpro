import os
import tempfile
import unittest
from time import monotonic
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import requests

from app import LOGIN_COOKIE, SESSION_COOKIE, create_app
from sessions import SessionStore


class ReportSessionTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = SessionStore()
        self.origin = "https://app.example.test"
        settings = {
            "PUBLIC_ORIGIN": self.origin,
            "BIONICPRO_AUTH_CLIENT_SECRET": "fake",
            "PROFILE_DB_PATH": directory.name + "/profiles.sqlite",
            "REPORTS_API_URL": "http://reports-api:8000",
            "KEYCLOAK_INTERNAL_URL": "http://keycloak:8080",
        }
        with patch.dict(os.environ, settings), patch("app.SessionStore", return_value=self.store):
            self.client = create_app().test_client()
        proxy = patch("app.requests.get")
        self.addCleanup(proxy.stop)
        self.get_report = proxy.start()
        self.get_report.return_value.status_code = 200
        self.get_report.return_value.headers = {"X-Report-Cache": "HIT"}
        self.get_report.return_value.content = b'{"url":"https://app.example.test/cdn/reports/test"}'

    def login(self):
        now = monotonic()
        session = self.store.from_tokens(
            {"access_token": "server-token", "refresh_token": "refresh", "expires_in": 120},
            now, now + 900, "pilot-a", None,
        )
        session_id = self.store.save(session)
        self.client.set_cookie(SESSION_COOKIE, session_id)
        return session_id

    @patch("oidc.requests.post")
    def test_logout_ends_sso_clears_cookies_and_invalidates_old_session(self, post):
        post.return_value.status_code = 204
        old_id = self.login()
        login_id, _ = self.store.start_login(None)
        self.client.set_cookie(LOGIN_COOKIE, login_id)
        response = self.client.post("/auth/logout", headers={"Origin": self.origin})
        self.assertEqual((response.status_code, response.location), (303, "/"))
        post.assert_called_once_with(
            "http://keycloak:8080/realms/reports-realm/protocol/openid-connect/logout",
            data={"refresh_token": "refresh"}, auth=("bionicpro-auth", "fake"),
            timeout=5, allow_redirects=False,
        )
        self.assertIsNone(self.client.get_cookie(SESSION_COOKIE))
        self.assertIsNone(self.client.get_cookie(LOGIN_COOKIE))
        self.assertIsNone(self.store.take_login(login_id))
        self.client.set_cookie(SESSION_COOKIE, old_id)
        self.assertFalse(self.client.get("/auth/session").json["authenticated"])
        self.assertEqual(self.client.post("/api/reports", headers={"Origin": self.origin}).status_code, 401)

    @patch("oidc.requests.post")
    def test_logout_requires_same_origin_post(self, post):
        self.login()
        self.assertEqual(self.client.get("/auth/logout").status_code, 405)
        self.assertEqual(self.client.post("/auth/logout").status_code, 403)
        self.assertEqual(self.client.post("/auth/logout", headers={"Origin": "https://other.test"}).status_code, 403)
        self.assertTrue(self.client.get("/auth/session").json["authenticated"])
        post.assert_not_called()

    @patch("oidc.requests.post", side_effect=requests.Timeout)
    def test_keycloak_timeout_still_ends_local_session_and_allows_fresh_login(self, post):
        self.login()
        response = self.client.post("/auth/logout", headers={"Origin": self.origin})
        self.assertEqual(response.location, "/?logout=local")
        self.assertFalse(self.client.get("/auth/session").json["authenticated"])
        login = self.client.get("/auth/login?prompt=login")
        self.assertEqual(parse_qs(urlparse(login.location).query)["prompt"], ["login"])
        self.assertEqual(post.call_count, 1)

    @patch("oidc.requests.post")
    def test_in_flight_report_cannot_restore_logged_out_session(self, post):
        post.return_value.status_code = 204
        old_id = self.login()
        session = self.store.take(old_id)
        self.assertIsNotNone(session)
        self.client.post("/auth/logout", headers={"Origin": self.origin})
        self.assertIsNone(self.store.save(session, taken_id=old_id))
        post.assert_called_once()

    def test_requires_an_authenticated_session_and_same_origin(self):
        self.assertEqual(self.client.post("/api/reports", headers={"Origin": self.origin}).status_code, 401)
        self.login()
        self.assertEqual(self.client.post("/api/reports", headers={"Origin": "https://other.test"}).status_code, 403)
        self.get_report.assert_not_called()

    def test_user_id_from_query_or_body_never_reaches_service(self):
        self.login()
        for options in ({"query_string": {"owner_id": "pilot-b"}}, {"json": {"sub": "pilot-b"}}):
            response = self.client.post("/api/reports", headers={"Origin": self.origin}, **options)
            self.assertEqual(response.status_code, 400)
        self.get_report.assert_not_called()

    def test_uses_session_token_even_if_browser_sends_another_identity(self):
        self.login()
        response = self.client.post(
            "/api/reports?start=2025-01-15&end=2025-01-16",
            headers={"Origin": self.origin, "Authorization": "Bearer browser-token",
                     "X-User-Id": "pilot-b"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(response.headers["X-Report-Cache"], "HIT")
        self.assertEqual(response.json["url"], self.origin + "/cdn/reports/test")
        self.get_report.assert_called_once_with(
            "http://reports-api:8000/reports", params=[("start", "2025-01-15"), ("end", "2025-01-16")],
            headers={"Authorization": "Bearer server-token"}, timeout=10, allow_redirects=False,
        )

    def test_cdn_authorization_uses_current_session_and_fails_closed(self):
        path = "/internal/report-access"
        headers = {"X-Report-URI": "/cdn/reports/test"}
        self.assertEqual(self.client.get(path, headers=headers).status_code, 401)
        sid = self.login()
        self.get_report.return_value.status_code = 204
        self.get_report.return_value.headers = {"X-Object-URI": "/bionicpro/reports/test?private"}
        result = self.client.get(path, headers={**headers, "Authorization": "Bearer other"})
        self.assertEqual(result.status_code, 204)
        self.assertEqual(self.get_report.call_args.kwargs["headers"],
                         {**headers, "Authorization": "Bearer server-token"})
        self.get_report.return_value.status_code = 403
        self.assertEqual(self.client.get(path, headers=headers).status_code, 403)
        self.store.revoke(sid)
        self.assertEqual(self.client.get(path, headers=headers).status_code, 401)
