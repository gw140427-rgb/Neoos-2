# PhoneBridge gateway

This service provides an authenticated WebSocket endpoint for the Android app and a minimal HTTP MCP endpoint for tool clients. It does not capture screenshots, run shell commands, or silently enable Android permissions.

## Environment variables

- `PHONE_TOKEN`: random secret, at least 32 characters. Configure the same value in the Android app.
- `MCP_TOKEN`: a different random secret, at least 32 characters. Configure the MCP client with this bearer token.
- `PORT`: supplied automatically by Railway.

Generate two separate secrets with `openssl rand -hex 32`. Never commit them to Git or share them in chat.

## Deploy

Deploy this repository on Railway with the service root directory set to `/phonebridge/server`. The start command is `npm start`. Add the two secrets as Railway variables and generate a public HTTPS domain. The phone endpoint is `wss://YOUR-DOMAIN/phone`; the MCP endpoint is `https://YOUR-DOMAIN/mcp`. The health endpoint is `https://YOUR-DOMAIN/health`.

The MCP endpoint uses bearer authentication and supports `initialize`, `tools/list`, and `tools/call`. Some MCP clients require a newer Streamable HTTP transport/session behavior; test with the intended client before relying on it.

## Android

Open PhoneBridge, enter the WSS endpoint and PHONE_TOKEN, then explicitly connect. Enable Android Accessibility only if you understand and want the listed controls. The app displays a persistent notification while connected; use Disconnect to end the session. The server accepts one active phone session at a time.
