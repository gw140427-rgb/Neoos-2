# YangYang AI Core (experimental)

This folder starts the native Python core for NeoOS PC Edition. It is deliberately separate from the existing browser chat, PC ISO build, Podroid container, and Termux AI Room.

## Implemented foundation

- Model/provider metadata independent of vendor SDKs.
- Explicit free-first model selection; paid models are excluded unless explicitly enabled.
- Cost estimation and a spending guard.
- An OpenAI-compatible chat adapter using Python's standard library.
- A loopback-only HTTP bridge exposing `/health`, `/v1/models`, and `/v1/chat/completions`.
- A native Tk desktop chat app with provider selection, model presets/custom IDs, configurable API base URL, and ephemeral API-key entry.
- Provider presets for Local Ollama, OpenRouter, Google Gemini, Groq, DeepSeek, Qwen/Alibaba Cloud, Z.ai/GLM, Mistral AI, and Hugging Face.
- Automated tests use fake providers; they do not require API keys or contact a real model service.

## Run with a local inference server

Start a local model server that implements `POST /v1/chat/completions`, then configure the model name it actually serves:

```sh
export YANGYANG_PROVIDER_URL=http://127.0.0.1:11434
export YANGYANG_MODEL=YOUR_LOCAL_MODEL_NAME
python3 yangyang-core/server.py
```

The bridge prints a loopback URL and port. The port is selected dynamically for this first experimental version. The server binds to `127.0.0.1` only, does not enable browser CORS, accepts only the configured model, and provides no shell/command endpoint. A local server's model name and API compatibility must be verified separately.

## Remote or paid compatible providers

Set `YANGYANG_PROVIDER_URL` to the provider's compatible API base URL and `YANGYANG_API_KEY` through a local environment/secret mechanism. Never put API keys in source control. For a paid provider, set all of the following deliberately:

- `YANGYANG_PROVIDER_PAID=1`
- `YANGYANG_ALLOW_PAID=1`
- `YANGYANG_BUDGET_USD` to a non-negative request budget
- `YANGYANG_INPUT_USD_PER_MILLION` and `YANGYANG_OUTPUT_USD_PER_MILLION` to the provider's current prices, both non-zero

The bridge rejects paid use without explicit opt-in and price configuration. Its token estimate is approximate and provider-side billing may differ; this is a preflight guard, **not a guaranteed hard billing cap**. Re-check provider pricing and set a conservative budget before enabling paid access. The current budget ledger is in-memory and resets when the bridge restarts.

## Tests

From the repository root:

```sh
python3 -m unittest discover -s yangyang-core/tests -v
```

Tests use fake responses/providers and do not contact external services. Python 3.10+ is recommended.

## Native desktop app

Run `python3 yangyang-core/desktop.py` on a desktop environment with Tk installed, or launch `yangyang-ai` from the NeoOS PC ISO. Provider and model selections are session-only; API keys are not written to disk. Cloud calls require an explicit session checkbox because prices and free quotas change. The app supports OpenAI-compatible chat-completion APIs; verify the provider's current endpoint and model ID. Local Ollama must already be installed, running, and have a model downloaded.

## Status and limits

This is an experimental core, not a trained YangYang foundation model and not yet wired into the PC desktop UI. The bridge can connect to an already-running compatible model server; it does not install or launch model weights. Provider availability, live credentials, persistent budget accounting, desktop integration, and PC ISO boot remain separate validation steps.
