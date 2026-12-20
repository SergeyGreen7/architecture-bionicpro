"""Install the exported browser flow on an existing local Keycloak realm."""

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
    if not api("GET", "/authentication/required-actions/CONFIGURE_TOTP")["enabled"]:
        raise RuntimeError("Enable Configure OTP under Authentication → Required actions first")

    def steps(alias):
        entries = api("GET", f"/authentication/flows/{alias}/executions")
        return [entry for entry in entries if entry["level"] == 0]

    def name(entry):
        return entry.get("providerId") or entry["displayName"]

    def populate(alias):
        path = f"/authentication/flows/{alias}/executions"
        desired = flows[alias]["authenticationExecutions"]
        for spec in desired:
            key = spec.get("flowAlias") or spec["authenticator"]
            step = next((e for e in steps(alias) if name(e) == key), None)
            if step is None and current != target:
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
            if step["requirement"] != spec["requirement"] and current != target:
                api("PUT", path, {**step, "requirement": spec["requirement"]})
            if "flowAlias" in spec:
                populate(key)

        actual = [(name(e), e["requirement"]) for e in steps(alias)]
        expected = [(s.get("flowAlias") or s["authenticator"], s["requirement"]) for s in desired]
        if actual != expected:
            raise RuntimeError(f"Unexpected execution order or requirements in {alias}")

    if not any(f["alias"] == target for f in api("GET", "/authentication/flows")):
        flow = flows[target]
        api("POST", "/authentication/flows", {
            k: flow[k] for k in ("alias", "description", "providerId", "topLevel", "builtIn")
        })
    # Build and verify the whole flow before replacing the browser binding.
    populate(target)
    if current != target:
        api("PUT", "", {"browserFlow": target})
    if api("GET")["browserFlow"] != target:
        raise RuntimeError("Keycloak did not confirm the browser flow binding")
    print(f"{config['realm']}: {target} verified")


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
