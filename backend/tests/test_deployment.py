import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import httpx
import psycopg
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import AuthStore
from app.config import Settings
from app.main import create_app


class DeploymentSettingsTests(unittest.TestCase):
    def test_production_requires_durable_database_and_https(self):
        valid = {"environment": "production", "secure_cookies": True,
                 "public_origin": "https://andyai.example.com/",
                 "database_url": "postgresql://test:private-password@db.example.com/andyai?sslmode=require"}
        settings = Settings(**valid)
        self.assertEqual(settings.public_origin, "https://andyai.example.com")
        self.assertNotIn("private-password", repr(settings))
        for changes in ({"secure_cookies": False}, {"database_url": ""},
                        {"public_origin": "http://example.com"}, {"public_origin": ""}):
            with self.subTest(changes=list(changes)), self.assertRaises(ValueError):
                Settings(**(valid | changes))

    def test_rejects_invalid_database_origin_and_limits(self):
        for values in ({"database_url": "sqlite:///tmp/accounts.db"}, {"public_origin": "https://a.com/path"},
                       {"public_origin": "https://user:secret@a.com"}, {"public_origin": "https://a.com?x=1"},
                       {"chat_daily_limit": 0}, {"chat_global_daily_limit": -1}, {"environment": "typo"}):
            with self.subTest(fields=list(values)), self.assertRaises(ValueError):
                Settings(**values)

    def test_render_origin_and_explicit_custom_domain(self):
        env = {"APP_ENV": "production", "AUTH_COOKIE_SECURE": "true",
               "DATABASE_URL": "postgresql://test@db.example.com/andyai",
               "RENDER_EXTERNAL_URL": "https://andyai.onrender.com",
               "CHAT_DAILY_LIMIT": "12", "CHAT_GLOBAL_DAILY_LIMIT": "100"}
        with patch("app.config.load_dotenv"), patch.dict(os.environ, env, clear=True):
            self.assertEqual(Settings.from_env().public_origin, env["RENDER_EXTERNAL_URL"])
            self.assertEqual(Settings.from_env().chat_daily_limit, 12)
            os.environ["PUBLIC_ORIGIN"] = "https://chat.example.com"
            self.assertEqual(Settings.from_env().public_origin, "https://chat.example.com")


class DeploymentTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.settings = Settings(database_path=Path(directory) / "accounts.sqlite3", api_key="test-only")

    def test_proxy_origin_and_trusted_host(self):
        settings = replace(self.settings, public_origin="https://andyai.example.com", secure_cookies=True)
        with TestClient(create_app(settings), base_url="http://andyai.example.com") as client:
            self.assertEqual(client.get("/health").status_code, 200)
            self.assertEqual(client.get("/health", headers={"Host": "attacker.example"}).status_code, 400)
            # The proxy receives HTTPS but forwards HTTP to Python. The configured origin wins.
            response = client.post("/api/auth/signup", headers={
                "Origin": "https://andyai.example.com", "X-AndyAI-Request": "1"}, json={
                    "name": "Test", "email": "test@example.com", "password": "a long test passphrase"})
            self.assertEqual(response.status_code, 201, response.text)
            self.assertIn("Secure", response.headers["set-cookie"])
            self.assertEqual(client.post("/api/auth/logout", headers={
                "Origin": "https://other.example", "X-AndyAI-Request": "1"}).status_code, 403)

    def test_daily_quota_blocks_provider_and_failed_attempts_count(self):
        calls = []
        def provider(request):
            calls.append(request)
            return httpx.Response(503)
        app = create_app(replace(self.settings, chat_daily_limit=1), transport=httpx.MockTransport(provider))
        with TestClient(app, headers={"X-AndyAI-Request": "1"}) as client:
            client.post("/api/auth/signup", json={"name": "Test", "email": "test@example.com", "password": "a long test passphrase"})
            payload = {"messages": [{"role": "user", "content": "Hello"}]}
            self.assertEqual(client.post("/chat", json=payload).status_code, 200)
            response = client.post("/chat", json=payload)
            self.assertEqual(response.status_code, 429)
            self.assertIn("daily chat limit", response.json()["detail"])
            self.assertEqual(len(calls), 1)

    def test_limits_are_atomic_persist_and_expire(self):
        store = AuthStore(self.settings.database_path, self.settings.database_url)
        store.initialize()
        def reserve(index):
            try:
                store.reserve_chat(f"user{index}", 30, 3)
                return True
            except HTTPException as error:
                self.assertEqual(error.status_code, 429)
                return False
        with ThreadPoolExecutor(max_workers=8) as pool:
            self.assertEqual(sum(pool.map(reserve, range(12))), 3)
        restarted = AuthStore(self.settings.database_path, self.settings.database_url)
        with self.assertRaises(HTTPException):
            restarted.reserve_chat("another-user", 30, 3)
        with patch("app.auth.time.time", return_value=4000000000):
            restarted.reserve_chat("new-day-user", 30, 3)
            with restarted.connect() as db:
                row = db.execute("SELECT attempts FROM chat_limits WHERE bucket = 'global-day'").fetchone()
                self.assertEqual(row["attempts"], 1)

    def test_minute_quota_and_user_isolation(self):
        store = AuthStore(self.settings.database_path, self.settings.database_url)
        store.initialize()
        for _ in range(5):
            store.reserve_chat("user-a", 30, 250)
        with self.assertRaises(HTTPException) as failure:
            store.reserve_chat("user-a", 30, 250)
        self.assertIn("minute", failure.exception.detail)
        store.reserve_chat("user-b", 30, 250)

    def test_database_error_response_does_not_expose_credentials(self):
        app = create_app(self.settings)
        with TestClient(app) as client, patch.object(app.state.auth, "user_for_token", side_effect=psycopg.OperationalError("private database password")):
            response = client.get("/api/auth/me")
            self.assertEqual(response.status_code, 503)
            self.assertNotIn("private database password", response.text)
            self.assertEqual(response.headers["cache-control"], "no-store")


if __name__ == "__main__":
    unittest.main()
