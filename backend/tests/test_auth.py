import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from app.auth import SESSION_SECONDS, hash_password, token_hash, verify_password
from app.config import Settings
from app.main import create_app

ACCOUNT = {"email": "alex@example.com", "name": "Alex", "password": "a very long test phrase"}
HEADERS = {"X-AndyAI-Request": "1"}
CHAT = {"messages": [{"role": "user", "content": "Hello"}]}


class AuthTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.settings = Settings(database_path=Path(directory) / "accounts.sqlite3", api_key="test-key")
        self.app = self.make_app()
        self.client = self.enterContext(TestClient(self.app, headers=HEADERS))

    def make_app(self, settings=None):
        def unexpected(request):
            self.fail("Unauthorized request reached the AI provider")
        return create_app(settings or self.settings, transport=httpx.MockTransport(unexpected))

    def signup(self, **values):
        response = self.client.post("/api/auth/signup", json=ACCOUNT | values)
        self.assertEqual(response.status_code, 201, response.text)
        return response

    def login(self, **values):
        return self.client.post("/api/auth/login", json={
            "email": ACCOUNT["email"], "password": ACCOUNT["password"]} | values)

    def test_signup_cookie_and_password_storage(self):
        response = self.signup(email=" Alex@EXAMPLE.com ", name=" Alex ")
        user = response.json()["user"]
        self.assertEqual(set(user), {"id", "name", "email"})
        self.assertEqual(user["email"], "alex@example.com")
        self.assertEqual(user["name"], "Alex")
        cookie = response.headers["set-cookie"]
        for value in ("HttpOnly", "SameSite=lax", "Path=/", f"Max-Age={SESSION_SECONDS}"):
            self.assertIn(value, cookie)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(self.client.get("/api/auth/me").json(), {"user": user})
        raw_token = self.client.cookies.get("andyai_session")
        with self.app.state.auth.connect() as db:
            password = db.execute("SELECT password_hash FROM users").fetchone()["password_hash"]
            stored_token = db.execute("SELECT token_hash FROM sessions").fetchone()["token_hash"]
        self.assertNotIn(ACCOUNT["password"], password)
        self.assertTrue(verify_password(ACCOUNT["password"], password))
        self.assertNotEqual(stored_token, raw_token)
        self.assertEqual(stored_token, token_hash(raw_token))
        if not self.settings.database_url:
            self.assertEqual(self.settings.database_path.stat().st_mode & 0o777, 0o600)

    def test_login_errors_and_duplicate_email(self):
        self.signup()
        duplicate = self.client.post("/api/auth/signup", json=ACCOUNT | {"email": "ALEX@example.com"})
        self.assertEqual(duplicate.status_code, 409)
        self.client.post("/api/auth/logout")
        wrong = self.login(password="wrong password")
        unknown = self.login(email="unknown@example.com")
        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(wrong.json(), unknown.json())
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.login().status_code, 200)

    def test_logout_invalidates_token_and_login_rotates_it(self):
        self.signup()
        first = self.client.cookies.get("andyai_session")
        self.assertEqual(self.login().status_code, 200)
        second = self.client.cookies.get("andyai_session")
        self.assertNotEqual(first, second)
        self.assertIsNone(self.app.state.auth.user_for_token(first))
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 204)
        self.assertIsNone(self.app.state.auth.user_for_token(second))
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.assertEqual(self.client.post("/api/auth/logout").status_code, 204)

    def test_expired_and_forged_sessions_cannot_chat(self):
        self.assertEqual(self.client.post("/chat", json=CHAT).status_code, 401)
        self.signup()
        with self.app.state.auth.connect() as db:
            db.execute("UPDATE sessions SET expires_at = 0")
        self.assertEqual(self.client.post("/chat", json=CHAT).status_code, 401)
        self.assertEqual(self.client.get("/api/auth/me").status_code, 401)
        self.client.cookies.clear()
        self.client.cookies.set("andyai_session", "forged-token")
        self.assertEqual(self.client.post("/chat", json=CHAT).status_code, 401)

    def test_cross_site_and_simple_requests_are_rejected(self):
        for route, payload in (("/api/auth/signup", ACCOUNT), ("/api/auth/login", ACCOUNT),
                               ("/api/auth/logout", {}), ("/chat", CHAT)):
            for headers in ({"Origin": "https://attacker.example"}, {"Origin": "null"},
                            {"Sec-Fetch-Site": "cross-site"}, {"X-AndyAI-Request": ""}):
                with self.subTest(route=route, headers=headers):
                    self.assertEqual(self.client.post(route, json=payload, headers=headers).status_code, 403)
        self.assertEqual(self.client.post("/api/auth/signup", json=ACCOUNT, headers={"Origin": "http://testserver"}).status_code, 201)

    def test_other_account_cannot_submit_stale_tab_history(self):
        alex = self.signup().json()["user"]
        self.signup(email="sam@example.com", name="Sam")
        self.assertEqual(self.client.post("/chat", json=CHAT, headers={"X-AndyAI-User": alex["id"]}).status_code, 409)
        me = self.client.get("/api/auth/me").json()["user"]
        self.assertEqual(me["email"], "sam@example.com")
        self.assertNotEqual(me["id"], alex["id"])

    def test_validation_never_echoes_passwords(self):
        bad = [dict(password="short"), dict(password=" " * 12), dict(password="x" * 129),
               dict(name=" "), dict(email="bad@email"), dict(email="a..b@example.com"),
               dict(extra=ACCOUNT["password"])]
        for values in bad:
            with self.subTest(fields=list(values)):
                response = self.client.post("/api/auth/signup", json=ACCOUNT | values)
                self.assertEqual(response.status_code, 422)
                self.assertNotIn(ACCOUNT["password"], response.text)
                self.assertNotIn('"input"', response.text)
        self.assertNotIn(ACCOUNT["password"], self.client.post("/api/auth/signup", content=ACCOUNT["password"]).text)

    def test_accounts_and_sessions_survive_restart(self):
        user = self.signup().json()["user"]
        token = self.client.cookies.get("andyai_session")
        with TestClient(self.make_app(), headers=HEADERS) as restarted:
            restarted.cookies.set("andyai_session", token)
            self.assertEqual(restarted.get("/api/auth/me").json()["user"], user)
            restarted.post("/api/auth/logout")
            self.assertEqual(restarted.post("/api/auth/login", json={
                "email": ACCOUNT["email"], "password": ACCOUNT["password"]}).status_code, 200)

    def test_rate_limits_email_and_ip_buckets(self):
        with patch("app.auth.verify_password", return_value=False):
            for index in range(10):
                self.assertEqual(self.login().status_code, 401)
            response = self.login()
            self.assertEqual(response.status_code, 429)
            self.assertGreater(int(response.headers["retry-after"]), 0)
            for index in range(20):
                self.assertEqual(self.login(email=f"person{index}@example.com").status_code, 401)
            self.assertEqual(self.login(email="new@example.com").status_code, 429)
        with self.app.state.auth.connect() as db:
            db.execute("UPDATE auth_attempts SET expires_at = 0")
        self.assertEqual(self.login().status_code, 401)

    def test_secure_cookie_setting(self):
        with TestClient(self.make_app(replace(self.settings, secure_cookies=True)),
                        base_url="https://testserver", headers=HEADERS) as client:
            response = client.post("/api/auth/signup", json=ACCOUNT)
            self.assertEqual(response.status_code, 201)
            self.assertIn("__Host-andyai_session=", response.headers["set-cookie"])
            self.assertIn("Secure", response.headers["set-cookie"])
            self.assertNotIn("Domain=", response.headers["set-cookie"])
            self.assertEqual(client.get("/api/auth/me").status_code, 200)

    def test_password_hashes_are_salted_and_accept_unicode(self):
        password = "  a long café phrase ☕  "
        first = hash_password(password)
        second = hash_password(password)
        self.assertNotEqual(first, second)
        self.assertTrue(verify_password(password, first))
        self.assertFalse(verify_password(password.strip(), first))
        self.assertFalse(verify_password("wrong", first))
        self.assertFalse(verify_password(password, "invalid hash"))


if __name__ == "__main__":
    unittest.main()
