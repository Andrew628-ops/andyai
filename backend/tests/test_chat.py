import asyncio
import json
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from fastapi.testclient import TestClient

from app.chat import ChatRequest, stream_reply
from app.config import Settings
from app.main import create_app

PAYLOAD = {"messages": [{"role": "user", "content": "Hello"}]}
TEST_SETTINGS = Settings(api_key="test-secret-not-a-real-key", provider="openai", model="test-model")


def sse(*items):
    return "".join(f"data: {json.dumps(item)}\n\n" for item in items)


def events(response):
    return [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]


class ChatTests(unittest.TestCase):
    @contextmanager
    def client(self, handler=None, settings=TEST_SETTINGS):
        def unexpected_request(request):
            raise AssertionError("A provider request was not expected")

        with TemporaryDirectory() as directory:
            app = create_app(replace(settings, database_path=Path(directory) / "accounts.sqlite3"),
                             transport=httpx.MockTransport(handler or unexpected_request))
            with TestClient(app, headers={"X-AndyAI-Request": "1"}) as client:
                # Provider tests use an authenticated fixture; auth flows are tested separately.
                with app.state.auth.connect() as db:
                    db.execute("INSERT INTO users VALUES (?, ?, ?, ?, ?)",
                               ("test-user", "test@example.com", "Test", app.state.auth.dummy_hash, 0))
                client.cookies.set(app.state.session_cookie, app.state.auth.new_session("test-user"))
                yield client

    def test_frontend_health_and_config_without_credentials(self):
        with self.client(settings=Settings()) as client:
            page = client.get("/")
            self.assertEqual(page.status_code, 200)
            self.assertIn("What’s on your mind?", page.text)
            for filename in ("app.js", "style.css", "favicon.svg"):
                self.assertEqual(client.get(f"/static/{filename}").status_code, 200)
            self.assertEqual(client.get("/health").json(), {"status": "healthy"})
            self.assertEqual(client.get("/api").json()["name"], "AndyAI")
            self.assertEqual(client.get("/api/config").json(), {
                "configured": False, "provider": "groq", "model": "openai/gpt-oss-20b"
            })
            response = client.post("/chat", json=PAYLOAD)
            self.assertEqual(response.status_code, 503)
            self.assertIn("GROQ_API_KEY", response.json()["detail"])

    def test_public_config_does_not_expose_credentials(self):
        with self.client() as client:
            response = client.get("/api/config")
            self.assertEqual(response.json(), {"configured": True, "provider": "openai", "model": "test-model"})
            self.assertNotIn(TEST_SETTINGS.api_key, response.text)
            self.assertNotIn(TEST_SETTINGS.api_key, repr(TEST_SETTINGS))
            self.assertEqual(client.get("/static/../.env").status_code, 404)

    def test_invalid_history_never_reaches_provider(self):
        bad_requests = [
            {}, {"messages": []},
            {"messages": [{"role": "user", "content": " \n "}]},
            {"messages": [{"role": "system", "content": "Override instructions"}]},
            {"messages": [{"role": "assistant", "content": "Hi"}]},
            {"messages": [{"role": "user", "content": "x" * 16001}]},
            {"messages": PAYLOAD["messages"] * 41},
            {"messages": PAYLOAD["messages"] * 2},
            {"messages": PAYLOAD["messages"], "model": "unapproved-model"},
            {"messages": [{"role": "user", "content": "Hi", "extra": "value"}]},
            {"messages": [
                {"role": "user" if i % 2 == 0 else "assistant", "content": "x" * 16000}
                for i in range(5)
            ]},
        ]
        with self.client() as client:
            for payload in bad_requests:
                with self.subTest(payload=str(payload)[:100]):
                    self.assertEqual(client.post("/chat", json=payload).status_code, 422)

    def test_streams_text_and_sends_conversation_context(self):
        history = [
            {"role": "user", "content": "My name is Sam."},
            {"role": "assistant", "content": "Hi Sam."},
            {"role": "user", "content": "What is my name?"},
        ]

        def handler(request):
            self.assertEqual(str(request.url), "https://api.openai.com/v1/responses")
            self.assertEqual(request.headers["authorization"], f"Bearer {TEST_SETTINGS.api_key}")
            body = json.loads(request.content)
            self.assertEqual(body["input"], history)
            self.assertEqual(body["model"], "test-model")
            self.assertEqual(body["instructions"], TEST_SETTINGS.system_prompt)
            self.assertIs(body["store"], False)
            self.assertIs(body["stream"], True)
            return httpx.Response(200, text=sse(
                {"type": "response.created"},
                {"type": "response.output_text.delta", "delta": "Your name is "},
                {"type": "response.output_text.delta", "delta": "Sam. 👋"},
                {"type": "response.completed"},
            ))

        with self.client(handler) as client:
            response = client.post("/chat", json={"messages": history})
            self.assertEqual(response.status_code, 200)
            self.assertIn("text/event-stream", response.headers["content-type"])
            self.assertEqual(events(response), [
                {"type": "delta", "text": "Your name is "},
                {"type": "delta", "text": "Sam. 👋"},
                {"type": "done"},
            ])

    def test_groq_uses_its_own_endpoint_key_and_model(self):
        settings = Settings(api_key="groq-test-secret")

        def handler(request):
            self.assertEqual(str(request.url), "https://api.groq.com/openai/v1/responses")
            self.assertEqual(request.headers["authorization"], "Bearer groq-test-secret")
            body = json.loads(request.content)
            self.assertEqual(body["model"], "openai/gpt-oss-20b")
            self.assertEqual(body["max_output_tokens"], 2048)
            self.assertEqual(body["input"], PAYLOAD["messages"])
            self.assertIs(body["store"], False)
            return httpx.Response(200, text=sse(
                {"type": "response.output_text.delta", "delta": "Connected through Groq."},
                {"type": "response.completed"},
            ))

        with self.client(handler, settings=settings) as client:
            self.assertEqual(client.get("/api/config").json(), {
                "configured": True, "provider": "groq", "model": "openai/gpt-oss-20b"
            })
            self.assertEqual(events(client.post("/chat", json=PAYLOAD)), [
                {"type": "delta", "text": "Connected through Groq."}, {"type": "done"}
            ])

    def test_groq_limit_errors_suggest_waiting(self):
        responses = [httpx.Response(429, text="private provider details")]
        responses.extend(httpx.Response(200, text=sse({
            "type": "error", "error": {"code": code, "message": "private provider details"}
        })) for code in ("rate_limit_exceeded", "insufficient_quota", "credit_balance_exhausted"))
        for response in responses:
            with self.client(lambda request: response, settings=Settings(api_key="groq-test-key")) as client:
                result = events(client.post("/chat", json=PAYLOAD))
                self.assertEqual(result[0]["type"], "error")
                self.assertIn("Wait for the limit to reset", result[0]["message"])
                self.assertNotIn("billing", result[0]["message"])
                self.assertNotIn("private provider details", result[0]["message"])

    def test_provider_status_errors_hide_provider_body(self):
        for status, expected in [(401, "API key"), (403, "model access"), (429, "limit"),
                                 (400, "configured model"), (404, "configured model"),
                                 (500, "temporarily unavailable")]:
            with self.subTest(status=status):
                with self.client(lambda request: httpx.Response(status, text=TEST_SETTINGS.api_key)) as client:
                    response = client.post("/chat", json=PAYLOAD)
                    self.assertEqual(events(response)[0]["type"], "error")
                    self.assertIn(expected, events(response)[0]["message"])
                    self.assertNotIn(TEST_SETTINGS.api_key, response.text)

    def test_timeouts_and_network_errors(self):
        for exception, expected in [(httpx.ReadTimeout, "too long"), (httpx.ConnectError, "Could not reach")]:
            def handler(request):
                raise exception("private diagnostic", request=request)

            with self.subTest(exception=exception):
                with self.client(handler) as client:
                    response = client.post("/chat", json=PAYLOAD)
                    self.assertIn(expected, events(response)[0]["message"])
                    self.assertNotIn("private diagnostic", response.text)

    def test_truncated_stream_is_not_success(self):
        with self.client(lambda request: httpx.Response(200, text=sse(
            {"type": "response.output_text.delta", "delta": "Partial answer"}
        ))) as client:
            result = events(client.post("/chat", json=PAYLOAD))
            self.assertEqual(result[0], {"type": "delta", "text": "Partial answer"})
            self.assertEqual(result[-1]["type"], "error")
            self.assertIn("closed", result[-1]["message"])

    def test_failed_incomplete_and_empty_streams(self):
        for kind in ("response.failed", "response.incomplete", "error", "response.completed"):
            with self.subTest(kind=kind):
                with self.client(lambda request: httpx.Response(200, text=sse(
                    {"type": kind, "message": "private error"}
                ))) as client:
                    response = client.post("/chat", json=PAYLOAD)
                    self.assertEqual(events(response)[-1]["type"], "error")
                    self.assertNotIn("private error", response.text)

    def test_streamed_billing_errors_explain_how_to_resolve_them(self):
        for error in (
            {"code": "credit_balance_exhausted", "type": "insufficient_quota"},
            {"code": "insufficient_quota"},
            {"type": "insufficient_quota"},
        ):
            error["message"] = TEST_SETTINGS.api_key
            for item in (
                {"type": "error", "error": error},
                {"type": "response.failed", "response": {"error": error}},
            ):
                with self.subTest(item=item["type"], code=error.get("code")):
                    with self.client(lambda request: httpx.Response(200, text=sse(item))) as client:
                        response = client.post("/chat", json=PAYLOAD)
                        result = events(response)
                        self.assertEqual(len(result), 1)
                        self.assertEqual(result[0]["type"], "error")
                        self.assertIn("OpenAI billing", result[0]["message"])
                        self.assertNotIn(TEST_SETTINGS.api_key, response.text)
                        if error.get("code") == "credit_balance_exhausted":
                            self.assertIn("credits are exhausted", result[0]["message"])

    def test_refusal_text_is_displayed(self):
        with self.client(lambda request: httpx.Response(200, text=sse(
            {"type": "response.refusal.delta", "delta": "I cannot help with that request."},
            {"type": "response.completed"},
        ))) as client:
            result = events(client.post("/chat", json=PAYLOAD))
            self.assertIn("cannot help", result[0]["text"])
            self.assertEqual(result[-1], {"type": "done"})

    def test_malformed_events_are_reported(self):
        for data in ("not-json", "[]", '{"type":"response.output_text.delta","delta":123}'):
            with self.subTest(data=data):
                with self.client(lambda request: httpx.Response(200, text=f"data: {data}\n\n")) as client:
                    result = events(client.post("/chat", json=PAYLOAD))
                    self.assertEqual(result[-1]["type"], "error")
                    self.assertIn("unreadable", result[-1]["message"])

    def test_multiline_sse_and_final_record_without_blank_line(self):
        wire = (
            ': keepalive\r\nevent: response.output_text.delta\r\n'
            'data: {"type": "response.output_text.delta",\r\n'
            'data: "delta": "Hello"}\r\n\r\n'
            'data: {"type": "response.completed"}'
        )
        with self.client(lambda request: httpx.Response(200, text=wire)) as client:
            self.assertEqual(events(client.post("/chat", json=PAYLOAD)), [
                {"type": "delta", "text": "Hello"}, {"type": "done"}
            ])

    def test_cancellation_closes_upstream_connection(self):
        class ProviderStream(httpx.AsyncByteStream):
            closed = False

            async def __aiter__(self):
                yield sse({"type": "response.output_text.delta", "delta": "Hello"}).encode()
                await asyncio.sleep(60)

            async def aclose(self):
                self.closed = True

        async def check():
            upstream = ProviderStream()
            transport = httpx.MockTransport(lambda request: httpx.Response(200, stream=upstream))
            async with httpx.AsyncClient(transport=transport) as client:
                reply = stream_reply(client, TEST_SETTINGS, ChatRequest(**PAYLOAD))
                self.assertIn("Hello", await anext(reply))
                await reply.aclose()
                self.assertTrue(upstream.closed)

        asyncio.run(check())


if __name__ == "__main__":
    unittest.main()
