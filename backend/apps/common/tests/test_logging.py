import json
import logging
import logging.config

import structlog

from apps.common.logconfig import (
    REDACTED,
    build_logging_config,
    configure_structlog,
    scrub_value,
)


def test_scrub_redacts_nested_sensitive_keys():
    data = {
        "password": "p",
        "Authorization": "Bearer abc",
        "user": {"api_key": "k", "name": "visible"},
        "items": [{"refresh_token": "t", "ok": 1}],
    }
    scrubbed = scrub_value(data)
    assert scrubbed["password"] == REDACTED
    assert scrubbed["Authorization"] == REDACTED
    assert scrubbed["user"] == {"api_key": REDACTED, "name": "visible"}
    assert scrubbed["items"] == [{"refresh_token": REDACTED, "ok": 1}]


def test_scrub_does_not_mutate_input():
    data = {"password": "p"}
    scrub_value(data)
    assert data == {"password": "p"}


def test_scrub_redacts_credentials_inside_strings():
    scrubbed = scrub_value("call failed with Bearer abc.def-123 header")
    assert "abc.def-123" not in scrubbed
    assert f"Bearer {REDACTED}" in scrubbed


def test_scrub_stops_at_max_depth():
    deep: dict = {}
    node = deep
    for _ in range(20):
        node["x"] = {}
        node = node["x"]
    node["leaf"] = "secret-looking-but-deep"
    assert "secret-looking-but-deep" not in json.dumps(scrub_value(deep))


def test_request_log_has_expected_fields_and_no_query_string(api_client):
    with structlog.testing.capture_logs() as logs:
        api_client.get("/api/v1/health/live?token=supersecret")
    entries = [e for e in logs if e["event"] == "request"]
    assert len(entries) == 1
    entry = entries[0]
    assert entry["method"] == "GET"
    assert entry["path"] == "/api/v1/health/live"
    assert entry["status"] == 200
    assert entry["duration_ms"] >= 0
    assert "supersecret" not in json.dumps(logs)


def test_json_output_is_valid_and_scrubbed(capsys, settings):
    try:
        logging.config.dictConfig(build_logging_config(json_logs=True, level="INFO"))
        configure_structlog()
        structlog.get_logger("test").info("hello", password="p", user="u")
        logging.getLogger("django.test").warning("failed with Bearer abc123xyz")
        lines = [ln for ln in capsys.readouterr().out.splitlines() if ln.strip()]
    finally:
        logging.config.dictConfig(settings.LOGGING)

    first = json.loads(lines[0])
    assert first["event"] == "hello"
    assert first["level"] == "info"
    assert first["password"] == REDACTED
    assert first["user"] == "u"
    assert "timestamp" in first

    second = json.loads(lines[1])
    assert "abc123xyz" not in json.dumps(second)
