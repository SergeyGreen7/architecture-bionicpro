"""Upgrade password and Yandex sign-in on an existing local Keycloak realm."""

import json
import os
from getpass import getpass
from pathlib import Path

import requests


def install(session, server, config):
    realm = f"{server}/admin/realms/{config['realm']}"
    target = config["browserFlow"]
    flows = {f["alias"]: f for f in config["authenticationFlows"]}

    def api(method, path="", data=None):
        response = session.request(method, realm + path, json=data, timeout=10,
                                   allow_redirects=False)
        response.raise_for_status()
        if response.is_redirect:
            raise RuntimeError("Unexpected Keycloak redirect")
        return response.json() if response.content else None

    current = api("GET")["browserFlow"]
    if current not in ("browser", target):
        raise RuntimeError(f"Existing custom browser flow {current!r} needs manual review")
    broker = next(p for p in config["identityProviders"] if p["alias"] == "yandex")
    post_login = broker["postBrokerLoginFlowAlias"]
    idp_path = "/identity-provider/instances/yandex"
    idp = api("GET", idp_path)
    if idp.get("postBrokerLoginFlowAlias") not in (None, "", post_login):
        raise RuntimeError("Existing custom Yandex post-login flow needs manual review")
    setup_path = "/authentication/required-actions/CONFIGURE_TOTP"
    setup = api("GET", setup_path)
    if not setup["enabled"] or not setup["defaultAction"]:
        api("PUT", setup_path, {**setup, "enabled": True, "defaultAction": True})

    def steps(alias):
        entries = api("GET", f"/authentication/flows/{alias}/executions")
        return [entry for entry in entries if entry["level"] == 0]

    def name(entry):
        return entry.get("providerId") or entry["displayName"]

    def populate(alias, *, active):
        path = f"/authentication/flows/{alias}/executions"
        desired = flows[alias]["authenticationExecutions"]
        for spec in desired:
            key = spec.get("flowAlias") or spec["authenticator"]
            step = next((e for e in steps(alias) if name(e) == key), None)
            if step is None and not active:
                if "flowAlias" in spec:
                    child = flows[key]
                    api("POST", path + "/flow", {
                        "alias": key, "type": child["providerId"],
                        "description": child["description"], "priority": spec["priority"],
                    })
                else:
                    api("POST", path + "/execution",
                        {"provider": key, "priority": spec["priority"]})
                step = next(e for e in steps(alias) if name(e) == key)
            if step is None:
                raise RuntimeError(f"Missing step in active flow {alias}: {key}")
            if step["requirement"] != spec["requirement"] and not active:
                api("PUT", path, {**step, "requirement": spec["requirement"]})
            if "flowAlias" in spec:
                populate(key, active=active)

        actual = [(name(e), e["requirement"]) for e in steps(alias)]
        expected = [(s.get("flowAlias") or s["authenticator"], s["requirement"]) for s in desired]
        if actual != expected:
            raise RuntimeError(f"Unexpected execution order or requirements in {alias}")

    existing = {f["alias"] for f in api("GET", "/authentication/flows")}
    for alias, bound in ((target, current), (post_login, idp.get("postBrokerLoginFlowAlias"))):
        if alias not in existing:
            flow = flows[alias]
            api("POST", "/authentication/flows", {
                k: flow[k] for k in ("alias", "description", "providerId", "topLevel", "builtIn")
            })
        populate(alias, active=alias == bound)

    # Keep the existing OAuth credentials and any additional scopes.
    scopes = idp["config"].get("defaultScope", "").split()
    scope = " ".join(dict.fromkeys([*scopes, "login:email", "login:info"]))
    claims = {k: broker["config"][k] for k in ("givenNameClaim", "familyNameClaim")}
    updated = {**idp, "postBrokerLoginFlowAlias": post_login,
               "config": {**idp["config"], "defaultScope": scope, **claims}}
    if idp != updated:
        api("PUT", idp_path, updated)
    actual = api("GET", idp_path)
    if (actual.get("postBrokerLoginFlowAlias") != post_login
            or actual["config"]["defaultScope"] != scope
            or any(actual["config"].get(k) != v for k, v in claims.items())):
        raise RuntimeError("Keycloak did not confirm Yandex sign-in settings")

    if current != target:
        api("PUT", "", {"browserFlow": target})
    if api("GET")["browserFlow"] != target:
        raise RuntimeError("Keycloak did not confirm the browser flow binding")

    # Default actions do not cover existing local, LDAP or brokered accounts.
    first = 0
    while users := api("GET", f"/users?first={first}&max=100"):
        for user in users:
            actions = user.get("requiredActions", [])
            if user.get("serviceAccountClientId") or user.get("totp") or "CONFIGURE_TOTP" in actions:
                continue
            path = "/users/" + user["id"]
            api("PUT", path, {"requiredActions": [*actions, "CONFIGURE_TOTP"]})
            if "CONFIGURE_TOTP" not in api("GET", path)["requiredActions"]:
                raise RuntimeError(f"Keycloak did not confirm OTP setup for {user['username']}")
        first += len(users)
    print(f"{config['realm']}: {target}, {post_login} and OTP enrollment verified")


def main():
    config = json.loads(Path(__file__).with_name("realm-export.json").read_text())
    server = "http://localhost:8080"
    oidc = server + "/realms/master/protocol/openid-connect"
    username = os.environ.get("KC_BOOTSTRAP_ADMIN_USERNAME", "admin")
    password = os.environ.get("KC_BOOTSTRAP_ADMIN_PASSWORD") or getpass("Keycloak admin password: ")
    with requests.Session() as session:
        session.trust_env = False
        response = session.post(oidc + "/token", data={
            "client_id": "admin-cli", "grant_type": "password",
            "username": username, "password": password,
        }, timeout=10, allow_redirects=False)
        response.raise_for_status()
        tokens = response.json()
        session.headers["Authorization"] = "Bearer " + tokens["access_token"]
        try:
            install(session, server, config)
        finally:
            session.post(oidc + "/logout", data={
                "client_id": "admin-cli", "refresh_token": tokens["refresh_token"],
            }, timeout=10, allow_redirects=False)


if __name__ == "__main__":
    main()
