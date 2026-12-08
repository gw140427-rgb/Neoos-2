"""OpenAI-compatible chat adapter for local and remote model endpoints.

Uses only the Python standard library. No endpoint is contacted until chat()
is explicitly called. Callers must enforce paid-model budget policy before
using remote paid endpoints. Never log API keys or full request headers.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class ProviderError(RuntimeError):
    """A provider request failed or returned an invalid response."""


@dataclass(frozen=True)
class ChatResult:
    text: str
    model: str
    finish_reason: str | None = None
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


class OpenAICompatibleProvider:
    """Minimal adapter for /v1/chat/completions-compatible APIs.

    Examples of compatible servers may include local inference servers, but
    compatibility depends on the server's configured API and model availability.
    """

    def __init__(
        self,
        base_url: str,
        *,
        api_key: str | None = None,
        timeout_seconds: float = 30,
        opener: Callable[..., Any] | None = None,
        chat_path: str = "/v1/chat/completions",
    ) -> None:
        if not base_url.startswith(("http://", "https://")):
            raise ValueError("base_url must use http:// or https://")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if not chat_path.startswith("/") or "://" in chat_path or ".." in chat_path:
            raise ValueError("chat_path must be an absolute API path, not a URL")
        self.base_url = base_url.rstrip("/")
        self.chat_path = chat_path
        self.api_key = api_key
        self.timeout_seconds = timeout_seconds
        self._opener = opener or urlopen

    def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        temperature: float = 0.2,
        max_tokens: int = 512,
    ) -> ChatResult:
        if not model.strip():
            raise ValueError("model must not be empty")
        if not messages:
            raise ValueError("messages must not be empty")
        if not 0 <= temperature <= 2:
            raise ValueError("temperature must be between 0 and 2")
        if max_tokens < 1:
            raise ValueError("max_tokens must be positive")
        for message in messages:
            if not isinstance(message, dict) or not message.get("role") or not isinstance(message.get("content"), str):
                raise ValueError("each message needs a role and string content")

        body = json.dumps({
            "model": model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(
            f"{self.base_url}{self.chat_path}",
            data=body,
            headers=headers,
            method="POST",
        )
        try:
            with self._opener(request, timeout=self.timeout_seconds) as response:
                raw = response.read()
        except HTTPError as exc:
            # Do not expose response body or request headers; either may contain secrets.
            raise ProviderError(f"provider returned HTTP {exc.code}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise ProviderError(f"provider connection failed: {type(exc).__name__}") from None

        try:
            payload = json.loads(raw.decode("utf-8"))
            choice = payload["choices"][0]
            content = choice["message"]["content"]
            if not isinstance(content, str):
                raise ValueError("content is not text")
            usage = payload.get("usage") or {}
            prompt_tokens = usage.get("prompt_tokens")
            completion_tokens = usage.get("completion_tokens")
            if prompt_tokens is not None and not isinstance(prompt_tokens, int):
                prompt_tokens = None
            if completion_tokens is not None and not isinstance(completion_tokens, int):
                completion_tokens = None
            return ChatResult(
                text=content,
                model=str(payload.get("model") or model),
                finish_reason=choice.get("finish_reason"),
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
            )
        except (UnicodeDecodeError, json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError):
            raise ProviderError("provider returned an invalid chat-completion response") from None
