# SPDX-License-Identifier: MIT
"""Isolated, supervised HTTP client. No proxies, redirects, tools or pull requests."""

import http.client
import json
import sys


def request(body):
    conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=600)
    try:
        if body:
            conn.request("POST", "/api/chat", body, {"Content-Type": "application/json"})
        else:
            conn.request("GET", "/api/tags")
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError(f"Ollama HTTP {response.status}")
        data = response.read(1048577)
        if len(data) > 1048576:
            raise ValueError("Ollama response over 1 MiB")
        return json.loads(data)
    finally:
        conn.close()


if __name__ == "__main__":
    try:
        print(json.dumps(request(sys.stdin.buffer.read()), allow_nan=False))
    except (OSError, ValueError, RecursionError, http.client.HTTPException) as exc:
        sys.exit(str(exc))
