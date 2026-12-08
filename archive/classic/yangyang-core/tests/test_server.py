import json
import sys
import threading
import unittest
from decimal import Decimal
from http.client import HTTPConnection
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from providers import ChatResult  # noqa: E402
from server import build_server  # noqa: E402


class FakeProvider:
    def __init__(self):
        self.calls = 0

    def chat(self, **kwargs):
        self.calls += 1
        return ChatResult(
            text="YangYang test response",
            model=kwargs["model"],
            finish_reason="stop",
            prompt_tokens=5,
            completion_tokens=4,
        )


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.provider = FakeProvider()
        self.server = build_server(provider=self.provider, model="test-model")
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)

    def request(self, method, path, payload=None):
        connection = HTTPConnection(self.host, self.port, timeout=2)
        body = None if payload is None else json.dumps(payload)
        headers = {"Content-Type": "application/json"} if body is not None else {}
        connection.request(method, path, body=body, headers=headers)
        response = connection.getresponse()
        result = response.status, json.loads(response.read().decode("utf-8"))
        connection.close()
        return result

    def test_health_and_models(self):
        status, health = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertTrue(health["ok"])
        status, models = self.request("GET", "/v1/models")
        self.assertEqual(status, 200)
        self.assertEqual(models["data"][0]["id"], "test-model")

    def test_chat_response_uses_configured_model(self):
        status, payload = self.request("POST", "/v1/chat/completions", {
            "model": "test-model",
            "messages": [{"role": "user", "content": "hello"}],
        })
        self.assertEqual(status, 200)
        self.assertEqual(payload["choices"][0]["message"]["content"], "YangYang test response")
        self.assertEqual(payload["usage"]["total_tokens"], 9)
        self.assertEqual(self.provider.calls, 1)

    def test_other_model_is_rejected_without_provider_call(self):
        status, payload = self.request("POST", "/v1/chat/completions", {
            "model": "unconfigured-model",
            "messages": [{"role": "user", "content": "hello"}],
        })
        self.assertEqual(status, 400)
        self.assertEqual(payload["error"], "invalid_request")
        self.assertEqual(self.provider.calls, 0)

    def test_paid_provider_requires_explicit_opt_in(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.server = build_server(
            provider=self.provider,
            model="paid-model",
            is_paid=True,
            allow_paid=False,
            budget_usd=Decimal("2"),
            input_price_per_million=Decimal("1"),
            output_price_per_million=Decimal("1"),
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.host, self.port = self.server.server_address
        status, payload = self.request("POST", "/v1/chat/completions", {
            "model": "paid-model",
            "messages": [{"role": "user", "content": "hello"}],
        })
        self.assertEqual(status, 403)
        self.assertEqual(payload["error"], "paid_model_requires_explicit_opt_in")
        self.assertEqual(self.provider.calls, 0)

    def test_paid_provider_requires_known_prices(self):
        with self.assertRaisesRegex(ValueError, "non-zero"):
            build_server(
                provider=self.provider,
                model="paid-model",
                is_paid=True,
                allow_paid=True,
                budget_usd=Decimal("2"),
            )


if __name__ == "__main__":
    unittest.main()
