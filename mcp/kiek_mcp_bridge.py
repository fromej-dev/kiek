#!/usr/bin/env python3
"""Kiek MCP bridge for Claude Desktop (stdio <-> the Pi's /mcp endpoint).

Claude Desktop starts this script; it forwards every MCP message to the Pi.
Needs only Python 3 (no packages).

    python3 kiek_mcp_bridge.py http://192.168.1.50:8080/mcp [token]

You can also set KIEK_URL and KIEK_TOKEN instead of passing arguments.
"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

URL = (sys.argv[1] if len(sys.argv) > 1 else os.environ.get("KIEK_URL", "http://kiek.local:8080/mcp"))
URL, _, FRAGMENT = URL.partition("#")  # the TV's QR link: http://<pi>:8080/#token=...
if not URL.rstrip("/").endswith("/mcp"):
    URL = URL.rstrip("/") + "/mcp"
TOKEN = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("KIEK_TOKEN", "")
if not TOKEN and FRAGMENT.startswith("token="):
    TOKEN = urllib.parse.unquote(FRAGMENT[6:].split("&")[0])


def log(*a):
    print("[kiek-bridge]", *a, file=sys.stderr, flush=True)


def forward(raw):
    req = urllib.request.Request(URL, data=raw, method="POST", headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        **({"Authorization": f"Bearer {TOKEN}"} if TOKEN else {}),
    })
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.read()


def error_for(msg, text):
    if isinstance(msg, dict) and msg.get("id") is not None:
        return {"jsonrpc": "2.0", "id": msg["id"], "error": {"code": -32000, "message": text}}
    return None


def main():
    log("forwarding to", URL)
    for line in sys.stdin.buffer:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        try:
            status, body = forward(line)
            if status == 202 or not body.strip():
                continue
            out = body.decode()
        except urllib.error.HTTPError as e:
            err = error_for(msg, f"Kiek answered HTTP {e.code} (wrong token?)")
            out = json.dumps(err) if err else None
        except Exception as e:  # noqa: BLE001
            err = error_for(msg, f"Can't reach Kiek at {URL}: {e}. Is the Pi on?")
            out = json.dumps(err) if err else None
        if out:
            sys.stdout.write(out.strip() + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
