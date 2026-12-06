"""Entry point: the taskbar readout, plus command-line refresh/diagnostics modes."""

from __future__ import annotations

import argparse
import ctypes
import logging
import subprocess
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from app_paths import is_frozen, runtime_dir, settings_path
from instance_guard import SingleInstanceGuard
from settings import Settings
from state_store import get_store
from usage_service import RefreshScheduler, get_service

LOGGER = logging.getLogger("q_tracker")


def _system_shutting_down() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))
    except (AttributeError, OSError):
        return False


def _save_auto_start(enabled: bool) -> None:
    try:
        settings = Settings.load(settings_path())
        settings = replace(settings, auto_start=enabled)
        settings.save()
    except Exception:
        LOGGER.exception("Could not persist the auto-start preference")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="AI quota and token usage tracker")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--refresh", action="store_true", help="refresh provider state once")
    modes.add_argument("--diagnostics", action="store_true", help="print a redacted health report")
    modes.add_argument("--enable-startup", action="store_true", help="enable HKCU startup entry")
    modes.add_argument("--disable-startup", action="store_true", help="disable HKCU startup entry")
    modes.add_argument("--watchdog", action="store_true", help=argparse.SUPPRESS)
    modes.add_argument("--watchdog-child", action="store_true", help=argparse.SUPPRESS)
    return parser


def _watchdog_child_command() -> list[str]:
    if is_frozen():
        return [sys.executable, "--watchdog-child"]
    return [sys.executable, str(Path(__file__).resolve()), "--watchdog-child"]


def _run_watchdog() -> int:
    """Supervise the taskbar process and restart it after crashes or kills."""
    from diagnostics import configure_logging

    configure_logging()
    logger = logging.getLogger("q_tracker.watchdog")
    backoff = 1.0
    while True:
        if _system_shutting_down():
            logger.info("System is shutting down; watchdog stopping")
            return 0
        command = _watchdog_child_command()
        logger.info("Starting Q-Tracker: %s", command)
        started = time.monotonic()
        try:
            child = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
            )
        except OSError:
            logger.exception("Could not start Q-Tracker")
            code = 1
        else:
            code = child.wait()
        if code == 0:
            logger.info("Q-Tracker exited cleanly; watchdog stopping")
            return 0
        if _system_shutting_down():
            logger.info("System is shutting down; watchdog stopping")
            return 0
        if time.monotonic() - started >= 120:
            backoff = 1.0
        logger.warning("Q-Tracker exited with %s; restarting in %.0f seconds", code, backoff)
        time.sleep(backoff)
        backoff = min(60.0, backoff * 2)


def main(
    argv: Optional[list[str]] = None,
    *,
    service: Any = None,
) -> int:
    args = _parser().parse_args(argv)
    if args.watchdog:
        return _run_watchdog()
    active_service = service or get_service()

    if args.enable_startup:
        from app_paths import build_startup_command
        from startup import set_startup

        command = build_startup_command()
        set_startup(True, command)
        if is_frozen():
            from reliability import ensure_scheduled_task

            if ensure_scheduled_task(command):
                set_startup(False, [])
        _save_auto_start(True)
        print("Windows startup enabled")
        return 0

    if args.disable_startup:
        from startup import set_startup

        set_startup(False, [])
        if is_frozen():
            from reliability import remove_scheduled_task

            remove_scheduled_task()
        _save_auto_start(False)
        print("Windows startup disabled")
        return 0

    if args.diagnostics:
        from diagnostics import collect_diagnostics, render_diagnostics

        store = get_store()
        settings = Settings.load(settings_path())
        print(render_diagnostics(collect_diagnostics(settings, store.load())))
        return 0

    if args.refresh:
        snapshots = active_service.refresh(force=True)
        for provider_id, snapshot in snapshots.items():
            print(f"{provider_id}: {snapshot.status.value} ({snapshot.source or 'no source'})")
        return 0

    return _run_default(active_service)


def _install_crash_logging(logger: logging.Logger) -> None:
    try:
        import faulthandler

        crash_path = runtime_dir() / "logs" / "crash.log"
        crash_path.parent.mkdir(parents=True, exist_ok=True)
        crash_file = open(crash_path, "a", encoding="utf-8")
        faulthandler.enable(file=crash_file, all_threads=True)
        globals()["_crash_file"] = crash_file
    except (OSError, AttributeError):
        logger.exception("Could not enable the crash log")

    def excepthook(exc_type, exc, traceback):
        logger.error("Unhandled exception", exc_info=(exc_type, exc, traceback))

    def thread_hook(args):
        thread_name = args.thread.name if args.thread is not None else "unknown"
        logger.error(
            "Unhandled exception in thread %s",
            thread_name,
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    sys.excepthook = excepthook
    threading.excepthook = thread_hook


def _run_default(service: Any) -> int:
    from alerts import QuotaAlerts
    from diagnostics import configure_logging
    from taskbar_widget import run_taskbar

    settings = Settings.load(settings_path())
    store = get_store()
    logger = configure_logging()
    _install_crash_logging(logger)
    guard = SingleInstanceGuard(runtime_dir() / ".instance.lock")
    if not guard.acquire():
        logger.info("An existing tracker instance is already running")
        return 0

    if is_frozen():
        try:
            from app_paths import build_startup_command
            from reliability import apply_autostart

            apply_autostart(settings.auto_start, build_startup_command())
        except Exception:
            logger.exception("Could not reconcile Windows autostart")

    scheduler = RefreshScheduler(service, settings.refresh_interval_seconds)
    alerts = QuotaAlerts(store, settings)

    def refresh() -> None:
        threading.Thread(
            target=service.refresh,
            kwargs={"force": True},
            name="ai-usage-manual-refresh",
            daemon=True,
        ).start()

    try:
        logger.info("Starting taskbar and refresh scheduler")
        scheduler.start()
        alerts.start()
        backoff = 1.0
        while True:
            started = time.monotonic()
            try:
                ret = run_taskbar(
                    store=store,
                    settings=settings,
                    on_open=refresh,
                    on_refresh=refresh,
                )
            except Exception:
                logger.exception("Taskbar UI crashed; restarting")
                ret = 1
            logger.info("run_taskbar returned %s", ret)
            if ret == 0:
                return 0
            if _system_shutting_down():
                logger.info("System is shutting down; not restarting the taskbar")
                return 0
            if time.monotonic() - started >= 60:
                backoff = 1.0
            logger.warning("Restarting taskbar UI in %.0f seconds", backoff)
            time.sleep(backoff)
            backoff = min(60.0, backoff * 2)
    except Exception:
        logger.exception("Fatal error in tracker execution")
        raise
    finally:
        scheduler.stop()
        alerts.stop()
        guard.release()
        logger.info("Tracker stopped")


if __name__ == "__main__":
    raise SystemExit(main())
