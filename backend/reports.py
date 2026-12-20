"""Read-only reports API. Airflow has already computed the daily totals."""

import os
from datetime import UTC, date, datetime, timedelta

import jwt
import requests
from flask import Flask, jsonify, request


REPORT_SQL = """
    SELECT owner_id, report_date, prosthesis_id, movement_count, error_count
    FROM mart.prosthesis_daily
    WHERE owner_id = {owner:String}
      AND report_date >= {start:Date} AND report_date < {end:Date}
    ORDER BY report_date, prosthesis_id
    FORMAT JSON
"""


def report_period(args):
    if any(key not in {"start", "end"} or len(args.getlist(key)) != 1 for key in args):
        raise ValueError
    today = datetime.now(UTC).date()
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

    @app.get("/reports")
    def reports():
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

        if request.stream.read(1):
            return jsonify(error="Pass only start and end in the query string"), 400
        try:
            start, end = report_period(request.args)
        except (ValueError, OverflowError):
            return jsonify(error="Use only start and end (YYYY-MM-DD), up to 366 completed days"), 400

        try:
            result = requests.post(
                url, auth=auth, data=REPORT_SQL,
                params={"param_owner": owner, "param_start": start, "param_end": end,
                        "output_format_json_quote_64bit_integers": 0, "wait_end_of_query": 1},
                timeout=(2, 5), allow_redirects=False,
            )
            if result.status_code != 200:
                return jsonify(error="Report data unavailable"), 503
            rows = result.json()["data"]
            if not isinstance(rows, list):
                raise ValueError
            # Fail closed if an unexpected result ever crosses the ownership boundary.
            for row in rows:
                if not isinstance(row, dict) or row.pop("owner_id", None) != owner:
                    return jsonify(error="Report data unavailable"), 503
        except (requests.RequestException, KeyError, TypeError, ValueError):
            return jsonify(error="Report data unavailable"), 503

        response = jsonify(report="BionicPRO usage report", start=start, end=end, rows=rows)
        response.headers["Content-Disposition"] = 'attachment; filename="report.json"'
        return response

    return app
