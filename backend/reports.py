"""Serve authorized CDN links to reports prepared from Airflow's daily totals."""

import os
import re
from datetime import UTC, date, datetime, timedelta

import jwt
import requests
from botocore.exceptions import BotoCoreError, ClientError
from flask import Flask, Response, g, jsonify, request
from werkzeug.datastructures import MultiDict

from report_storage import ReportNotReady, ReportStorage, owner_prefix


REPORT_SQL = """
    SELECT owner_id, report_date, prosthesis_id, movement_count, error_count
    FROM mart.prosthesis_daily_cdc
    WHERE owner_id = {owner:String}
      AND report_date >= {start:Date} AND report_date < {end:Date}
    ORDER BY report_date, prosthesis_id
    FORMAT JSON
"""


def report_period(args, today):
    if any(key not in {"start", "end"} or len(args.getlist(key)) != 1 for key in args):
        raise ValueError
    end = date.fromisoformat(args["end"]) if "end" in args else today
    start = date.fromisoformat(args["start"]) if "start" in args else end - timedelta(days=30)
    if ("start" in args and args["start"] != start.isoformat()
            or "end" in args and args["end"] != end.isoformat()):
        raise ValueError
    # ClickHouse Date has a finite range and the mart contains completed UTC days.
    if not date(1970, 1, 1) <= start < end <= today or (end - start).days > 366:
        raise ValueError
    return start.isoformat(), end.isoformat()


def create_app():
    app = Flask(__name__)
    realm = "/realms/reports-realm"
    issuer = os.getenv("KEYCLOAK_PUBLIC_URL", "http://localhost:8080").rstrip("/") + realm
    internal = os.getenv("KEYCLOAK_INTERNAL_URL", "http://localhost:8080").rstrip("/") + realm
    storage = ReportStorage()
    public_origin = os.getenv("PUBLIC_ORIGIN", "http://localhost:3000").rstrip("/")
    keys = jwt.PyJWKClient(f"{internal}/protocol/openid-connect/certs", timeout=3)
    url = os.environ["CLICKHOUSE_URL"]
    auth = (os.environ["CLICKHOUSE_USER"], os.environ["CLICKHOUSE_PASSWORD"])

    @app.after_request
    def prevent_caching(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if response.status_code == 401:
            response.headers["WWW-Authenticate"] = "Bearer"
        return response

    @app.before_request
    def authenticate():
        scheme, _, token = request.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return jsonify(error="Missing bearer token"), 401
        try:
            token = token.strip()
            key = keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(
                token, key.key, algorithms=["RS256"], issuer=issuer, audience="reports-api",
                options={"require": ["exp", "iat", "sub"]},
            )
        except jwt.PyJWKClientConnectionError:
            return jsonify(error="Identity service unavailable"), 503
        except jwt.PyJWTError:
            return jsonify(error="Invalid bearer token"), 401

        owner = claims["sub"]
        if claims.get("typ") != "Bearer" or not isinstance(owner, str) or not owner.strip():
            return jsonify(error="Invalid bearer token"), 401
        realm_access = claims.get("realm_access")
        roles = realm_access.get("roles") if isinstance(realm_access, dict) else None
        if not isinstance(roles, list) or "prothetic_user" not in roles:
            return jsonify(error="You do not have access to this report"), 403

        g.owner = owner

    @app.errorhandler(ReportNotReady)
    def not_ready(error):
        return jsonify(error=str(error), code="report_not_ready",
                       missing_dates=error.missing_dates), 503

    @app.errorhandler(BotoCoreError)
    @app.errorhandler(ClientError)
    @app.errorhandler(requests.RequestException)
    @app.errorhandler(ValueError)
    def unavailable(error):
        return jsonify(error="Report data unavailable"), 503

    @app.get("/reports")
    def reports():
        if request.stream.read(1):
            return jsonify(error="Pass only start and end in the query string"), 400
        # Pin the UTC day across the lookup, query and write, even at midnight.
        generated_on = datetime.now(UTC).date()
        try:
            start, end = report_period(request.args, generated_on)
        except (ValueError, OverflowError):
            return jsonify(error="Use only start and end (YYYY-MM-DD), up to 366 completed days"), 400

        key = storage.key(g.owner, generated_on, start, end)

        def generate():
            report = read_report(g.owner, start, end)
            # A partition may have been replaced while ClickHouse was reading.
            if storage.key(g.owner, generated_on, start, end) != key:
                raise ValueError("Report revisions changed during generation")
            return report

        cache = storage.get_or_create(key, generate)
        response = jsonify(url=f"{public_origin}/cdn/{key}", start=start, end=end)
        response.headers["X-Report-Cache"] = cache
        return response

    @app.get("/reports/authorize")
    def authorize():
        # Recheck the JWT, owner and current revision even for a warm CDN entry.
        path = request.headers.get("X-Report-URI", "")
        prefix = "/cdn/" + owner_prefix(g.owner)
        match = re.fullmatch(re.escape(prefix) + r"([0-9-]{10})/([0-9-]{10})/([0-9-]{10})/[a-f0-9]{64}\.json", path)
        if not match:
            return Response(status=403)
        try:
            generated_on = date.fromisoformat(match[1])
            if generated_on > datetime.now(UTC).date():
                return Response(status=403)
            start, end = report_period(MultiDict({"start": match[2], "end": match[3]}), generated_on)
        except (ValueError, OverflowError):
            return Response(status=403)
        key = storage.key(g.owner, generated_on, start, end)
        if path != f"/cdn/{key}":
            return Response(status=403)
        return Response(status=204, headers={"X-Object-URI": storage.origin_uri(key)})

    def read_report(owner, start, end):
        result = requests.post(
            url, auth=auth, data=REPORT_SQL,
            params={"param_owner": owner, "param_start": start, "param_end": end,
                    "output_format_json_quote_64bit_integers": 0, "wait_end_of_query": 1},
            timeout=(2, 5), allow_redirects=False,
        )
        result.raise_for_status()
        payload = result.json()
        rows = payload.get("data") if isinstance(payload, dict) else None
        if result.status_code != 200 or not isinstance(rows, list):
            raise ValueError("Invalid report data")
        for row in rows:
            if not isinstance(row, dict) or row.pop("owner_id", None) != owner:
                raise ValueError("Unexpected report owner")
        return {"report": "BionicPRO usage report", "start": start, "end": end, "rows": rows}

    return app
