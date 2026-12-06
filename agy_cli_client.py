"""AGY CLI usage reader.

``agy usage --json`` returns the four Antigravity buckets used by Q-Tracker:
Gemini 5H/Weekly and Claude & GPT 5H/Weekly. The command reuses the CLI's
existing sign-in, so no separate OAuth flow is required.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from quota_models import ProviderErrorKind, ProviderFetchError

CREATE_NO_WINDOW = 0x08000000
DEFAULT_TIMEOUT = 20.0
KNOWN_LOCATION = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "agy" / "bin" / "agy.exe"


def _startupinfo() -> subprocess.STARTUPINFO:
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    return info


def find_agy() -> str:
    override = os.environ.get("AGY_CLI", "").strip()
    if override and Path(override).is_file():
        return override
    located = shutil.which("agy")
    if located:
        return located
    if KNOWN_LOCATION.is_file():
        return str(KNOWN_LOCATION)
    raise ProviderFetchError(
        ProviderErrorKind.NOT_INSTALLED,
        "The AGY CLI is not installed or was not found on PATH.",
    )


def fetch_usage() -> dict[str, Any]:
    executable = find_agy()
    try:
        result = subprocess.run(
            [executable, "usage", "--json"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=DEFAULT_TIMEOUT,
            creationflags=CREATE_NO_WINDOW,
            startupinfo=_startupinfo(),
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ProviderFetchError(
            ProviderErrorKind.TIMEOUT, "AGY CLI usage timed out."
        ) from error
    except OSError as error:
        raise ProviderFetchError(
            ProviderErrorKind.NOT_RUNNING, f"Could not run the AGY CLI: {error}"
        ) from error

    if result.returncode != 0:
        message = (result.stderr or result.stdout or "").strip().splitlines()
        detail = message[-1] if message else f"exit code {result.returncode}"
        raise ProviderFetchError(
            ProviderErrorKind.OTHER, f"AGY CLI usage failed: {detail}"
        )
    try:
        payload = json.loads(result.stdout or "{}")
    except ValueError as error:
        raise ProviderFetchError(
            ProviderErrorKind.PARSE, "AGY CLI usage returned invalid JSON."
        ) from error
    if not isinstance(payload, dict):
        raise ProviderFetchError(
            ProviderErrorKind.PARSE, "AGY CLI usage returned an invalid payload."
        )
    if str(payload.get("status") or "").upper() not in ("SUCCESS", ""):
        raise ProviderFetchError(
            ProviderErrorKind.OTHER,
            f"AGY CLI usage status: {payload.get('status')}",
        )
    command = payload.get("command") if isinstance(payload.get("command"), dict) else {}
    data = command.get("data") if isinstance(command.get("data"), dict) else {}
    groups = data.get("groups")
    if not isinstance(groups, list) or not groups:
        raise ProviderFetchError(
            ProviderErrorKind.PARSE, "AGY CLI usage has no quota groups."
        )
    return {"groups": groups}
