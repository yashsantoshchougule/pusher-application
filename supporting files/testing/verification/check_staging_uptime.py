"""Probe Pusher staging from outside its deployment network."""

import json
import os
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class RejectRedirects(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def https_url(value):
    if not value or any(char.isspace() for char in value):
        return None
    try:
        url = urlsplit(value)
        if url.scheme == "https" and url.hostname and url.username is None and not url.fragment:
            return url
    except ValueError:
        pass
    return None


def run_check(origin, receiver, open_request):
    url = https_url(origin)
    if not url or url.path not in ("", "/") or url.query or not https_url(receiver):
        print("Configure the staging HTTPS origin and the private HTTPS alert receiver.")
        return 1

    failed_paths = []
    for path, expected in (
        ("/healthz", {"status": "alive", "mode": "production"}),
        ("/readyz", {"status": "ready", "database": "postgresql"}),
    ):
        try:
            with open_request(origin.rstrip("/") + path, timeout=10) as response:
                payload = response.read(4097)
                health = json.loads(payload) if len(payload) <= 4096 else None
            if isinstance(health, dict) and all(health.get(key) == value for key, value in expected.items()):
                print(f"Passed {path}.")
                continue
        except (OSError, ValueError):
            pass
        print(f"Failed {path}.")
        failed_paths.append(path)

    if not failed_paths:
        return 0

    payload = json.dumps({"service": "pusher", "events": [
        {"event": "staging_uptime_failed", "paths": failed_paths},
    ]}).encode()
    try:
        request = Request(receiver, data=payload, headers={"Content-Type": "application/json"}, method="POST")
        with open_request(request, timeout=10):
            print("Delivered the staging uptime failure event.")
    except (OSError, ValueError):
        print("Could not deliver the staging uptime failure event.")
    return 1


if __name__ == "__main__":
    raise SystemExit(run_check(os.getenv("PUSHER_STAGING_ORIGIN"), os.getenv("PUSHER_STAGING_ALERT_WEBHOOK"),
                               build_opener(RejectRedirects).open))
