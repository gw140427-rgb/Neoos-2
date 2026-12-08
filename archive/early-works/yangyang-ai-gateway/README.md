# Yangyang AI Gateway

OpenAI-compatible proxy for Hermes.

## Endpoints

- GET /api/v1/models
- POST /api/v1/chat/completions
- GET /health

Set these environment variables:

- PROXY_API_KEY: a private key used by Hermes
- AI_GATEWAY_API_KEY: your Vercel AI Gateway API key

## Docker

Build and run:

```bash
docker compose up -d --build
```

Check the gateway:

```bash
curl http://localhost:3000/health
```

Stop it:

```bash
docker compose down
```

For Hermes, use the deployed URL plus /api/v1 as the OpenAI-compatible base URL.

Model IDs are obtained from /api/v1/models; do not hard-code a model slug until it is confirmed there.
