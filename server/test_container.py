"""Smoke test for a fresh disposable Compose project. No live credentials."""

import http.cookiejar
import json
import os
import secrets
import subprocess
import sys
import urllib.request


def smoke(restored):
    base = "http://127.0.0.1:" + os.environ.get("RELAY_PORT", "13333")
    client = urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
    )

    def api(path, body=None):
        request = urllib.request.Request(
            base + "/api/v1/" + path,
            json.dumps(body).encode() if body else None,
            {"Content-Type": "application/json", "X-Relay": "1", "Origin": base},
        )
        with client.open(request, timeout=10) as r:
            return json.load(r)

    assert json.load(client.open(base + "/health"))["ok"]
    assert b'id="app"' in client.open(base).read()
    assert api("status")["initialized"] is restored
    if not restored:
        code = subprocess.check_output(
            [
                "docker",
                "compose",
                "exec",
                "-T",
                "relay",
                "python",
                "store.py",
                "setup-code",
            ],
            text=True,
        )
        assert api(
            "setup",
            {"code": code.strip(), "name": "CI", "password": secrets.token_urlsafe()},
        )["ok"]
        assert api("overview")["contacts"] == 0
        assert api("settings")["state"] == "未配置"
    print("Restored account OK" if restored else "Fresh installation OK")


if __name__ == "__main__":
    smoke("--restored" in sys.argv)
