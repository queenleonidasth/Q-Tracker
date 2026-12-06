"""OpenCode Go usage normalization and credential loading."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from opencode_go_client import load_credential
from quota_models import FetchStatus, ProviderErrorKind, ProviderFetchError
from quota_sources import OpenCodeGoQuotaSource

NOW = datetime(2026, 12, 6, 3, 40, tzinfo=timezone.utc)

PAYLOAD = {
    "usage": {
        "rolling": {
            "status": "ok",
            "percent": 15,
            "resetsAt": "2026-12-06T08:54:29.000Z",
        },
        "weekly": {
            "status": "ok",
            "percent": 24,
            "resetsAt": "2026-12-07T00:00:00.000Z",
        },
        "monthly": {
            "status": "ok",
            "percent": 12,
            "resetsAt": "2027-01-01T13:50:27.000Z",
        },
    }
}


def test_opencode_go_converts_used_percent_to_remaining():
    source = OpenCodeGoQuotaSource(fetch_usage=lambda: PAYLOAD, now=lambda: NOW)

    snapshot = source.fetch()

    assert snapshot.provider_id == "opencode_go"
    assert snapshot.provider_name == "OpenCode Go"
    assert snapshot.status is FetchStatus.OK
    assert snapshot.source == "opencode_go_api"
    assert list(snapshot.windows) == ["rolling", "weekly", "monthly"]
    assert snapshot.windows["rolling"].remaining_percent == 85
    assert snapshot.windows["rolling"].label == "5H"
    assert snapshot.windows["weekly"].remaining_percent == 76
    assert snapshot.windows["weekly"].label == "Weekly"
    assert snapshot.windows["monthly"].remaining_percent == 88
    assert snapshot.windows["monthly"].label == "Monthly"
    assert snapshot.windows["rolling"].reset_in_seconds == 18_869


def test_opencode_go_marks_a_rate_limited_window():
    payload = {
        "usage": {
            "rolling": {
                "status": "rate-limited",
                "percent": 100,
                "resetsAt": "2026-12-06T08:54:29.000Z",
            },
            "weekly": {
                "status": "ok",
                "percent": 24,
                "resetsAt": "2026-12-07T00:00:00.000Z",
            },
        }
    }
    source = OpenCodeGoQuotaSource(fetch_usage=lambda: payload, now=lambda: NOW)

    snapshot = source.fetch()

    assert snapshot.windows["rolling"].remaining_percent == 0
    assert "5H" in snapshot.message


def test_opencode_go_reports_auth_errors():
    def fail():
        raise ProviderFetchError(ProviderErrorKind.AUTH_REQUIRED, "sign in")

    snapshot = OpenCodeGoQuotaSource(fetch_usage=fail, now=lambda: NOW).fetch()

    assert snapshot.status is FetchStatus.UNAVAILABLE
    assert snapshot.error_kind == "auth_required"


def test_load_credential_reads_the_active_console_row(tmp_path, monkeypatch):
    database = tmp_path / "opencode.db"
    connection = sqlite3.connect(database)
    connection.execute(
        "CREATE TABLE credential (id TEXT, integration_id TEXT, label TEXT, value TEXT, "
        "connector_id TEXT, method_id TEXT, active INTEGER, time_created INTEGER, time_updated INTEGER)"
    )
    connection.execute(
        "INSERT INTO credential VALUES (?, ?, ?, ?, NULL, NULL, 1, 0, 1)",
        (
            "cred_1",
            "opencode",
            "Personal",
            json.dumps(
                {
                    "type": "oauth",
                    "access": "st_test",
                    "refresh": "rt_test",
                    "expires": 4_102_444_800_000,
                    "metadata": {
                        "server": "https://opencode.ai/console",
                        "orgID": "org_test",
                        "orgName": "Personal",
                    },
                }
            ),
        ),
    )
    connection.commit()
    connection.close()
    monkeypatch.setenv("OPENCODE_DATA_DIR", str(tmp_path))

    token, org_id, origin = load_credential()

    assert token == "st_test"
    assert org_id == "org_test"
    assert origin == "https://opencode.ai"


def test_load_credential_reports_a_missing_database(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENCODE_DATA_DIR", str(tmp_path))

    try:
        load_credential()
    except ProviderFetchError as error:
        assert error.kind is ProviderErrorKind.NOT_INSTALLED
    else:
        raise AssertionError("missing OpenCode DB should be reported")
