"""Windows autostart and crash-recovery registration.

The Scheduled Task is the primary launch mechanism: it starts at sign-in and
restarts the process after a failure.  The HKCU Run key remains as a fallback
when Task Scheduler is unavailable, and is removed when the task is active so
two instances do not race at logon.
"""

from __future__ import annotations

import logging
import subprocess
import sys
from pathlib import Path
from typing import Sequence

from app_paths import is_frozen
from startup import set_startup

LOGGER = logging.getLogger("q_tracker.reliability")
TASK_NAME = "Q-Tracker"
CREATE_NO_WINDOW = 0x08000000
POWERSHELL = "powershell.exe"


def _run(arguments: Sequence[str], timeout: float = 30.0) -> subprocess.CompletedProcess | None:
    if sys.platform != "win32":
        return None
    try:
        return subprocess.run(
            list(arguments),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=CREATE_NO_WINDOW,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        LOGGER.exception("Could not run %s", arguments[0] if arguments else "command")
        return None


def task_exists() -> bool:
    result = _run(["schtasks.exe", "/Query", "/TN", TASK_NAME], timeout=10)
    return bool(result is not None and result.returncode == 0)


def _task_xml() -> str:
    if sys.platform != "win32":
        return ""
    try:
        result = subprocess.run(
            ["schtasks.exe", "/Query", "/TN", TASK_NAME, "/XML"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8-sig",
            errors="replace",
            creationflags=CREATE_NO_WINDOW,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def _task_matches(xml: str, command: Sequence[str]) -> bool:
    if not xml or not command:
        return False
    import html
    import re

    command_match = re.search(r"<Command>(.*?)</Command>", xml, re.IGNORECASE | re.DOTALL)
    arguments_match = re.search(r"<Arguments>(.*?)</Arguments>", xml, re.IGNORECASE | re.DOTALL)
    if command_match is None:
        return False
    task_command = html.unescape(command_match.group(1)).strip().strip('"').casefold()
    task_arguments = (
        html.unescape(arguments_match.group(1)).strip() if arguments_match is not None else ""
    ).casefold()
    executable = str(command[0]).strip().strip('"').casefold()
    arguments = subprocess.list2cmdline([str(value) for value in command[1:]]).strip().casefold()
    return task_command == executable and task_arguments == arguments


def _ps_quote(value: str) -> str:
    return "'" + str(value).replace("'", "''") + "'"


def ensure_scheduled_task(command: Sequence[str]) -> bool:
    """Create or enable the per-user logon task; return whether it is active."""
    if sys.platform != "win32" or not command:
        return False
    if task_exists() and _task_matches(_task_xml(), command):
        result = _run(["schtasks.exe", "/Change", "/TN", TASK_NAME, "/ENABLE"], timeout=10)
        return bool(result is not None and result.returncode == 0)
    if not is_frozen():
        return False

    executable = str(command[0])
    arguments = subprocess.list2cmdline([str(value) for value in command[1:]])
    argument_part = f" -Argument {_ps_quote(arguments)}" if arguments else ""
    directory = str(Path(executable).resolve().parent)
    script = (
        "$ErrorActionPreference='Stop';"
        f"$action=New-ScheduledTaskAction -Execute {_ps_quote(executable)}"
        f"{argument_part} -WorkingDirectory {_ps_quote(directory)};"
        "$trigger=New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME;"
        "$settings=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries "
        "-DontStopIfGoingOnBatteries -RestartCount 999 "
        "-RestartInterval (New-TimeSpan -Minutes 1) -MultipleInstances IgnoreNew "
        "-StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero);"
        f"Register-ScheduledTask -TaskName {_ps_quote(TASK_NAME)} -Action $action "
        "-Trigger $trigger -Settings $settings "
        "-Description 'Q-Tracker taskbar quota overlay' -Force | Out-Null"
    )
    result = _run(
        [POWERSHELL, "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
        timeout=45,
    )
    if result is not None and result.returncode == 0:
        LOGGER.info("Registered scheduled task %s", TASK_NAME)
        return True
    LOGGER.warning("Could not register scheduled task %s; using the Run key", TASK_NAME)
    return False


def remove_scheduled_task() -> None:
    """Disable future launches without killing the watchdog in this session."""
    if sys.platform != "win32" or not task_exists():
        return
    _run(["schtasks.exe", "/Change", "/TN", TASK_NAME, "/DISABLE"], timeout=10)


def apply_autostart(enabled: bool, command: Sequence[str]) -> None:
    """Make the Windows autostart state match ``enabled``."""
    if not enabled:
        remove_scheduled_task()
        set_startup(False, [])
        return
    if ensure_scheduled_task(command):
        # One launch mechanism only: a Run-key duplicate would exit immediately
        # and the task would stop monitoring the surviving instance.
        set_startup(False, [])
        return
    set_startup(True, command)
