"""Loopback-only HTTP bridge for the experimental YangYang AI Core.

This is a narrow chat bridge, not a shell or general-purpose proxy. It binds to
127.0.0.1 only, exposes no CORS headers, and only forwards to one configured
OpenAI-compatible provider/model. Paid use requires two explicit opt-ins.
"""
from __future__ import annotations

import json
import os
from decimal import Decimal, InvalidOperation
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from providers import OpenAICompatibleProvider, ProviderError
from yangyang_core import BudgetExceededError, UsageLedger

MAX_BODY_BYTES = 1_048_576
MAX_OUTPUT_TOKENS = 4096


def _decimal_env(name: str, default: str) -> Decimal:
    try:
        value = Decimal(os.environ.get(name, default))
    except InvalidOperation:
        raise ValueError(f"{name} must be a decimal number") from None
    if value < 0:
        raise ValueError(f"{name} must be non-negative")
    return value


def build_server(
    *,
    provider: Any,
    model: str,
    is_paid: bool = False,
    allow_paid: bool = False,
    budget_usd: Decimal = Decimal("0"),
    input_price_per_million: Decimal = Decimal("0"),
    output_price_per_million: Decimal = Decimal("0"),
) -> ThreadingHTTPServer:
    """Build a testable server bound exclusively to IPv4 loopback."""
    if not model.strip():
        raise ValueError("a configured model name is required")
    if is_paid and (input_price_per_million <= 0 or output_price_per_million <= 0):
        raise ValueError("paid models require non-zero input and output token prices")
    ledger = UsageLedger(budget_usd)

    class Handler(BaseHTTPRequestHandler):
        server_version = "YangYangCore/0.1"
        sys_version = ""

        def log_message(self, format: str, *args: object) -> None:
            # Avoid logging request bodies, which may contain private prompts.
            return

        def _json(self, status: int, payload: dict[str, object]) -> None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            if self.path == "/health":
                self._json(200, {"ok": True, "service": "yangyang-core-bridge", "model_configured": True})
            elif self.path == "/v1/models":
                self._json(200, {"object": "list", "data": [{"id": model, "object": "model", "owned_by": "configured-provider"}]})
            else:
                self._json(404, {"error": "not_found"})

        def do_POST(self) -> None:
            if self.path != "/v1/chat/completions":
                self._json(404, {"error": "not_found"})
                return
            if is_paid and not allow_paid:
                self._json(403, {"error": "paid_model_requires_explicit_opt_in"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._json(400, {"error": "invalid_content_length"})
                return
            if length <= 0 or length > MAX_BODY_BYTES:
                self._json(413 if length > MAX_BODY_BYTES else 400, {"error": "invalid_body_size"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
                requested_model = payload.get("model", model)
                messages = payload.get("messages")
                temperature = payload.get("temperature", 0.2)
                max_tokens = payload.get("max_tokens", 512)
                if requested_model != model:
                    raise ValueError("only the configured model is available")
                if not isinstance(messages, list) or not messages or len(messages) > 100:
                    raise ValueError("messages must be a non-empty list of at most 100 items")
                if not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
                    raise ValueError("temperature must be between 0 and 2")
                if not isinstance(max_tokens, int) or isinstance(max_tokens, bool) or not 1 <= max_tokens <= MAX_OUTPUT_TOKENS:
                    raise ValueError("max_tokens must be between 1 and 4096")
                for message in messages:
                    if not isinstance(message, dict) or not isinstance(message.get("role"), str) or not isinstance(message.get("content"), str):
                        raise ValueError("each message needs a role and string content")
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError, ValueError) as exc:
                self._json(400, {"error": "invalid_request", "detail": str(exc)})
                return

            # Conservative rough token estimate used only for preflight. Provider
            # billing may differ; this bridge cannot guarantee an external hard cap.
            prompt_chars = sum(len(item["content"]) for item in messages)
            estimated_input_tokens = max(1, (prompt_chars + 2) // 3)
            estimated_cost = (
                input_price_per_million * Decimal(estimated_input_tokens)
                + output_price_per_million * Decimal(max_tokens)
            ) / Decimal(1_000_000)
            try:
                ledger.authorize(
                    estimated_cost,
                    is_free_tier=not is_paid,
                    allow_paid=allow_paid,
                )
                result = provider.chat(
                    model=model,
                    messages=messages,
                    temperature=float(temperature),
                    max_tokens=max_tokens,
                )
            except PermissionError:
                self._json(403, {"error": "paid_model_requires_explicit_opt_in"})
                return
            except BudgetExceededError:
                self._json(402, {"error": "configured_budget_would_be_exceeded"})
                return
            except (ProviderError, OSError) as exc:
                self._json(502, {"error": "provider_unavailable", "detail": str(exc)})
                return

            input_tokens = result.prompt_tokens if result.prompt_tokens is not None else estimated_input_tokens
            output_tokens = result.completion_tokens if result.completion_tokens is not None else max_tokens
            actual_cost = (
                input_price_per_million * Decimal(input_tokens)
                + output_price_per_million * Decimal(output_tokens)
            ) / Decimal(1_000_000)
            if is_paid:
                ledger.record(actual_cost, is_free_tier=False)
            self._json(200, {
                "id": "yangyang-local-bridge",
                "object": "chat.completion",
                "model": result.model,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": result.text}, "finish_reason": result.finish_reason}],
                "usage": {
                    "prompt_tokens": input_tokens,
                    "completion_tokens": output_tokens,
                    "total_tokens": input_tokens + output_tokens,
                },
            })

    return ThreadingHTTPServer(("127.0.0.1", 0), Handler)


def main() -> None:
    model = os.environ.get("YANGYANG_MODEL", "").strip()
    if not model:
        raise SystemExit("Set YANGYANG_MODEL to a model already available on your provider.")
    is_paid = os.environ.get("YANGYANG_PROVIDER_PAID", "0") == "1"
    allow_paid = os.environ.get("YANGYANG_ALLOW_PAID", "0") == "1"
    budget = _decimal_env("YANGYANG_BUDGET_USD", "0")
    input_price = _decimal_env("YANGYANG_INPUT_USD_PER_MILLION", "0")
    output_price = _decimal_env("YANGYANG_OUTPUT_USD_PER_MILLION", "0")
    if is_paid and (input_price <= 0 or output_price <= 0):
        raise SystemExit("Paid providers require explicit non-zero input/output prices.")
    provider = OpenAICompatibleProvider(
        os.environ.get("YANGYANG_PROVIDER_URL", "http://127.0.0.1:11434"),
        api_key=os.environ.get("YANGYANG_API_KEY") or None,
        timeout_seconds=float(os.environ.get("YANGYANG_TIMEOUT_SECONDS", "60")),
    )
    server = build_server(
        provider=provider,
        model=model,
        is_paid=is_paid,
        allow_paid=allow_paid,
        budget_usd=budget,
        input_price_per_million=input_price,
        output_price_per_million=output_price,
    )
    print("YangYang Core bridge listening on http://127.0.0.1:%d" % server.server_port)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
