"""Tests for the OpenAI-compatible Neo AI chat backend."""

import http.client
import importlib.util
import json
import re
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError, URLError

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("neo_ai_server", ROOT / "neo_ai_server.py")
neo_ai = importlib.util.module_from_spec(spec)
spec.loader.exec_module(neo_ai)


class FakeResponse:
    """What urlopen returns for an OpenAI-compatible response."""

    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.body).encode("utf-8")


def completion(text):
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


class ModelConfigTests(unittest.TestCase):
    def test_every_picker_model_has_a_backend(self):
        html = (ROOT / "docs/ai/index.html").read_text(encoding="utf-8")
        for model in re.findall(r'data-model="([^"]+)"', html):
            self.assertIn(model, neo_ai.MODELS)
            self.assertTrue(neo_ai.MODELS[model])

    def test_default_model_is_available(self):
        self.assertIn(neo_ai.DEFAULT_MODEL, neo_ai.MODELS)

    def test_every_page_model_resolves_to_an_upstream_model(self):
        for model_id in neo_ai.PICKER_MODELS:
            self.assertEqual(neo_ai.MODELS[model_id], neo_ai.UPSTREAM_MODEL)

    def test_ai_models_json_overrides_a_single_page_model(self):
        models = neo_ai._load_models('{"neo-1": "gemini-2.5-flash-lite"}', "gemini-2.5-flash")
        self.assertEqual(models["neo-1"], "gemini-2.5-flash-lite")
        self.assertEqual(models["neo-2.0"], "gemini-2.5-flash")

    def test_broken_ai_models_json_falls_back_to_the_single_upstream_model(self):
        for raw in ("{not json", "[]", '{"neo-1": 3}', ""):
            models = neo_ai._load_models(raw, "groq-model")
            self.assertEqual(set(models), set(neo_ai.PICKER_MODELS), raw)

    def test_base_url_normalization(self):
        self.assertEqual(neo_ai._clean_base_url("https://api.groq.com/openai/v1/"), "https://api.groq.com/openai/v1")
        for bad in ("", "api.groq.com", "ftp://x"):
            self.assertEqual(neo_ai._clean_base_url(bad), neo_ai.DEFAULT_BASE_URL)

    def test_local_upstream_needs_no_key(self):
        self.assertTrue(neo_ai._is_local("http://127.0.0.1:11434/v1"))
        self.assertTrue(neo_ai._is_local("http://localhost:11434/v1"))
        self.assertFalse(neo_ai._is_local("https://api.groq.com/openai/v1"))


class SecretHygieneTests(unittest.TestCase):
    def test_the_page_never_receives_the_upstream_key(self):
        # The key exists only in the server process; the old client-key test
        # is now "no key with this browser-facing name".
        self.assertFalse(hasattr(neo_ai, "API_KEY"))
        with mock.patch.object(neo_ai, "UPSTREAM_API_KEY", "sk-secret-value") as _:
            with mock.patch.object(neo_ai, "CONFIGURED", True):
                body = json.dumps(_health())
        self.assertNotIn("sk-secret-value", body)


class RateLimitTests(unittest.TestCase):
    def test_requests_are_capped_per_ip(self):
        original = neo_ai.RATE_LIMIT
        neo_ai.RATE_LIMIT = 2
        neo_ai._rate_hits.clear()
        try:
            self.assertFalse(neo_ai.rate_limited("127.0.0.1"))
            self.assertFalse(neo_ai.rate_limited("127.0.0.1"))
            self.assertTrue(neo_ai.rate_limited("127.0.0.1"))
            self.assertFalse(neo_ai.rate_limited("127.0.0.2"))
        finally:
            neo_ai.RATE_LIMIT = original
            neo_ai._rate_hits.clear()


class MessageTests(unittest.TestCase):
    def test_valid_messages_are_normalized(self):
        raw = [
            {"role": "user", "content": " 안녕 "},
            {"role": "assistant", "content": "안녕하세요"},
        ]
        self.assertEqual(neo_ai.valid_messages(raw), raw)

    def test_bad_messages_are_rejected(self):
        for raw in (None, [], "hello", [{"role": "robot", "content": "x"}], [{"role": "user", "content": ""}]):
            self.assertIsNone(neo_ai.valid_messages(raw))

    def test_message_count_is_capped(self):
        raw = [{"role": "user", "content": "x"}] * (neo_ai.MAX_MESSAGES + 1)
        self.assertIsNone(neo_ai.valid_messages(raw))


class GenerateTests(unittest.TestCase):
    def setUp(self):
        self.models = mock.patch.object(neo_ai, "MODELS", {"neo-2.0": "m-2", "neo-1-plus": "m-1p", "neo-1": "m-1"})
        self.base = mock.patch.object(neo_ai, "AI_BASE_URL", "https://api.groq.com/openai/v1")
        self.key = mock.patch.object(neo_ai, "UPSTREAM_API_KEY", "sk-test")
        self.configured = mock.patch.object(neo_ai, "CONFIGURED", True)
        self.fallbacks = mock.patch.object(neo_ai, "FALLBACKS", [])
        for patch in (self.models, self.base, self.key, self.configured, self.fallbacks):
            patch.start()

    def tearDown(self):
        for patch in (self.models, self.base, self.key, self.configured, self.fallbacks):
            patch.stop()

    def test_request_uses_the_mapped_model_and_returns_the_reply(self):
        with mock.patch.object(neo_ai, "urlopen", return_value=FakeResponse(completion("서울입니다."))) as call:
            reply = neo_ai.generate("neo-1", [{"role": "user", "content": "수도?"}])
        self.assertEqual(reply, "서울입니다.")
        request = call.call_args[0][0]
        self.assertEqual(request.full_url, "https://api.groq.com/openai/v1/chat/completions")
        payload = json.loads(request.data)
        self.assertEqual(payload["model"], "m-1")
        self.assertFalse(payload["stream"])
        self.assertEqual(request.get_header("Authorization"), "Bearer sk-test")

    def test_local_upstream_sends_no_authorization_header(self):
        with mock.patch.object(neo_ai, "UPSTREAM_API_KEY", ""):
            with mock.patch.object(neo_ai, "urlopen", return_value=FakeResponse(completion("ok"))) as call:
                neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        self.assertIsNone(call.call_args[0][0].get_header("Authorization"))

    def test_unknown_page_model_is_a_key_error(self):
        with self.assertRaises(KeyError):
            neo_ai.generate("neo-9", [{"role": "user", "content": "수도?"}])

    def test_missing_key_for_a_remote_upstream_says_not_configured(self):
        with mock.patch.object(neo_ai, "CONFIGURED", False):
            with self.assertRaises(neo_ai.UpstreamError) as caught:
                neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        self.assertEqual(neo_ai.response_for(caught.exception), (503, {"error": "ai_not_configured"}))

    def test_upstream_rate_limit_is_reported_as_429(self):
        error = HTTPError("u", 429, "too many", {}, None)
        with mock.patch.object(neo_ai, "urlopen", side_effect=error):
            with self.assertRaises(neo_ai.UpstreamError) as caught:
                neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        self.assertEqual(neo_ai.response_for(caught.exception), (429, {"error": "rate_limited"}))

    def test_missing_upstream_model_is_a_503(self):
        error = HTTPError("u", 404, "no model", {}, None)
        with mock.patch.object(neo_ai, "urlopen", side_effect=error):
            with self.assertRaises(neo_ai.UpstreamError) as caught:
                neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        self.assertEqual(neo_ai.response_for(caught.exception), (503, {"error": "model_unavailable"}))

    def test_a_bad_key_never_reaches_the_page(self):
        error = HTTPError("u", 401, "bad key", {}, None)
        with mock.patch.object(neo_ai, "urlopen", side_effect=error):
            with self.assertRaises(neo_ai.UpstreamError) as caught:
                neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        status, body = neo_ai.response_for(caught.exception)
        self.assertEqual((status, body), (502, {"error": "upstream_auth_error"}))
        self.assertNotIn("sk-test", json.dumps(body))

    def test_unreachable_upstream_is_a_502(self):
        with mock.patch.object(neo_ai, "urlopen", side_effect=URLError("no route")):
            with self.assertRaises(neo_ai.UpstreamError) as caught:
                neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        self.assertEqual(neo_ai.response_for(caught.exception), (502, {"error": "backend_unreachable"}))

    def test_a_fallback_upstream_answers_when_the_primary_is_limited(self):
        fallbacks = [{"base_url": "https://openrouter.ai/api/v1", "model": "free/model", "api_key": "or-key"}]
        calls = []

        def respond(request, timeout=None):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise HTTPError(request.full_url, 429, "slow down", {}, None)
            return FakeResponse(completion("대체 응답"))

        with mock.patch.object(neo_ai, "FALLBACKS", fallbacks):
            with mock.patch.object(neo_ai, "urlopen", side_effect=respond):
                reply = neo_ai.generate("neo-2.0", [{"role": "user", "content": "hi"}])
        self.assertEqual(reply, "대체 응답")
        self.assertEqual(calls, [
            "https://api.groq.com/openai/v1/chat/completions",
            "https://openrouter.ai/api/v1/chat/completions",
        ])

    def test_fallbacks_are_parsed_and_bad_entries_dropped(self):
        raw = json.dumps([
            {"base_url": "https://openrouter.ai/api/v1", "model": "free/model"},
            {"base_url": "not-a-url", "model": "x"},
            {"base_url": "https://api.groq.com/openai/v1"},
            "nope",
        ])
        self.assertEqual(
            neo_ai._load_fallbacks(raw, {"neo-2.0": "m-2"}, "neo-2.0"),
            [
                {"base_url": "https://openrouter.ai/api/v1", "model": "free/model", "api_key": ""},
                {"base_url": "https://api.groq.com/openai/v1", "model": "m-2", "api_key": ""},
            ],
        )
        self.assertEqual(neo_ai._load_fallbacks("broken", {}, "neo-2.0"), [])

    def test_reasoning_text_before_the_closing_tag_is_dropped(self):
        body = completion("생각...\n</think" + ">최종 답")
        self.assertEqual(neo_ai.reply_text(body), "최종 답")

    def test_a_reply_without_choices_is_empty(self):
        for body in ({}, {"choices": []}, {"choices": [{}]}, {"choices": "x"}):
            self.assertEqual(neo_ai.reply_text(body), "")


def _health():
    """Call the handler's /health path in-process and return the parsed body."""
    captured = {}

    class Recorder(neo_ai.Handler):
        def __init__(self):
            pass

        def send_response(self, status, message=None):
            captured["status"] = status

        def send_header(self, key, value):
            captured.setdefault("headers", {})[key] = value

        def end_headers(self):
            pass

        def _cors(self):
            pass

        def _json(self, status, payload):
            captured["status"] = status
            captured["body"] = payload

    handler = Recorder()
    handler.path = "/health"
    handler.do_GET()
    return captured["body"]


class HandlerTests(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), neo_ai.Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        neo_ai._rate_hits.clear()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        neo_ai._rate_hits.clear()

    def request(self, method="GET", path="/health", body=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        payload = json.dumps(body) if body is not None else None
        connection.request(method, path, body=payload, headers={"Content-Type": "application/json"})
        response = connection.getresponse()
        raw = response.read().decode("utf-8")
        connection.close()
        return response.status, json.loads(raw or "{}")

    def test_health_reports_the_upstream_without_any_secret(self):
        status, body = self.request()
        self.assertEqual(status, 200)
        self.assertIn("ok", body)
        self.assertEqual(body["models"], list(neo_ai.MODELS))
        self.assertNotIn(neo_ai.UPSTREAM_API_KEY or "no-key", json.dumps(body))

    def test_unknown_model_is_400(self):
        status, body = self.request("POST", "/chat", {"model": "neo-9", "messages": [{"role": "user", "content": "hi"}]})
        self.assertEqual((status, body["error"]), (400, "unknown_model"))

    def test_bad_messages_are_400(self):
        status, body = self.request("POST", "/chat", {"model": neo_ai.DEFAULT_MODEL, "messages": []})
        self.assertEqual((status, body["error"]), (400, "bad_messages"))

    def test_chat_returns_the_reply_and_the_upstream_model(self):
        with mock.patch.object(neo_ai, "generate_with_backend", return_value=("안녕", "lambda")):
            status, body = self.request(
                "POST", "/chat", {"model": neo_ai.DEFAULT_MODEL, "messages": [{"role": "user", "content": "hi"}]}
            )
        self.assertEqual(status, 200)
        self.assertEqual(body["reply"], "안녕")
        self.assertEqual(body["model"], neo_ai.DEFAULT_MODEL)
        self.assertIn("upstream_model", body)

    def test_upstream_errors_keep_their_page_codes(self):
        cases = [
            (neo_ai.UpstreamError("ai_not_configured"), 503),
            (neo_ai.UpstreamError("upstream_rate_limited"), 429),
            (neo_ai.UpstreamError("backend_unreachable"), 502),
        ]
        for error, expected in cases:
            with mock.patch.object(neo_ai, "generate_with_backend", side_effect=error):
                status, _ = self.request(
                    "POST", "/chat", {"model": neo_ai.DEFAULT_MODEL, "messages": [{"role": "user", "content": "hi"}]}
                )
            self.assertEqual(status, expected, error.code)

    def test_busy_lock_answers_429_busy(self):
        with mock.patch.object(neo_ai, "_busy", threading.Lock()):
            neo_ai._busy.acquire()
            try:
                status, body = self.request(
                    "POST", "/chat", {"model": neo_ai.DEFAULT_MODEL, "messages": [{"role": "user", "content": "hi"}]}
                )
            finally:
                neo_ai._busy.release()
        self.assertEqual((status, body["error"]), (429, "busy"))


if __name__ == "__main__":
    unittest.main()
