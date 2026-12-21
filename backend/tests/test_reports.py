import json
import os
import time
import unittest
from datetime import UTC, date, datetime, timedelta
from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlsplit

import jwt
import requests
from botocore.exceptions import ClientError
from cryptography.hazmat.primitives.asymmetric import rsa

from reports import create_app


class ReportsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        env = {
            "PUBLIC_ORIGIN": "https://app.example.test",
            "REPORTS_S3_SECRET": "fake-secret",
            "KEYCLOAK_PUBLIC_URL": "https://sso.example.test",
            "CLICKHOUSE_URL": "http://clickhouse:8123",
            "CLICKHOUSE_USER": "reports_reader",
            "CLICKHOUSE_PASSWORD": "fake",
        }
        self.objects = {}
        self.revisions = {
            (end - timedelta(days=i)).isoformat(): f"published-{i}"
            for end in (date(2025, 2, 1), datetime.now(UTC).date())
            for i in range(1, 31)
        }
        with patch.dict(os.environ, env), patch("reports.jwt.PyJWKClient") as jwks, \
                patch("report_storage.boto3.client") as s3:
            self.s3 = s3.return_value
            self.s3.get_object.side_effect = lambda **kw: {
                "Body": BytesIO(json.dumps(self.revisions).encode())
            }
            self.s3.head_object.side_effect = self.head
            self.s3.put_object.side_effect = self.put
            self.s3.generate_presigned_url.return_value = "http://minio:9000/bionicpro/reports/test?sig=private"
            self.keys = jwks.return_value
            self.keys.get_signing_key_from_jwt.return_value.key = self.key.public_key()
            self.client = create_app().test_client()
        http = patch("reports.requests.post")
        self.addCleanup(http.stop)
        self.query = http.start()
        self.query.return_value.status_code = 200
        self.query.return_value.json.return_value = {"data": []}

    def head(self, Bucket, Key):
        if Key not in self.objects:
            raise ClientError({"Error": {"Code": "404"}}, "HeadObject")

    def put(self, Bucket, Key, Body, **metadata):
        self.assertEqual(Bucket, "bionicpro")
        self.assertEqual(metadata["ContentType"], "application/json")
        self.assertIn("attachment", metadata["ContentDisposition"])
        self.objects[Key] = json.loads(Body)

    def stored(self, response):
        url = urlsplit(response.json["url"])
        self.assertEqual(url.netloc, "app.example.test")
        self.assertTrue(url.path.startswith("/cdn/reports/v2/"))
        self.assertFalse(url.query)
        return self.objects[url.path.removeprefix("/cdn/")]

    def get(self, query="", *, download=None, **changes):
        now = int(time.time())
        claims = {
            "sub": "pilot-a", "aud": ["reports-api", "account"], "typ": "Bearer",
            "iss": "https://sso.example.test/realms/reports-realm",
            "iat": now, "exp": now + 120,
            "realm_access": {"roles": ["prothetic_user"]},
        }
        claims.update(changes)
        token = jwt.encode(claims, self.key, algorithm="RS256")
        headers = {"Authorization": "Bearer " + token}
        if download is not None:
            headers["X-Report-URI"] = urlsplit(download).path
            return self.client.get("/reports/authorize", headers=headers)
        return self.client.get("/reports" + query, headers=headers)

    def test_reads_only_the_requested_period_for_the_token_subject(self):
        rows = [{"report_date": "2025-01-15", "prosthesis_id": "P-01",
                 "movement_count": 1, "error_count": 1}]
        for owner in ("pilot-a", "pilot-b"):
            self.query.return_value.json.return_value = {"data": [dict(rows[0], owner_id=owner)]}
            result = self.get("?start=2025-01-15&end=2025-01-16", sub=owner)
            self.assertEqual(result.status_code, 200)
            self.assertEqual(self.stored(result)["rows"], rows)
            self.assertEqual(result.headers["Cache-Control"], "no-store")
            self.assertNotIn("rows", result.json)
            self.assertNotIn(owner, result.json["url"])
            call = self.query.call_args.kwargs
            self.assertEqual(call["params"]["param_owner"], owner)
            self.assertEqual(call["params"]["param_start"], "2025-01-15")
            self.assertEqual(call["params"]["param_end"], "2025-01-16")
            self.assertIn("FROM mart.prosthesis_daily_cdc", call["data"])
            self.assertIn("owner_id = {owner:String}", call["data"])
            self.assertNotIn(owner, call["data"])
        self.assertEqual(len(self.objects), 2)

    def test_mixed_owners_or_missing_owner_rejects_the_whole_report(self):
        for bad_row in ({"owner_id": "pilot-b"}, {}):
            with self.subTest(row=bad_row):
                self.query.return_value.json.return_value = {
                    "data": [{"owner_id": "pilot-a"}, {**bad_row, "prosthesis_id": "private-device"}]
                }
                result = self.get()
                self.assertEqual(result.status_code, 503)
                self.assertNotIn(b"private-device", result.data)
                self.assertNotIn("rows", result.json)
        self.s3.put_object.assert_not_called()

    def test_empty_report_and_default_window(self):
        result = self.get("?end=2025-02-01")
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.json["start"], "2025-01-02")
        self.assertEqual(self.stored(result)["rows"], [])

    def test_missing_day_blocks_the_whole_period_and_cached_download_until_published(self):
        query = "?start=2025-01-15&end=2025-01-18"
        url = self.get(query).json["url"]
        del self.revisions["2025-01-16"]
        for result in (self.get(query), self.get(download=url),
                       self.get("?start=2025-01-16&end=2025-01-17")):
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json["code"], "report_not_ready")
            self.assertEqual(result.json["missing_dates"], ["2025-01-16"])
            self.assertNotIn("url", result.json)
        self.s3.head_object.assert_called_once()
        self.query.assert_called_once()
        self.s3.put_object.assert_called_once()
        self.revisions["2025-01-16"] = "backfilled"
        self.assertEqual(self.stored(self.get(query))["rows"], [])

    def test_s3_hit_skips_clickhouse_even_for_empty_ranges(self):
        first = self.get()
        self.query.side_effect = requests.Timeout()
        second = self.get()
        self.assertEqual(first.headers["X-Report-Cache"], "MISS")
        self.assertEqual(second.headers["X-Report-Cache"], "HIT")
        self.assertEqual(first.json["url"], second.json["url"])
        self.query.assert_called_once()
        self.s3.put_object.assert_called_once()

    def test_cdn_checks_identity_and_revision_before_each_download(self):
        query = "?start=2025-01-15&end=2025-01-16"
        url = self.get(query).json["url"]
        allowed = self.get(download=url)
        self.assertEqual(allowed.status_code, 204)
        self.assertEqual(allowed.headers["X-Object-URI"], "/bionicpro/reports/test?sig=private")
        self.assertEqual(self.get(download=url, sub="pilot-b").status_code, 403)
        self.assertEqual(self.get(download=url, realm_access={}).status_code, 403)
        self.assertEqual(self.get(download=url, exp=1).status_code, 401)
        self.assertEqual(self.get(download=url + "/extra").status_code, 403)
        self.revisions["2025-01-16"] = "outside"
        self.assertEqual(self.get(query).json["url"], url)
        self.revisions["2025-01-15"] = None
        self.assertEqual(self.get(download=url).status_code, 503)
        self.assertEqual(self.get(query).status_code, 503)
        self.revisions["2025-01-15"] = "updated"
        self.assertEqual(self.get(download=url).status_code, 403)
        self.assertNotEqual(self.get(query).json["url"], url)
        self.assertEqual(self.query.call_count, 2)

    def test_storage_errors_do_not_trigger_fallback_or_issue_broken_links(self):
        error = ClientError({"Error": {"Code": "AccessDenied"}}, "HeadObject")
        self.s3.head_object.side_effect = error
        self.assertEqual(self.get().status_code, 503)
        self.query.assert_not_called()
        self.s3.head_object.side_effect = self.head
        self.s3.put_object.side_effect = error
        response = self.get()
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("url", response.json)

    def test_rejects_missing_invalid_or_expired_tokens(self):
        self.assertEqual(self.client.get("/reports").status_code, 401)
        for changes in ({"aud": "account"}, {"iss": "https://wrong.example.test"},
                        {"exp": 1}, {"typ": "ID"}, {"sub": ""}):
            with self.subTest(changes=changes):
                self.assertEqual(self.get(**changes).status_code, 401)
        self.keys.get_signing_key_from_jwt.return_value.key = rsa.generate_private_key(
            public_exponent=65537, key_size=2048
        ).public_key()
        self.assertEqual(self.get().status_code, 401)
        self.query.assert_not_called()

    def test_missing_role(self):
        for roles in (["user"], [], "prothetic_user"):
            self.assertEqual(self.get(realm_access={"roles": roles}).status_code, 403)
        self.query.assert_not_called()

    def test_owner_override_and_invalid_dates_are_rejected(self):
        for query in ("?owner_id=pilot-b", "?user_id=pilot-b", "?start=2025-02-30",
                      "?start=20250115", "?start=2025-01-01&start=2025-01-02",
                      "?start=2025-01-02&end=2025-01-02", "?end=2999-01-01",
                      "?start=2020-01-01&end=2025-01-01"):
            with self.subTest(query=query):
                self.assertEqual(self.get(query).status_code, 400)
        self.query.assert_not_called()

    def test_database_errors_do_not_leak_details(self):
        self.query.return_value.status_code = 500
        self.assertEqual(self.get().status_code, 503)
        self.query.side_effect = requests.Timeout("private details")
        result = self.get()
        self.assertEqual(result.status_code, 503)
        self.assertNotIn(b"private details", result.data)

    def test_key_service_unavailable(self):
        self.keys.get_signing_key_from_jwt.side_effect = jwt.PyJWKClientConnectionError("offline")
        self.assertEqual(self.get().status_code, 503)
        self.query.assert_not_called()
