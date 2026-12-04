#!/usr/bin/env python3
"""Container health probe: is the backend listening on the port it should be?

Mirrors the entrypoint's PORT rule without importing app code, so it works for
all four services (only `podroid`, `status` and `ai` answer /health; the MCP
server answers /mcp and would 401 a plain GET).
"""

import os
import socket
import sys


def candidate_ports():
    explicit = (os.environ.get("PORT") or "").strip()
    if explicit.isdigit():
        yield int(explicit)
        return
    if os.environ.get("SPACE_ID"):
        yield 7860
    yield 8000


def main() -> int:
    port = int(os.environ.get("NEO_PORT") or 0) if (os.environ.get("NEO_PORT") or "").isdigit() else 0
    ports = [port] if port else list(candidate_ports())
    for candidate in ports:
        try:
            with socket.create_connection(("127.0.0.1", candidate), timeout=3):
                return 0
        except OSError:
            continue
    print("no listener on %s" % ", ".join(str(item) for item in ports), file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
