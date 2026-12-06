"""OpenCode Go usage client.

OpenCode stores its Console OAuth credential in ``~/.local/share/opencode``.
The Go allowance comes from the same origin as Console:

    GET /zen/go/v1/usage
    Authorization: Bearer <access token>
    x-opencode-org-id: <workspace id>

The response has ``rolling`` (5-hour), ``weekly`` and ``monthly`` meters.
Each ``percent`` is the amount *used*; Q-Tracker stores remaining quota.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from quota_models import ProviderErrorKind, ProviderFetchError

DEFAULT_DATA_DIR = Path.home() / ".local" / "share" / "opencode"
DATA_DIR_ENV = "OPENCODE_DATA_DIR"
DEFAULT_SERVER = "https://opencode.ai/console"
USAGE_PATH = "/zen/go/v1/usage"
HTTP_TIMEOUT = 12.0


def _data_dir() -> Path:
    override = os.environ.get(DATA_DIR_ENV)
    return Path(override).expanduser() if override else DEFAULT_DATA_DIR


def load_credential() -> tuple[str, str, str]:
    """Return ``(bearer_token, org_id, origin)`` for the active Console sign-in."""
    database = _data_dir() / "opencode.db"
    if not database.is_file():
        raise ProviderFetchError(
            ProviderErrorKind.NOT_INSTALLED,
            "OpenCode is not installed or has not been signed in to.",
        )
    try:
        connection = sqlite3.connect(f"file:{database}?mode=ro", uri=True, timeout=5)
        try:
            row = connection.execute(
                "SELECT value FROM credential "
                "WHERE integration_id = 'opencode' AND active = 1 "
                "ORDER BY time_updated DESC LIMIT 1"
            ).fetchone()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise ProviderFetchError(
            ProviderErrorKind.OTHER, f"Could not read the OpenCode credential: {error}"
        ) from error

    if not row:
        raise ProviderFetchError(
            ProviderErrorKind.AUTH_REQUIRED,
            "Sign in to OpenCode Console to read the Go allowance.",
        )
    try:
        value = json.loads(row[0])
    except (TypeError, ValueError) as error:
        raise ProviderFetchError(
            ProviderErrorKind.AUTH_REQUIRED, "The stored OpenCode credential is unreadable."
        ) from error
    if not isinstance(value, dict):
        raise ProviderFetchError(ProviderErrorKind.AUTH_REQUIRED, "The stored OpenCode credential is invalid.")

    kind = value.get("type")
    token = value.get("access") if kind == "oauth" else value.get("key")
    if not isinstance(token, str) or not token:
        raise ProviderFetchError(
            ProviderErrorKind.AUTH_REQUIRED,
            "Sign in to OpenCode Console to read the Go allowance.",
        )
    expires = value.get("expires")
    if kind == "oauth" and isinstance(expires, (int, float)) and expires < time.time() * 1000:
        raise ProviderFetchError(
            ProviderErrorKind.AUTH_REQUIRED,
            "The OpenCode Go session has expired; open OpenCode to refresh it.",
        )

    metadata = value.get("metadata") if isinstance(value.get("metadata"), dict) else {}
    org_id = metadata.get("orgID")
    if not isinstance(org_id, str) or not org_id:
        raise ProviderFetchError(
            ProviderErrorKind.AUTH_REQUIRED,
            "The OpenCode credential has no workspace id.",
        )
    server = metadata.get("server") if isinstance(metadata.get("server"), str) else DEFAULT_SERVER
    parts = urlsplit(server)
    origin = f"{parts.scheme}://{parts.netloc}" if parts.scheme and parts.netloc else "https://opencode.ai"
    return token, org_id, origin


def fetch_usage() -> dict[str, Any]:
    """Fetch the raw Go usage payload for the active Console workspace."""
    token, org_id, origin = load_credential()
    request = urllib.request.Request(
        origin + USAGE_PATH,
        headers={
            "Authorization": f"Bearer {token}",
            "x-opencode-org-id": org_id,
            "Accept": "application/json",
            "User-Agent": "Q-Tracker/1.0",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT) as response:
            body = response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        if error.code in (401, 403):
            raise ProviderFetchError(
                ProviderErrorKind.AUTH_REQUIRED,
                "OpenCode Go is not available for this workspace; sign in or subscribe to Go.",
            ) from error
        if error.code == 429:
            raise ProviderFetchError(
                ProviderErrorKind.RATE_LIMITED,
                "OpenCode Go usage is rate limited.",
            ) from error
        raise ProviderFetchError(
            ProviderErrorKind.OTHER,
            f"OpenCode Go usage returned HTTP {error.code}.",
        ) from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise ProviderFetchError(
            ProviderErrorKind.TIMEOUT,
            f"OpenCode Go usage is unreachable: {error}",
        ) from error

    try:
        payload = json.loads(body)
    except ValueError as error:
        raise ProviderFetchError(
            ProviderErrorKind.PARSE, "OpenCode Go usage returned invalid JSON."
        ) from error
    if not isinstance(payload, dict) or not isinstance(payload.get("usage"), dict):
        raise ProviderFetchError(
            ProviderErrorKind.PARSE, "OpenCode Go usage is missing its usage block."
        )
    return payload
