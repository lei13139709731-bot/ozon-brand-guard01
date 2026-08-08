"""Secret redaction and structured logging tests."""

import json
import logging

from app.constants import REDACTED_VALUE
from app.logging_config import JsonFormatter, configure_logging, redact, request_id_context


def test_redact_handles_nested_keys_and_header_text() -> None:
    value = {
        "safe": "visible",
        "api_key": "top-secret",
        "nested": {
            "Authorization": "Bearer private-token",
            "message": "password=hunter2",
        },
    }

    redacted = redact(value)

    assert redacted["safe"] == "visible"
    assert redacted["api_key"] == REDACTED_VALUE
    assert redacted["nested"]["Authorization"] == REDACTED_VALUE
    assert "hunter2" not in redacted["nested"]["message"]


def test_json_formatter_never_serializes_secrets() -> None:
    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="Authorization: Bearer header-secret api_key=query-secret",
        args=(),
        exc_info=None,
    )
    record.payload = {"smtp_password": "mail-secret", "normal": "allowed"}
    token = request_id_context.set("request-123")
    try:
        serialized = JsonFormatter().format(record)
    finally:
        request_id_context.reset(token)

    payload = json.loads(serialized)
    assert "header-secret" not in serialized
    assert "query-secret" not in serialized
    assert "mail-secret" not in serialized
    assert payload["request_id"] == "request-123"
    assert payload["context"]["payload"]["normal"] == "allowed"


def test_configure_logging_replaces_handlers() -> None:
    root = logging.getLogger()
    root.addHandler(logging.NullHandler())

    configure_logging(debug=True)

    assert len(root.handlers) == 1
    assert isinstance(root.handlers[0].formatter, JsonFormatter)
    assert root.level == logging.DEBUG

    configure_logging(debug=False, log_level="WARNING")
    assert root.level == logging.WARNING
