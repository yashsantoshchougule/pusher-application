import importlib.util
from io import BytesIO
import json
from pathlib import Path


spec = importlib.util.spec_from_file_location(
    "check_staging_uptime", Path(__file__).resolve().parents[1] / "verification" / "check_staging_uptime.py"
)
uptime = importlib.util.module_from_spec(spec)
spec.loader.exec_module(uptime)

ORIGIN = "https://staging.example.invalid"
RECEIVER = "https://alerts.example.invalid/staging?token=fixture-secret"


def test_healthy_staging_does_not_send_alert():
    replies = {
        f"{ORIGIN}/healthz": b'{"status":"alive","mode":"production"}',
        f"{ORIGIN}/readyz": b'{"status":"ready","database":"postgresql"}',
    }

    def open_request(request, timeout):
        assert timeout == 10
        return BytesIO(replies[request])

    assert uptime.run_check(ORIGIN, RECEIVER, open_request) == 0


def test_failed_readiness_sends_fixed_alert(capsys):
    alerts = []

    def open_request(request, timeout):
        if request == f"{ORIGIN}/healthz":
            return BytesIO(b'{"status":"alive","mode":"production"}')
        if request == f"{ORIGIN}/readyz":
            return BytesIO(b'{"status":"ready","database":"local_dev_sqlite","detail":"fixture-secret"}')
        assert request.full_url == RECEIVER
        assert request.get_method() == "POST"
        alerts.append(json.loads(request.data))
        return BytesIO()

    assert uptime.run_check(ORIGIN, RECEIVER, open_request) == 1
    assert alerts == [{"service": "pusher", "events": [{"event": "staging_uptime_failed", "paths": ["/readyz"]}]}]
    assert "fixture-secret" not in capsys.readouterr().out


def test_missing_or_insecure_url_fails_before_request():
    assert uptime.run_check("http://localhost", RECEIVER, None) == 1
    assert uptime.run_check(ORIGIN, "", None) == 1
