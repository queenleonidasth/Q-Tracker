"""AGY CLI usage normalization."""

from __future__ import annotations

from datetime import datetime, timezone

from quota_sources import AgyQuotaSource

NOW = datetime(2026, 12, 6, 5, 0, tzinfo=timezone.utc)

PAYLOAD = {
    "groups": [
        {
            "name": "Gemini Models",
            "buckets": [
                {
                    "id": "gemini-weekly",
                    "window": "weekly",
                    "remaining_fraction": 0.8,
                    "reset_time": "2026-12-13T07:00:00Z",
                },
                {
                    "id": "gemini-5h",
                    "window": "5h",
                    "remaining_fraction": 0.5,
                    "reset_time": "2026-12-06T10:00:00Z",
                },
            ],
        },
        {
            "name": "Claude and GPT models",
            "buckets": [
                {
                    "id": "3p-weekly",
                    "window": "weekly",
                    "remaining_fraction": 0.6,
                    "reset_time": "1970-01-01T00:00:00Z",
                },
                {
                    "id": "3p-5h",
                    "window": "5h",
                    "remaining_fraction": 0.25,
                    "reset_time": "1970-01-01T00:00:00Z",
                },
            ],
        },
    ]
}


def test_agy_cli_converts_the_four_buckets(tmp_path):
    source = AgyQuotaSource(
        cache_path=tmp_path / "missing.json",
        fetch_cli=lambda: PAYLOAD,
        fetch_cloud=lambda: None,
        now=lambda: NOW,
    )

    snapshot = source.fetch()

    assert snapshot.provider_id == "agy"
    assert snapshot.status.value == "ok"
    assert snapshot.source == "agy_cli"
    assert set(snapshot.windows) == {
        "gemini_5h",
        "gemini_weekly",
        "claude_5h",
        "claude_weekly",
    }
    assert snapshot.windows["gemini_5h"].remaining_percent == 50
    assert snapshot.windows["gemini_weekly"].remaining_percent == 80
    assert snapshot.windows["claude_5h"].remaining_percent == 25
    assert snapshot.windows["claude_weekly"].remaining_percent == 60
    assert snapshot.windows["claude_5h"].reset_time == ""
    assert snapshot.windows["gemini_5h"].reset_in_seconds == 5 * 3600
