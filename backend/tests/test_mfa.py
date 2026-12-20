"""Regression checks for password-only login in the imported reports realm."""

import json
import unittest
from pathlib import Path


class BrowserMfaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[2] / "keycloak" / "realm-export.json"
        cls.realm = json.loads(path.read_text())
        cls.flows = {flow["alias"]: flow for flow in cls.realm["authenticationFlows"]}

    def test_password_login_always_requires_otp(self):
        browser = self.flows[self.realm["browserFlow"]]
        self.assertTrue(browser["topLevel"])
        alternatives = browser["authenticationExecutions"]
        self.assertTrue(all(step["requirement"] == "ALTERNATIVE" for step in alternatives))
        self.assertEqual({s["authenticator"] for s in alternatives if "authenticator" in s},
                         {"auth-cookie", "identity-provider-redirector"})
        forms, = [s for s in alternatives if s.get("authenticatorFlow")]
        steps = self.flows[forms["flowAlias"]]["authenticationExecutions"]
        self.assertEqual(
            [(s["authenticator"], s["requirement"]) for s in sorted(steps, key=lambda s: s["priority"])],
            [("auth-username-password-form", "REQUIRED"), ("auth-otp-form", "REQUIRED")],
        )

    def test_setup_is_enabled_and_the_app_uses_the_realm_browser_flow(self):
        setup = next(a for a in self.realm["requiredActions"] if a["alias"] == "CONFIGURE_TOTP")
        self.assertTrue(setup["enabled"])
        client = next(c for c in self.realm["clients"] if c["clientId"] == "bionicpro-auth")
        self.assertFalse(client["directAccessGrantsEnabled"])
        self.assertNotIn("browser", client.get("authenticationFlowBindingOverrides", {}))
