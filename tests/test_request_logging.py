from __future__ import annotations

import io
import json
import logging
import re

from app.request_logging import JsonLogFormatter, request_logger
from tests.conftest import login


def test_html_documents_are_not_cached(seeded_client):
    response = seeded_client.get("/login.html")

    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store, no-cache, must-revalidate, max-age=0"
    assert response.headers["Pragma"] == "no-cache"
    assert response.headers["Expires"] == "0"


def test_request_id_is_returned_and_structured_in_request_log(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    output = io.StringIO()
    handler = logging.StreamHandler(output)
    handler.setFormatter(JsonLogFormatter())
    request_logger.addHandler(handler)
    try:
        response = seeded_client.get(
            "/api/notifications",
            headers={"X-Request-ID": "verification-req-42"},
        )
    finally:
        request_logger.removeHandler(handler)
        handler.close()

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "verification-req-42"
    log_entry = json.loads(output.getvalue())
    assert log_entry["request_id"] == response.headers["X-Request-ID"]
    assert log_entry["method"] == "GET"
    assert log_entry["path"] == "/api/notifications"
    assert log_entry["status_code"] == 200
    assert isinstance(log_entry["duration_ms"], float)


def test_invalid_incoming_request_id_is_replaced(seeded_client):
    assert login(seeded_client, "admin").status_code == 200
    response = seeded_client.get(
        "/api/notifications",
        headers={"X-Request-ID": "invalid id with spaces"},
    )
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] != "invalid id with spaces"
    assert re.fullmatch(r"[a-f0-9]{32}", response.headers["X-Request-ID"])


def test_api_error_response_includes_request_id(seeded_client):
    response = seeded_client.get(
        "/api/not-a-route",
        headers={"X-Request-ID": "missing-route-req"},
    )
    assert response.status_code == 404
    assert response.headers["X-Request-ID"] == "missing-route-req"
    assert response.json()["error"]["code"] == "NOT_FOUND"
