import base64
import hashlib
import secrets
from urllib.parse import urlencode

import jwt
import requests


class TokenRejected(Exception):
    pass


class IdentityUnavailable(Exception):
    pass


class Keycloak:
    def __init__(self, public_realm_url, internal_realm_url, client_id, secret, callback_url):
        self.issuer = public_realm_url
        self.public_endpoint = f"{public_realm_url}/protocol/openid-connect"
        self.internal_endpoint = f"{internal_realm_url}/protocol/openid-connect"
        self.yandex_broker_url = f"{internal_realm_url}/broker/yandex/token"
        self.client_id = client_id
        self.secret = secret
        self.callback_url = callback_url
        self.keys = jwt.PyJWKClient(f"{self.internal_endpoint}/certs", timeout=5)

    def authorization_url(self, login, *, prompt_login=False):
        digest = hashlib.sha256(login.verifier.encode()).digest()
        challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
        parameters = urlencode({
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": self.callback_url,
            "scope": "openid",
            "state": login.state,
            "nonce": login.nonce,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            **({"prompt": "login"} if prompt_login else {}),
        })
        return f"{self.public_endpoint}/auth?{parameters}"

    def exchange(self, code, login):
        tokens = self._request_tokens({
            "grant_type": "authorization_code",
            "code": code,
            "code_verifier": login.verifier,
            "redirect_uri": self.callback_url,
        })
        id_token = tokens.get("id_token")
        if not isinstance(id_token, str):
            raise TokenRejected
        try:
            key = self.keys.get_signing_key_from_jwt(id_token)
            claims = jwt.decode(id_token, key.key, algorithms=["RS256"],
                                issuer=self.issuer, audience=self.client_id,
                                options={"require": ["exp", "iat", "sub", "nonce"]})
        except jwt.PyJWKClientConnectionError as exc:
            raise IdentityUnavailable from exc
        except jwt.PyJWTError as exc:
            raise TokenRejected from exc
        audiences = claims["aud"]
        presenter = claims.get("azp")
        nonce = claims["nonce"]
        if ((isinstance(audiences, list) and len(audiences) > 1 and presenter is None)
                or (presenter is not None and presenter != self.client_id)
                or not isinstance(nonce, str)
                or not secrets.compare_digest(nonce.encode(), login.nonce.encode())):
            raise TokenRejected
        return tokens, claims

    def yandex_token(self, access_token):
        # Identity Brokering API v2 authenticates this client and the user session.
        try:
            response = requests.post(
                self.yandex_broker_url, data={"token": access_token},
                auth=(self.client_id, self.secret), timeout=5, allow_redirects=False,
            )
            if response.status_code != 200:
                raise IdentityUnavailable
            token = response.json().get("access_token")
        except (requests.RequestException, ValueError, AttributeError) as exc:
            raise IdentityUnavailable from exc
        if not isinstance(token, str) or not token:
            raise IdentityUnavailable
        return token

    def logout(self, refresh_token):
        # Keycloak accepts a confidential client's refresh token for server-side logout.
        try:
            response = requests.post(
                f"{self.internal_endpoint}/logout",
                data={"refresh_token": refresh_token},
                auth=(self.client_id, self.secret), timeout=5, allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise IdentityUnavailable from exc
        if response.status_code not in (200, 204):
            raise IdentityUnavailable

    def refresh(self, refresh_token):
        return self._request_tokens({
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        })

    def _request_tokens(self, data):
        try:
            response = requests.post(
                f"{self.internal_endpoint}/token", data=data,
                auth=(self.client_id, self.secret), timeout=5, allow_redirects=False,
            )
            if response.status_code == 400 and response.json().get("error") == "invalid_grant":
                raise TokenRejected
            if response.status_code != 200:
                raise IdentityUnavailable
            token = response.json()
        except (requests.RequestException, ValueError, AttributeError) as exc:
            raise IdentityUnavailable from exc
        if not isinstance(token, dict):
            raise IdentityUnavailable
        return token
