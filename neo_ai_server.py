"""NeoOS AI chat backend. A thin proxy in front of any OpenAI-compatible API.

The browser only ever sees this server: the upstream address and key stay in
the deployment environment. One code path covers every provider that speaks
``POST {AI_BASE_URL}/chat/completions``:

  * OpenRouter   AI_BASE_URL=https://openrouter.ai/api/v1
  * Groq         AI_BASE_URL=https://api.groq.com/openai/v1
  * Gemini       AI_BASE_URL=https://generativelanguage.googleapis.com/v1beta/openai
  * Ollama       AI_BASE_URL=http://127.0.0.1:11434/v1   (no key needed)

Environment:
  AI_BASE_URL   upstream base URL, without a trailing ``/chat/completions``
                (default: the local Ollama OpenAI-compatible endpoint)
  AI_API_KEY    bearer key for the upstream (empty for a local Ollama)
  AI_MODEL      upstream model name (default ``neo-2``)
  AI_MODELS     optional JSON object mapping a page model id to an upstream
                model, e.g. '{"neo-2.0":"gemini-2.5-pro","neo-1":"..."}'
  AI_FALLBACKS  optional JSON list of {"base_url","model","api_key"} tried in
                order when the upstream is rate-limited or down
  AI_TIMEOUT    upstream timeout in seconds (default 50)
  AI_MAX_TOKENS / AI_TEMPERATURE  optional sampling settings
  AI_REASONING_EFFORT  optional "low"|"medium"|"high" (Gemini 3/4, gpt-oss)
  NEO_RATE_LIMIT / NEO_RATE_WINDOW  per-IP cap (default 40 requests / 600 s)
  NEO_HOST / NEO_PORT  listen address (NEO_PORT, then PORT, then 8091)
"""

import collections
import json
import os
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

# Model ids offered by the /ai page. Order is what /health reports.
PICKER_MODELS = ("neo-2.0", "neo-2.0-mini", "neo-1-plus", "neo-1")
DEFAULT_MODEL = "neo-2.0"

# A local Ollama exposes the OpenAI-compatible API here, so the same client
# works with or without an external provider.
DEFAULT_BASE_URL = "http://127.0.0.1:11434/v1"
DEFAULT_UPSTREAM_MODEL = "neo-2"
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "0.0.0.0", "host.docker.internal"}

MAX_MESSAGES = 12


def _env(name, default=""):
    return (os.environ.get(name) or default).strip()


def _int(name, default):
    try:
        return int(_env(name) or default)
    except ValueError:
        return default


def _float(name):
    try:
        return float(_env(name)) if _env(name) else None
    except ValueError:
        return None


AI_BASE_URL = _env("AI_BASE_URL") or DEFAULT_BASE_URL
UPSTREAM_API_KEY = _env("AI_API_KEY")
UPSTREAM_MODEL = _env("AI_MODEL") or DEFAULT_UPSTREAM_MODEL
TIMEOUT = _int("AI_TIMEOUT", 50)
MAX_TOKENS = min(_int("AI_MAX_TOKENS", 256) or 256, 256)
LAMBDA_BASE_URL = _env("AI_LAMBDA_URL") or "https://ronlqjumlohbiku5rb3sluxmqm0bnyht.lambda-url.ap-southeast-2.on.aws/v1"
TEMPERATURE = _float("AI_TEMPERATURE")
REASONING_EFFORT = _env("AI_REASONING_EFFORT")
RATE_LIMIT = _int("NEO_RATE_LIMIT", 40)
RATE_WINDOW = _int("NEO_RATE_WINDOW", 600)


def _clean_base_url(raw, default=DEFAULT_BASE_URL):
    """A base URL without its trailing slash, or ``default`` when unusable."""
    value = (raw or "").strip()
    if not value.startswith(("http://", "https://")):
        return default
    return value.rstrip("/")


def _is_local(base_url):
    try:
        host = (urlparse(base_url).hostname or "").lower()
    except ValueError:
        return False
    return host in LOCAL_HOSTS


def _load_models(raw, upstream_model):
    """Page model id -> upstream model. Every id is servable by default."""
    models = {model_id: upstream_model for model_id in PICKER_MODELS}
    if not raw:
        return models
    try:
        overrides = json.loads(raw)
    except ValueError:
        return models
    if not isinstance(overrides, dict):
        return models
    for key, value in overrides.items():
        if isinstance(key, str) and isinstance(value, str) and value.strip():
            models[key.strip()] = value.strip()
    return models


def _load_fallbacks(raw, models, default_id):
    """Upstreams tried after the primary one is rate-limited or unreachable."""
    fallbacks = []
    if not raw:
        return fallbacks
    try:
        items = json.loads(raw)
    except ValueError:
        return fallbacks
    if not isinstance(items, list):
        return fallbacks
    for item in items:
        if not isinstance(item, dict):
            continue
        raw_base = str(item.get("base_url") or "").strip()
        if not raw_base.startswith(("http://", "https://")):
            continue
        base_url = _clean_base_url(raw_base, "")
        model = str(item.get("model") or "").strip() or models.get(default_id, "")
        if not base_url or not model:
            continue
        fallbacks.append(
            {
                "base_url": base_url,
                "model": model,
                "api_key": str(item.get("api_key") or "").strip(),
            }
        )
    return fallbacks


AI_BASE_URL = _clean_base_url(AI_BASE_URL)
MODELS = _load_models(_env("AI_MODELS"), UPSTREAM_MODEL)
FALLBACKS = _load_fallbacks(_env("AI_FALLBACKS"), MODELS, DEFAULT_MODEL)
CONFIGURED = bool(UPSTREAM_API_KEY) or _is_local(AI_BASE_URL)

_busy = threading.Lock()
_rate_lock = threading.Lock()
_rate_hits = collections.defaultdict(collections.deque)


class UpstreamError(Exception):
    """An upstream answered with something the page cannot use."""

    def __init__(self, code, status=None):
        super().__init__(code)
        self.code = code
        self.status = status


def rate_limited(ip):
    now = time.monotonic()
    with _rate_lock:
        hits = _rate_hits[ip]
        while hits and now - hits[0] > RATE_WINDOW:
            hits.popleft()
        if len(hits) >= RATE_LIMIT:
            return True
        hits.append(now)
        if len(_rate_hits) > 1000:
            for key in [key for key, value in _rate_hits.items() if not value]:
                del _rate_hits[key]
        return False


def valid_messages(raw):
    if not isinstance(raw, list) or not raw or len(raw) > MAX_MESSAGES:
        return None
    result = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant", "system") or not isinstance(content, str):
            return None
        if not content.strip():
            return None
        result.append({"role": role, "content": content[:4000]})
    return result


def providers(model_id):
    """Lambda first for Neo-1 Plus, then Ollama primary and fallbacks."""
    primary = {
        "base_url": AI_BASE_URL,
        "model": MODELS.get(model_id, UPSTREAM_MODEL),
        "api_key": UPSTREAM_API_KEY,
        "backend": "ollama" if _is_local(AI_BASE_URL) else "upstream",
    }
    ordered = []
    if model_id == "neo-1-plus" and LAMBDA_BASE_URL.startswith(("http://", "https://")):
        ordered.append({
            "base_url": LAMBDA_BASE_URL.rstrip("/"),
            "model": "neo-1-plus",
            "api_key": "",
            "backend": "lambda",
        })
    ordered.append(primary)
    ordered.extend({**item, "backend": "fallback"} for item in FALLBACKS)
    return ordered


def _payload(model, messages):
    body = {"model": model, "messages": messages, "stream": False}
    if TEMPERATURE is not None:
        body["temperature"] = TEMPERATURE
    body["max_tokens"] = min(MAX_TOKENS or 256, 256)
    if REASONING_EFFORT:
        body["reasoning_effort"] = REASONING_EFFORT
    return body


def reply_text(body):
    """choices[0].message.content -> plain text, reasoning tags removed."""
    choices = body.get("choices") if isinstance(body, dict) else None
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    text = message.get("content") if isinstance(message, dict) else ""
    if isinstance(text, list):
        text = "".join(
            part.get("text", "") for part in text if isinstance(part, dict)
        )
    if not isinstance(text, str):
        return ""
    # Reasoning models that inline their chain of thought end it with a tag.
    if "</think" in text:
        text = text.rsplit("</think", 1)[1]
        text = text.split(">", 1)[1] if ">" in text else text
    return text.strip()


def ask(provider, messages):
    """One upstream call with the given provider entry."""
    request = Request(
        provider["base_url"] + "/chat/completions",
        data=json.dumps(_payload(provider["model"], messages)).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            **(
                {"Authorization": "Bearer " + provider["api_key"]}
                if provider["api_key"]
                else {}
            ),
        },
    )
    with urlopen(request, timeout=TIMEOUT) as response:
        body = json.loads(response.read().decode("utf-8"))
    return reply_text(body)


def generate_with_backend(model_id, messages):
    """Ask every configured upstream in order and return the first real answer.

    Raises UpstreamError when no upstream produced usable text; KeyError for an
    unknown page model id, like the old Ollama-only version did.
    """
    if model_id not in MODELS:
        raise KeyError(model_id)
    if not CONFIGURED:
        raise UpstreamError("ai_not_configured")

    last = UpstreamError("backend_error")
    for provider in providers(model_id):
        try:
            text = ask(provider, messages)
        except HTTPError as exc:
            last = UpstreamError(_http_code(exc.code), exc.code)
            if provider.get("backend") == "lambda" or exc.code in (429, 500, 502, 503, 504):
                continue
            raise last
        except (URLError, TimeoutError, OSError):
            last = UpstreamError("backend_unreachable")
            continue
        except (ValueError, KeyError, TypeError):
            last = UpstreamError("bad_upstream_response")
            continue
        if text:
            return text, provider.get("backend", "upstream")
        last = UpstreamError("empty_reply")
    raise last


def generate(model_id, messages):
    return generate_with_backend(model_id, messages)[0]


def _http_code(status):
    if status == 429:
        return "upstream_rate_limited"
    if status in (401, 403):
        return "upstream_auth_error"
    if status == 404:
        return "model_unavailable"
    return "backend_error"


def response_for(error):
    """UpstreamError -> (HTTP status, JSON body) for the browser."""
    if error.code == "ai_not_configured":
        return 503, {"error": "ai_not_configured"}
    if error.code == "model_unavailable":
        return 503, {"error": "model_unavailable"}
    if error.code == "upstream_rate_limited":
        return 429, {"error": "rate_limited"}
    if error.code == "upstream_auth_error":
        return 502, {"error": "upstream_auth_error"}
    if error.code == "backend_unreachable":
        return 502, {"error": "backend_unreachable"}
    return 502, {"error": error.code}


class Handler(BaseHTTPRequestHandler):
    server_version = "NeoAI/3.0"

    def log_message(self, fmt, *args):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Authorization")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Cache-Control", "no-store")

    def _json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._cors()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.end_headers()

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/health":
            self._json(
                200,
                {
                    "ok": CONFIGURED,
                    "models": list(MODELS),
                    "model": DEFAULT_MODEL,
                    "upstream": urlparse(AI_BASE_URL).netloc or AI_BASE_URL,
                    "upstream_model": MODELS.get(DEFAULT_MODEL, UPSTREAM_MODEL),
                    "fallbacks": len(FALLBACKS),
                },
            )
        elif path == "/":
            self._json(200, {"ok": True, "name": "NeoOS AI"})
        else:
            self._json(404, {"error": "not_found"})

    def do_POST(self):
        if urlparse(self.path).path != "/chat":
            self._json(404, {"error": "not_found"})
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length <= 0 or length > 100000:
                self._json(400, {"error": "bad_request"})
                return
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            self._json(400, {"error": "bad_request"})
            return
        model = data.get("model", DEFAULT_MODEL)
        if model not in MODELS:
            self._json(400, {"error": "unknown_model"})
            return
        messages = valid_messages(data.get("messages"))
        if messages is None:
            self._json(400, {"error": "bad_messages"})
            return
        if rate_limited(self.client_address[0]):
            self._json(429, {"error": "rate_limited"})
            return
        if not _busy.acquire(blocking=False):
            self._json(429, {"error": "busy"})
            return
        started = time.monotonic()
        try:
            reply, backend = generate_with_backend(model, messages)
            self._json(
                200,
                {
                    "reply": reply,
                    "model": model,
                    "backend": backend,
                    "max_tokens": min(MAX_TOKENS or 256, 256),
                    "upstream_model": MODELS.get(model, UPSTREAM_MODEL),
                    "elapsed": round(time.monotonic() - started, 2),
                },
            )
        except UpstreamError as exc:
            status, body = response_for(exc)
            self._json(status, body)
        except KeyError:
            self._json(400, {"error": "unknown_model"})
        finally:
            _busy.release()


def main():
    host = _env("NEO_HOST") or _env("HOST") or "0.0.0.0"
    port = int(_env("NEO_PORT") or _env("PORT") or "8091")
    server = ThreadingHTTPServer((host, port), Handler)
    print(
        "Neo AI backend on %s:%d (upstream: %s, models: %s%s)"
        % (
            host,
            port,
            AI_BASE_URL,
            ", ".join("%s->%s" % (key, value) for key, value in MODELS.items()),
            "" if CONFIGURED else " · AI_API_KEY missing",
        ),
        flush=True,
    )
    server.serve_forever()


if __name__ == "__main__":
    main()
