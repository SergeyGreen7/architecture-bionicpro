import os
import secrets
import sqlite3
from dataclasses import replace
from time import monotonic

import requests
from flask import Flask, Response, jsonify, redirect, request

from oidc import IdentityUnavailable, Keycloak, TokenRejected
from profiles import ProfileStore, fetch_yandex_profile
from sessions import LOGIN_TTL, SESSION_TTL, SessionStore


LOGIN_COOKIE = "__Host-bionicpro-login"
SESSION_COOKIE = "__Host-bionicpro-session"
COOKIE_OPTIONS = {"secure": True, "httponly": True, "samesite": "Lax", "path": "/"}


def create_app():
    app = Flask(__name__)
    public_origin = os.environ.get("PUBLIC_ORIGIN", "http://localhost:3000").rstrip("/")
    realm_path = "/realms/reports-realm"
    secret = os.environ["BIONICPRO_AUTH_CLIENT_SECRET"]
    if not secret:
        raise ValueError("BIONICPRO_AUTH_CLIENT_SECRET must be set")
    keycloak = Keycloak(
        os.environ.get("KEYCLOAK_PUBLIC_URL", "http://localhost:8080").rstrip("/") + realm_path,
        os.environ.get("KEYCLOAK_INTERNAL_URL", "http://localhost:8080").rstrip("/") + realm_path,
        "bionicpro-auth", secret, f"{public_origin}/auth/callback",
    )
    reports_url = os.environ.get("REPORTS_API_URL", "http://localhost:8000").rstrip("/")
    store = SessionStore()
    profile_store = ProfileStore(
        os.environ.get("PROFILE_DB_PATH", "/app/data/bionicpro-profiles.sqlite3")
    )

    @app.after_request
    def secure_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/auth/login")
    def login():
        login_id, pending = store.start_login(request.cookies.get(LOGIN_COOKIE))
        response = redirect(keycloak.authorization_url(
            pending, prompt_login=request.args.get("prompt") == "login",
        ))
        response.set_cookie(LOGIN_COOKIE, login_id, max_age=LOGIN_TTL, **COOKIE_OPTIONS)
        return response

    @app.get("/auth/callback")
    def callback():
        pending = store.take_login(request.cookies.get(LOGIN_COOKIE))
        state = request.args.get("state", "")
        code = request.args.get("code")
        issuer = request.args.get("iss", keycloak.issuer)
        if (pending is None or not secrets.compare_digest(state.encode(), pending.state.encode())
                or not code or request.args.get("error") or issuer != keycloak.issuer):
            return login_failure()
        try:
            requested_at = monotonic()
            tokens, claims = keycloak.exchange(code, pending)
            consent = "pending" if claims.get("identity_provider") == "yandex" else None
            session = store.from_tokens(tokens, requested_at, monotonic() + SESSION_TTL,
                                        claims["sub"], consent)
        except TokenRejected:
            return login_failure()
        except (IdentityUnavailable, ValueError):
            return login_failure("Sign-in temporarily unavailable", 503)

        store.revoke(request.cookies.get(SESSION_COOKIE))
        session_id = store.save(session)
        response = redirect("/")
        response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
        set_session_cookie(response, session_id, session.expires_at)
        return response

    @app.post("/auth/logout")
    def logout():
        if request.headers.get("Origin") != public_origin:
            return jsonify(error="Invalid request origin"), 403

        store.take_login(request.cookies.get(LOGIN_COOKIE))
        session = store.revoke(request.cookies.get(SESSION_COOKIE))
        # A stale session or an unavailable provider must not prevent local logout.
        destination = "/?logout=local"
        if session is not None:
            try:
                keycloak.logout(store.decrypt_refresh(session))
                destination = "/"
            except IdentityUnavailable:
                app.logger.warning("Keycloak did not confirm logout")
        response = redirect(destination, code=303)
        response.delete_cookie(SESSION_COOKIE, **COOKIE_OPTIONS)
        response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
        return response

    @app.get("/auth/session")
    def session_status():
        session = store.get(request.cookies.get(SESSION_COOKIE))
        return jsonify(authenticated=session is not None,
                       profile_consent=session.profile_consent if session else None)

    @app.get("/auth/profile")
    def profile_status():
        session, error = take_session()
        if error:
            return error
        if session.profile_consent != "accepted":
            return finish_request(session, jsonify(error="Profile access not granted"), 403)
        try:
            profile = profile_store.get(session.subject)
        except sqlite3.Error:
            return finish_request(session, jsonify(error="Profile unavailable"), 503)
        return finish_request(session, jsonify(profile=profile))

    @app.post("/auth/profile/consent")
    def profile_consent():
        decision = request.get_json(silent=True)
        if not isinstance(decision, dict) or type(decision.get("allow")) is not bool:
            return jsonify(error="Choose whether to allow profile access"), 400
        session, error = take_session()
        if error:
            return error
        if session.profile_consent != "pending":
            return finish_request(session, jsonify(error="No pending consent request"), 403)
        if decision["allow"]:
            try:
                token = keycloak.yandex_token(session.access_token)
                profile = fetch_yandex_profile(token)
                profile_store.save(session.subject, profile)
            except (IdentityUnavailable, sqlite3.Error):
                return finish_request(session, jsonify(error="Could not save your Yandex profile"), 502)
        consent = "accepted" if decision["allow"] else "declined"
        return finish_request(replace(session, profile_consent=consent),
                              jsonify(profile_consent=consent))

    @app.post("/api/reports")
    def reports():
        session, error = take_session()
        if error:
            return error
        # The browser can choose dates only. Identity comes from the server session.
        if request.stream.read(1) or set(request.args) - {"start", "end"}:
            return finish_request(session, jsonify(error="Only start and end are allowed"), 400)
        return finish_request(session, fetch_report(reports_url, session.access_token, request.args))

    @app.get("/internal/report-access")
    def report_access():
        # Nginx calls this for every download, including cache hits. Browser
        # sessions take precedence over a caller-supplied Authorization header.
        session_id = request.cookies.get(SESSION_COOKIE)
        if session_id is not None:
            session = store.get(session_id)
            if session is None:
                return Response(status=401)
            authorization = "Bearer " + session.access_token
        else:
            authorization = request.headers.get("Authorization")
            if not authorization:
                return Response(status=401)
        try:
            check = requests.get(
                f"{reports_url}/reports/authorize", timeout=5, allow_redirects=False,
                headers={"Authorization": authorization,
                         "X-Report-URI": request.headers.get("X-Report-URI", "")},
            )
        except requests.RequestException:
            return Response(status=503)
        if check.status_code in (401, 403):
            return Response(status=check.status_code)
        uri = check.headers.get("X-Object-URI", "")
        if check.status_code != 204 or not uri.startswith("/bionicpro/reports/"):
            return Response(status=503)
        return Response(status=204, headers={"X-Object-URI": uri})

    def take_session():
        # Browsers may omit Origin on a same-origin GET. POST always requires it.
        origin = request.headers.get("Origin")
        if (request.method == "POST" or origin is not None) and origin != public_origin:
            return None, (jsonify(error="Invalid request origin"), 403)
        session = store.take(request.cookies.get(SESSION_COOKIE))
        if session is None:
            # A request with an old ID must not clear a newer cookie in the browser.
            return None, (jsonify(error="Sign in again"), 401)
        # Keep valid tokens on profile reads. Reports need time for CDN authorization.
        margin = 15 if request.method == "POST" else 0
        if session.access_expires_at <= monotonic() + margin:
            try:
                requested_at = monotonic()
                tokens = keycloak.refresh(store.decrypt_refresh(session))
                session = store.from_tokens(tokens, requested_at, session.expires_at,
                                            session.subject, session.profile_consent)
            except TokenRejected:
                store.revoke(request.cookies.get(SESSION_COOKIE))
                return None, (jsonify(error="Session expired. Sign in again"), 401)
            except (IdentityUnavailable, ValueError):
                store.revoke(request.cookies.get(SESSION_COOKIE))
                return None, (jsonify(error="Session could not be refreshed. Sign in again"), 503)
        return session, None

    def finish_request(session, response, status=None):
        session_id = store.save(session, taken_id=request.cookies.get(SESSION_COOKIE))
        if session_id is None:
            return jsonify(error="Session expired. Sign in again"), 401
        if status is not None:
            response.status_code = status
        set_session_cookie(response, session_id, session.expires_at)
        return response

    return app


def login_failure(message="Sign-in failed. Return to the application and try again", status=400):
    response = jsonify(error=message)
    response.status_code = status
    response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
    return response


def set_session_cookie(response, session_id, expires_at):
    response.set_cookie(SESSION_COOKIE, session_id,
                        max_age=max(0, int(expires_at - monotonic())), **COOKIE_OPTIONS)


def fetch_report(reports_url, access_token, filters):
    try:
        upstream = requests.get(f"{reports_url}/reports",
                                params=list(filters.items(multi=True)),
                                headers={"Authorization": f"Bearer {access_token}"},
                                timeout=10, allow_redirects=False)
    except requests.RequestException:
        return Response("Report service unavailable", status=502)
    if upstream.status_code == 400:
        return Response("Invalid report parameters", status=400)
    if upstream.status_code == 503:
        try:
            failure = upstream.json()
        except ValueError:
            failure = None
        if isinstance(failure, dict) and failure.get("code") == "report_not_ready":
            return Response(upstream.content, status=503, mimetype="application/json")
    if upstream.status_code in (401, 403, 404):
        # A report API can reject a token for reasons unrelated to this browser session.
        status = 403 if upstream.status_code == 401 else upstream.status_code
        return Response("Report unavailable for this account", status=status)
    if upstream.status_code != 200:
        return Response("Report service unavailable", status=502)
    response = Response(upstream.content, mimetype="application/json")
    if upstream.headers.get("X-Report-Cache") in ("HIT", "MISS"):
        response.headers["X-Report-Cache"] = upstream.headers["X-Report-Cache"]
    return response
