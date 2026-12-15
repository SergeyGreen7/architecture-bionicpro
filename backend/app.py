import os
import secrets
from time import monotonic

import requests
from flask import Flask, Response, jsonify, redirect, request

from oidc import IdentityUnavailable, Keycloak, TokenRejected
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

    @app.after_request
    def secure_response(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/auth/login")
    def login():
        login_id, pending = store.start_login(request.cookies.get(LOGIN_COOKIE))
        response = redirect(keycloak.authorization_url(pending))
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
            tokens = keycloak.exchange(code, pending)
            session = store.from_tokens(tokens, requested_at, monotonic() + SESSION_TTL)
        except TokenRejected:
            return login_failure()
        except (IdentityUnavailable, ValueError):
            return login_failure("Sign-in temporarily unavailable", 503)

        session_id = store.save(session, previous_id=request.cookies.get(SESSION_COOKIE))
        response = redirect("/")
        response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
        set_session_cookie(response, session_id, session.expires_at)
        return response

    @app.get("/auth/session")
    def session_status():
        return jsonify(authenticated=store.has(request.cookies.get(SESSION_COOKIE)))

    @app.post("/api/reports")
    def reports():
        if request.headers.get("Origin") != public_origin:
            return jsonify(error="Invalid request origin"), 403
        session = store.take(request.cookies.get(SESSION_COOKIE))
        if session is None:
            # A request with an old ID must not clear a newer cookie in the browser.
            return jsonify(error="Sign in again"), 401

        if session.access_expires_at <= monotonic():
            try:
                requested_at = monotonic()
                tokens = keycloak.refresh(store.decrypt_refresh(session))
                session = store.from_tokens(tokens, requested_at, session.expires_at)
            except TokenRejected:
                return jsonify(error="Session expired. Sign in again"), 401
            except (IdentityUnavailable, ValueError):
                return jsonify(error="Session could not be refreshed. Sign in again"), 503

        session_id = store.save(session)
        if session_id is None:
            return jsonify(error="Session expired. Sign in again"), 401

        response = fetch_report(reports_url, session.access_token)
        set_session_cookie(response, session_id, session.expires_at)
        return response

    @app.get("/reports")
    def internal_reports():
        authorization = request.headers.get("Authorization", "")
        if not authorization.startswith("Bearer "):
            return jsonify(error="Missing bearer token"), 401
        try:
            claims = keycloak.validate_access_token(authorization.removeprefix("Bearer ").strip())
        except (TokenRejected, IdentityUnavailable):
            return jsonify(error="Invalid bearer token"), 401

        realm_roles = claims.get("realm_access", {}).get("roles", [])
        if "prothetic_user" not in realm_roles:
            return jsonify(error="You do not have access to this report"), 403

        preferred_username = claims.get("preferred_username", "unknown")
        return jsonify(
            username=preferred_username,
            report="BionicPRO usage report",
            status="available",
        )

    return app


def login_failure(message="Sign-in failed. Return to the application and try again", status=400):
    response = jsonify(error=message)
    response.status_code = status
    response.delete_cookie(LOGIN_COOKIE, **COOKIE_OPTIONS)
    return response


def set_session_cookie(response, session_id, expires_at):
    response.set_cookie(SESSION_COOKIE, session_id,
                        max_age=max(0, int(expires_at - monotonic())), **COOKIE_OPTIONS)


def fetch_report(reports_url, access_token):
    try:
        upstream = requests.get(f"{reports_url}/reports",
                                headers={"Authorization": f"Bearer {access_token}"},
                                timeout=10, allow_redirects=False)
    except requests.RequestException:
        return Response("Report service unavailable", status=502)
    if upstream.status_code in (401, 403, 404):
        # A report API can reject a token for reasons unrelated to this browser session.
        status = 403 if upstream.status_code == 401 else upstream.status_code
        return Response("Report unavailable for this account", status=status)
    if upstream.status_code != 200:
        return Response("Report service unavailable", status=502)
    content_type = upstream.headers.get("Content-Type", "application/octet-stream")
    return Response(upstream.content, content_type=content_type,
                    headers={"Content-Disposition": "attachment"})
