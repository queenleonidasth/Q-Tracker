"""Autostart task matching helpers."""

from __future__ import annotations

from reliability import _task_matches


def test_task_matches_watchdog_command():
    xml = (
        '<Task><Actions><Exec>'
        "<Command>C:\\Apps\\Q-Tracker\\Q-Tracker.exe</Command>"
        "<Arguments>--watchdog</Arguments>"
        "</Exec></Actions></Task>"
    )

    assert _task_matches(xml, [r"C:\Apps\Q-Tracker\Q-Tracker.exe", "--watchdog"])


def test_task_does_not_match_a_plain_launch():
    xml = (
        '<Task><Actions><Exec>'
        "<Command>C:\\Apps\\Q-Tracker\\Q-Tracker.exe</Command>"
        "<Arguments>--watchdog</Arguments>"
        "</Exec></Actions></Task>"
    )

    assert not _task_matches(xml, [r"C:\Apps\Q-Tracker\Q-Tracker.exe"])
