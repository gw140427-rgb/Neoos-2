import json
import sys
import unittest
from pathlib import Path
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from providers import OpenAICompatibleProvider, ProviderError  # noqa: E402


class FakeResponse:
    def __init__(self, payload):
        self.payload = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self.payload


class ProviderTests(unittest.TestCase):
    def test_posts_chat_request_and_parses_response(self):
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            captured["timeout"] = timeout
            captured["headers"] = dict(request.header_items())
            captured["body"] = json.loads(request.data.decode())
            return FakeResponse({
                "model": "local-model",
                "choices": [{
                    "message": {"role": "assistant", "content": "Hello from YangYang"},
                    "finish_reason": "stop",
                }],
                "usage": {"prompt_tokens": 4, "completion_tokens": 3},
            })

        provider = OpenAICompatibleProvider(
            "http://127.0.0.1:11434/", api_key="test-secret",
            timeout_seconds=4, opener=opener,
        )
        result = provider.chat(
            model="local-model",
            messages=[{"role": "user", "content": "Hello"}],
        )
        self.assertEqual(result.text, "Hello from YangYang")
        self.assertEqual(result.model, "local-model")
        self.assertEqual(result.prompt_tokens, 4)
        self.assertEqual(result.completion_tokens, 3)
        self.assertEqual(captured["url"], "http://127.0.0.1:11434/v1/chat/completions")
        self.assertEqual(captured["timeout"], 4)
        self.assertEqual(captured["headers"]["Authorization"], "Bearer test-secret")
        self.assertEqual(captured["body"]["messages"][0]["content"], "Hello")

    def test_custom_chat_path_supports_provider_specific_endpoint(self):
        captured = {}

        def opener(request, timeout):
            captured["url"] = request.full_url
            return FakeResponse({
                "choices": [{"message": {"role": "assistant", "content": "ok"}}]
            })

        provider = OpenAICompatibleProvider(
            "https://example.test/v1beta/openai",
            chat_path="/chat/completions",
            opener=opener,
        )
        provider.chat(model="test-model", messages=[{"role": "user", "content": "hi"}])
        self.assertEqual(
            captured["url"],
            "https://example.test/v1beta/openai/chat/completions",
        )

    def test_rejects_unsafe_chat_path(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleProvider("https://example.test", chat_path="https://evil.test/path")
        with self.assertRaises(ValueError):
            OpenAICompatibleProvider("https://example.test", chat_path="/../secret")

    def test_rejects_non_http_url(self):
        with self.assertRaises(ValueError):
            OpenAICompatibleProvider("file:///tmp/model")

    def test_rejects_invalid_inputs(self):
        provider = OpenAICompatibleProvider("http://localhost:1234", opener=lambda *a, **k: None)
        with self.assertRaises(ValueError):
            provider.chat(model="", messages=[{"role": "user", "content": "hi"}])
        with self.assertRaises(ValueError):
            provider.chat(model="m", messages=[])

    def test_connection_error_is_sanitized(self):
        def opener(*args, **kwargs):
            raise URLError("contains endpoint details")

        provider = OpenAICompatibleProvider("http://localhost:1234", opener=opener)
        with self.assertRaisesRegex(ProviderError, "provider connection failed: URLError"):
            provider.chat(model="m", messages=[{"role": "user", "content": "hi"}])

    def test_invalid_response_is_rejected(self):
        provider = OpenAICompatibleProvider(
            "http://localhost:1234",
            opener=lambda *a, **k: FakeResponse({"choices": []}),
        )
        with self.assertRaisesRegex(ProviderError, "invalid chat-completion response"):
            provider.chat(model="m", messages=[{"role": "user", "content": "hi"}])


if __name__ == "__main__":
    unittest.main()
