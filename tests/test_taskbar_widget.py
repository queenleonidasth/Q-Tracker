from types import SimpleNamespace

import pytest

import taskbar_widget as widget
from ui_models import ProviderView, TrackerView, WindowView


def _view(text: str) -> TrackerView:
    return TrackerView(
        providers=(),
        compact_text=text,
        token_totals={"today": 0, "month": 0, "lifetime": 0},
    )


def _runtime(view: TrackerView, ticks: int = 0) -> SimpleNamespace:
    return SimpleNamespace(
        ticks=ticks,
        view=view,
        store=SimpleNamespace(load=lambda: {}),
        settings=SimpleNamespace(enabled_providers=("agy", "codex")),
        last_position=None,
        overlay_hidden=False,
        tooltip_hwnd=None,
        tooltip_text="",
    )


def _rect_reader(bounds):
    def read(_hwnd, rect_pointer):
        rect = rect_pointer._obj
        rect.left, rect.top, rect.right, rect.bottom = bounds
        return 1

    return read


def _monitor_info_reader(bounds_by_monitor):
    def read(monitor, info_pointer):
        bounds = bounds_by_monitor[monitor]
        info = info_pointer._obj
        (
            info.rcMonitor.left,
            info.rcMonitor.top,
            info.rcMonitor.right,
            info.rcMonitor.bottom,
        ) = bounds
        return 1

    return read


def _class_name_reader(class_name):
    def read(_hwnd, buffer, _length):
        buffer.value = class_name
        return len(class_name)

    return read


def _window(window_id: str, label: str, remaining: float) -> WindowView:
    return WindowView(window_id, label, label, remaining, 100 - remaining, None, "—", "normal")


def _provider(provider_id: str, name: str, windows: tuple[WindowView, ...]) -> ProviderView:
    return ProviderView(
        provider_id,
        name,
        "ok",
        "",
        name,
        windows,
        "test",
        None,
        None,
        "now",
        "test",
        "",
    )


def test_right_aligned_start_keeps_twelve_pixel_margin():
    """Fitting content leaves a 12 px margin on the right edge."""
    assert widget._right_aligned_start(client_width=400, content_width=320) == 68


def test_right_aligned_start_falls_back_to_left_margin_for_overflow():
    """Overflowing content preserves a 10 px floor so leading text stays readable."""
    assert widget._right_aligned_start(client_width=400, content_width=410) == 10


def test_horizontal_position_uses_notification_area_boundary():
    """The overlay sits immediately to the left of the notification area."""
    assert widget._taskbar_overlay_position(
        (0, 1392, 3440, 1440),
        460,
        (3169, 1392, 3440, 1440),
    ) == (2701, 1392, 460, 48)


def test_horizontal_position_clamps_width_before_narrow_notification_area():
    """A narrow remaining band shrinks the child instead of crossing the tray."""
    position = widget._taskbar_overlay_position(
        (0, 1392, 600, 1440),
        460,
        (300, 1392, 600, 1440),
    )

    assert position == (12, 1392, 280, 48)


def test_taskbar_overlay_adapts_to_primary_and_notification_bounds():
    """The overlay follows the tray while avoiding task buttons as either side grows."""
    taskbar = (0, 1032, 1920, 1080)
    primary = (850, 1032, 1100, 1080)

    near_tray = widget._taskbar_overlay_position(
        taskbar,
        460,
        notification_bounds=(1660, 1032, 1920, 1080),
        desired_width=460,
        primary_bounds=primary,
    )
    expanded_tray = widget._taskbar_overlay_position(
        taskbar,
        460,
        notification_bounds=(1400, 1032, 1920, 1080),
        desired_width=460,
        primary_bounds=primary,
    )

    assert near_tray == (1192, 1032, 460, 48)
    assert expanded_tray == (370, 1032, 460, 48)
    assert expanded_tray[0] + expanded_tray[2] <= primary[0] - widget.TASKBAR_PRIMARY_GAP


def test_left_side_position_uses_the_leftmost_free_region():
    """Left placement starts after the taskbar margin, not before the Start button."""
    position = widget._taskbar_overlay_position(
        (0, 1032, 1920, 1080),
        460,
        desired_width=300,
        primary_bounds=(850, 1032, 1100, 1080),
        side="left",
    )

    assert position == (12, 1032, 300, 48)


def test_taskbar_keeps_the_two_most_urgent_providers():
    """With more providers than lines, only the most constrained two stay."""
    view = TrackerView(
        providers=(
            _provider("a", "A", (_window("session", "5H", 90),)),
            _provider("b", "B", (_window("session", "5H", 20),)),
            _provider("c", "C", (_window("session", "5H", 60),)),
        ),
        compact_text="",
        token_totals={},
    )

    columns = widget._render_taskbar_columns(view, {}, max_providers=2)

    assert [column.name for column in columns] == ["B", "C"]


def test_taskbar_row_keeps_provider_order_when_space_is_tight(monkeypatch):
    monkeypatch.setattr(widget, "_measure_taskbar_text", lambda text, _size: len(text))
    columns = (
        widget.TaskbarColumn("ChatGPT", (255, 255, 255), ("5H 100%", "W 99%")),
        widget.TaskbarColumn("OpenCode Go", (255, 255, 255), ("5H 75%", "W 72%", "M 86%")),
    )

    full, full_width = widget._taskbar_row_layout(columns)
    compact, compact_width = widget._taskbar_row_layout(columns, full_width - 1)
    names, names_width = widget._taskbar_row_layout(columns, 13)

    assert [text for text, _ in full] == ["ChatGPT  5H 100% · W 99%", "OpenCode Go  5H 75% · W 72% · M 86%"]
    assert [text for text, _ in compact] == ["ChatGPT  5H 100% · W 99%", "OpenCode Go  5H 75% · W 72%"]
    assert [text for text, _ in names] == ["ChatGPT", "OpenCode Go"]
    assert names_width < compact_width < full_width

    blocks = widget._taskbar_row_blocks(columns, 120, 48, "left")
    assert [block[0] for block in blocks] == ["ChatGPT", "5H 100% · W 99%", "OpenCode Go", "5H 75% · W 72% · M 86%"]
    assert blocks[0][3] == 8 and blocks[2][3] == 24
    assert blocks[0][2] == blocks[2][2]
    assert blocks[1][2] == blocks[3][2]
    third = columns + (widget.TaskbarColumn("Third", (255, 255, 255), ("5H 50%",)),)
    blocks = widget._taskbar_row_blocks(third, 200, 48, "left")
    assert blocks[4][3] == blocks[0][3]
    assert blocks[4][2] >= blocks[1][2] + blocks[1][4] + widget.TASKBAR_PROVIDER_GAP
    assert blocks[4][2] >= blocks[3][2] + blocks[3][4] + widget.TASKBAR_PROVIDER_GAP


def test_horizontal_position_keeps_fixed_reserve_without_notification_area():
    """Explorer transitions retain a 230 px tray reserve on the right."""
    assert widget._taskbar_overlay_position(
        (0, 1032, 1920, 1080),
        460,
        None,
    ) == (1230, 1032, 460, 48)


def test_horizontal_position_ignores_notification_area_outside_taskbar():
    """A rectangle extending beyond the taskbar cannot override the right anchor."""
    assert widget._taskbar_overlay_position(
        (0, 1032, 1920, 1080),
        460,
        (1500, 1032, 2500, 1080),
    ) == (1230, 1032, 460, 48)


def test_notification_area_bounds_discovers_visible_tray_notify_window(monkeypatch):
    """The visible TrayNotifyWnd child supplies the tray boundary."""
    monkeypatch.setattr(
        widget,
        "_window_class_name",
        lambda hwnd: {
            11: "TrayNotifyWnd",
            12: "OtherTaskbarChild",
        }[hwnd],
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            EnumChildWindows=lambda _parent, callback, _data: (
                callback(12, 0),
                callback(11, 0),
                True,
            )[-1],
            IsWindowVisible=lambda hwnd: hwnd == 11,
            GetWindowRect=_rect_reader((3169, 1392, 3440, 1440)),
        ),
    )

    assert widget._taskbar_notification_bounds(99) == (
        3169,
        1392,
        3440,
        1440,
    )


def test_notification_area_bounds_ignores_invalid_geometry(monkeypatch):
    """A zero-sized child cannot move the widget unsafely."""
    monkeypatch.setattr(widget, "_window_class_name", lambda _hwnd: "TrayNotifyWnd")
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            EnumChildWindows=lambda _parent, callback, _data: callback(11, 0),
            IsWindowVisible=lambda _hwnd: True,
            GetWindowRect=_rect_reader((0, 0, 0, 0)),
        ),
    )

    assert widget._taskbar_notification_bounds(99) is None


def test_taskbar_position_rejects_zero_sized_bounds():
    """Transient Explorer geometry must not collapse or move the overlay."""
    assert widget._taskbar_overlay_position((0, 0, 0, 0), 400) is None


def test_reposition_skips_unchanged_valid_position(monkeypatch):
    """Repeated display notifications must not move an already-correct overlay."""
    runtime = _runtime(_view("test"))
    runtime.settings.display = {"width": 460}
    runtime.last_position = (1230, 0, 460, 48)

    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 436,
    )
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=_rect_reader((0, 1032, 1920, 1080)),
            SetWindowPos=lambda *args: set_position_calls.append(args) or 1,
        ),
    )

    assert widget._reposition(100) is True
    assert set_position_calls == []


def test_reposition_uses_taskbar_client_coordinates(monkeypatch):
    """A taskbar child uses coordinates relative to its parent taskbar."""
    runtime = _runtime(_view("test"))
    runtime.settings.display = {"width": 460}

    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 436,
    )
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=_rect_reader((0, 1032, 1920, 1080)),
            SetWindowPos=lambda *args: set_position_calls.append(args) or 1,
        ),
    )

    assert widget._reposition(100) is True
    assert set_position_calls == [
        (
            100,
            None,
            1230,
            0,
            460,
            48,
            widget.SWP_NOZORDER | widget.SWP_NOACTIVATE,
        )
    ]


def test_reposition_uses_current_taskbar_bounds_after_resolution_change(monkeypatch):
    """The taskbar child follows Explorer bounds after resolution changes."""
    runtime = _runtime(_view("test"))
    runtime.settings.display = {"width": 460}

    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 436,
    )
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetClientRect=_rect_reader((0, 0, 2560, 64)),
            GetWindowRect=_rect_reader((0, 1032, 2560, 1096)),
            SetWindowPos=lambda *args: set_position_calls.append(args) or 1,
        ),
    )

    assert widget._reposition(100) is True
    assert set_position_calls == [
        (
            100,
            None,
            1870,
            0,
            460,
            64,
            widget.SWP_NOZORDER | widget.SWP_NOACTIVATE,
        )
    ]


def test_reposition_uses_dynamic_notification_boundary_in_client_coordinates(monkeypatch):
    """The tray bounds convert to stable taskbar-child coordinates."""
    runtime = _runtime(_view("test"))
    runtime.settings.display = {"width": 460}

    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 436,
    )
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetClientRect=_rect_reader((0, 0, 1920, 48)),
            GetWindowRect=_rect_reader((1000, 1032, 2920, 1080)),
            ScreenToClient=lambda _h, point: (
                setattr(point._obj, "x", point._obj.x - 1000)
                or setattr(point._obj, "y", point._obj.y - 1032)
                or 1
            ),
            SetWindowPos=lambda *args: set_position_calls.append(args) or 1,
        ),
    )
    monkeypatch.setattr(
        widget,
        "_taskbar_notification_bounds",
        lambda _taskbar: (2569, 1032, 2920, 1080),
    )

    assert widget._reposition(100) is True
    assert set_position_calls == [
        (
            100,
            None,
            1101,
            0,
            460,
            48,
            widget.SWP_NOZORDER | widget.SWP_NOACTIVATE,
        )
    ]


def test_maximized_work_area_does_not_cover_monitor():
    """A maximized app that leaves the taskbar visible must keep Q-Tracker visible."""
    assert widget._rect_covers_monitor(
        (0, 0, 1920, 1032),
        (0, 0, 1920, 1080),
    ) is False


def test_borderless_fullscreen_covers_monitor():
    """A borderless app covering the complete monitor must hide Q-Tracker."""
    assert widget._rect_covers_monitor(
        (0, 0, 1920, 1080),
        (0, 0, 1920, 1080),
    ) is True


def test_fullscreen_tolerates_two_pixel_rounding_only():
    """DPI rounding may miss two pixels, but a larger gap is not fullscreen."""
    monitor = (0, 0, 1920, 1080)

    assert widget._rect_covers_monitor((1, 2, 1918, 1079), monitor) is True
    assert widget._rect_covers_monitor((0, 0, 1917, 1080), monitor) is False


def test_foreground_fullscreen_on_taskbar_monitor_is_detected(monkeypatch):
    """A same-monitor borderless foreground window must request hiding."""
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            GetForegroundWindow=lambda: 200,
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            IsIconic=lambda _h: 0,
            GetClassNameW=_class_name_reader("GameWindow"),
            MonitorFromWindow=lambda _h, _flags: 10,
            GetMonitorInfoW=_monitor_info_reader({10: (0, 0, 1920, 1080)}),
            GetWindowRect=_rect_reader((0, 0, 1920, 1080)),
        ),
    )
    monkeypatch.setattr(
        widget,
        "dwmapi",
        SimpleNamespace(DwmGetWindowAttribute=lambda *_: -1),
    )

    assert widget._foreground_fullscreen_on_taskbar_monitor(100) is True


def test_foreground_fullscreen_on_other_monitor_is_ignored(monkeypatch):
    """Fullscreen on another monitor must not hide this taskbar's overlay."""
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            GetForegroundWindow=lambda: 200,
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            IsIconic=lambda _h: 0,
            GetClassNameW=_class_name_reader("GameWindow"),
            MonitorFromWindow=lambda h, _flags: 10 if h == 200 else 20,
            GetMonitorInfoW=_monitor_info_reader(
                {10: (1920, 0, 3840, 1080), 20: (0, 0, 1920, 1080)}
            ),
        ),
    )

    assert widget._foreground_fullscreen_on_taskbar_monitor(100) is False


def test_missing_foreground_window_preserves_visibility_state(monkeypatch):
    """A transient missing foreground handle is unknown, not proof of fullscreen."""
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(GetForegroundWindow=lambda: 0),
    )

    assert widget._foreground_fullscreen_on_taskbar_monitor(100) is None


@pytest.mark.parametrize("class_name", ["Progman", "WorkerW"])
def test_desktop_shell_never_counts_as_fullscreen(monkeypatch, class_name):
    """Clicking the desktop must not be mistaken for a fullscreen application."""
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            GetForegroundWindow=lambda: 200,
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            IsIconic=lambda _h: 0,
            GetClassNameW=_class_name_reader(class_name),
            MonitorFromWindow=lambda _h, _flags: 10,
            GetMonitorInfoW=_monitor_info_reader({10: (0, 0, 1920, 1080)}),
            GetWindowRect=_rect_reader((0, 0, 1920, 1080)),
        ),
    )
    monkeypatch.setattr(
        widget,
        "dwmapi",
        SimpleNamespace(DwmGetWindowAttribute=lambda *_: -1),
    )

    assert widget._foreground_fullscreen_on_taskbar_monitor(100) is False


@pytest.mark.parametrize(
    "process_name",
    ["explorer.exe", "SearchHost.exe", "StartMenuExperienceHost.exe", "ShellExperienceHost.exe"],
)
def test_windows_shell_process_never_counts_as_fullscreen(monkeypatch, process_name):
    """Start/Search shell surfaces must not hide the overlay as fullscreen apps."""
    monkeypatch.setattr(widget, "_window_process_name", lambda _h: process_name)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            GetForegroundWindow=lambda: 200,
            FindWindowW=lambda *_: 300,
            GetClassNameW=_class_name_reader("Windows.UI.Core.CoreWindow"),
            IsWindowVisible=lambda _h: 1,
            IsIconic=lambda _h: 0,
        ),
    )

    assert widget._foreground_fullscreen_on_taskbar_monitor(100) is False


def test_foreground_event_repairs_z_order_without_waiting_for_timer(monkeypatch):
    """A foreground transition must repair taskbar overlap immediately."""
    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "_ensure_overlay_above_taskbar", lambda hwnd: calls.append(hwnd))

    widget._on_win_event(
        0,
        widget.EVENT_SYSTEM_FOREGROUND,
        200,
        0,
        0,
        0,
        0,
    )

    assert calls == [100]


def test_win_event_posts_deferred_repair_after_shell_reorder(monkeypatch):
    """A queued repair must run after the shell finishes its native Z-order change."""
    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_ensure_overlay_above_taskbar",
        lambda hwnd: calls.append(("ensure", hwnd)),
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            PostMessageW=lambda *args: calls.append(("post", args)) or 1,
        ),
    )

    widget._on_win_event(0, widget.EVENT_OBJECT_REORDER, 300, 0, 0, 0, 0)

    assert calls == [
        ("ensure", 100),
        ("post", (100, widget.WM_SHELL_ZORDER_REPAIR, 0, 0)),
    ]


def test_reorder_event_repairs_taskbar_overlap(monkeypatch):
    """The reorder event must repair the taskbar after its Z-order change."""
    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "_ensure_overlay_above_taskbar", lambda hwnd: calls.append(hwnd))

    widget._on_win_event(
        0,
        widget.EVENT_OBJECT_REORDER,
        300,
        0,
        0,
        0,
        0,
    )

    assert calls == [100]


def test_install_shell_event_hook_registers_foreground_callback(monkeypatch):
    """The overlay must subscribe to foreground changes for zero-frame recovery."""
    hook_calls = []
    monkeypatch.setattr(widget, "_winevent_hook", None)
    monkeypatch.setattr(widget, "_reorder_winevent_hook", None)
    monkeypatch.setattr(widget, "_winevent_proc", None)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            SetWinEventHook=lambda *args: hook_calls.append(args) or 55,
        ),
    )

    assert widget._install_shell_event_hook() is True
    assert len(hook_calls) == 2
    assert hook_calls[0][0:2] == (
        widget.EVENT_SYSTEM_FOREGROUND,
        widget.EVENT_SYSTEM_FOREGROUND,
    )
    assert hook_calls[0][2] is None
    assert hook_calls[0][3] is widget._winevent_proc
    assert hook_calls[0][4:] == (0, 0, widget.WINEVENT_OUTOFCONTEXT)
    assert hook_calls[1][0:2] == (
        widget.EVENT_OBJECT_REORDER,
        widget.EVENT_OBJECT_REORDER,
    )


def test_entering_fullscreen_hides_once(monkeypatch):
    """Repeated fullscreen timer ticks must issue only one hide transition."""
    runtime = _runtime(_view("test"))
    show_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_foreground_fullscreen_on_taskbar_monitor",
        lambda _h: True,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            ShowWindow=lambda *args: show_calls.append(args),
        ),
    )

    widget._sync_overlay_visibility(100)
    widget._sync_overlay_visibility(100)

    assert show_calls == [(100, widget.SW_HIDE)]
    assert runtime.overlay_hidden is True


def test_leaving_fullscreen_repositions_and_shows_without_activation(monkeypatch):
    """Returning from fullscreen must restore position without stealing focus."""
    runtime = _runtime(_view("test"))
    runtime.overlay_hidden = True
    calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_foreground_fullscreen_on_taskbar_monitor",
        lambda _h: False,
    )
    monkeypatch.setattr(
        widget,
        "_reposition",
        lambda hwnd: calls.append(("position", hwnd)) or True,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            ShowWindow=lambda hwnd, mode: calls.append(("show", hwnd, mode))
        ),
    )

    widget._sync_overlay_visibility(100)

    assert calls == [
        ("position", 100),
        ("show", 100, widget.SW_SHOWNOACTIVATE),
    ]
    assert runtime.overlay_hidden is False


def test_uncertain_fullscreen_detection_keeps_last_visibility(monkeypatch):
    """A transient Win32 read failure must not flicker a hidden overlay visible."""
    runtime = _runtime(_view("test"))
    runtime.overlay_hidden = True
    show_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_foreground_fullscreen_on_taskbar_monitor",
        lambda _h: None,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            ShowWindow=lambda *args: show_calls.append(args),
        ),
    )

    widget._sync_overlay_visibility(100)

    assert show_calls == []
    assert runtime.overlay_hidden is True


@pytest.mark.parametrize(
    ("taskbar_handle", "taskbar_visible"),
    [(0, 0), (300, 0)],
)
def test_unavailable_taskbar_hides_overlay_once(
    monkeypatch,
    taskbar_handle,
    taskbar_visible,
):
    """The standalone overlay must hide while its taskbar sensor is unavailable."""
    runtime = _runtime(_view("test"))
    runtime.overlay_hidden = False
    show_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: taskbar_handle,
            IsWindowVisible=lambda _h: taskbar_visible,
            ShowWindow=lambda *args: show_calls.append(args),
        ),
    )

    widget._sync_overlay_visibility(100)
    widget._sync_overlay_visibility(100)

    assert show_calls == [(100, widget.SW_HIDE)]
    assert runtime.overlay_hidden is True


def test_visible_taskbar_restores_overlay_without_activation(monkeypatch):
    """A restored taskbar must reposition and show the overlay without taking focus."""
    runtime = _runtime(_view("test"))
    runtime.overlay_hidden = True
    calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_foreground_fullscreen_on_taskbar_monitor",
        lambda _h: False,
    )
    monkeypatch.setattr(
        widget,
        "_reposition",
        lambda hwnd: calls.append(("position", hwnd)) or True,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            ShowWindow=lambda hwnd, mode: calls.append(("show", hwnd, mode)),
        ),
    )

    widget._sync_overlay_visibility(100)

    assert calls == [
        ("position", 100),
        ("show", 100, widget.SW_SHOWNOACTIVATE),
    ]
    assert runtime.overlay_hidden is False


def test_render_segments_preserve_compact_provider_text_order():
    """The alignment refactor must not change which quotas users see or their order."""
    view = TrackerView(
        providers=(
            _provider(
                "codex",
                "Codex",
                (_window("session", "5H", 91), _window("weekly", "W", 94)),
            ),
            _provider("gemini", "Gemini", (_window("pro", "Gemini Pro", 46),)),
        ),
        compact_text="",
        token_totals={},
    )

    segments = widget._render_segments(
        view,
        {"codex": {"color": "#7FE36A"}, "gemini": {"color": "#35C2FF"}},
    )

    assert [segment.text for segment in segments] == [
        "Codex",
        "91%",
        "5H",
        "·",
        "94%",
        "W",
        "│",
        "Gemini",
        "46%",
        "Gemini Pro",
    ]
    assert segments[1].text == "91%"
    assert segments[5].gap_after == 10
    assert segments[-1].gap_after == 0


def test_render_segments_include_antigravity_from_the_cli():
    """AGY CLI buckets are visible once the provider is enabled."""
    view = TrackerView(
        providers=(
            _provider("agy", "Antigravity", (_window("session", "5H", 91),)),
            _provider("codex", "Codex", (_window("weekly", "W", 46),)),
        ),
        compact_text="",
        token_totals={},
    )

    segments = widget._render_segments(view, {})

    assert "Antigravity" in "".join(segment.text for segment in segments)
    assert [segment.text for segment in segments] == [
        "Antigravity",
        "91%",
        "5H",
        "│",
        "Codex",
        "46%",
        "W",
    ]


def test_render_segments_shows_openai_spend_instead_of_a_dash():
    """A credit-cycle provider has no percentages, so its money figure reads out."""
    view = TrackerView(providers=(_openai_provider(),), compact_text="", token_totals={})

    segments = widget._render_segments(view, {})

    assert [segment.text for segment in segments] == ["OpenAI API", "Used $6.39"]


def test_render_segments_include_waiting_text_without_providers():
    """The empty-provider state must enter the same measured alignment pipeline."""
    segments = widget._render_segments(_view(""), {})

    assert [segment.text for segment in segments] == ["Q-Tracker — waiting for data"]
    assert segments[0].gap_after == 0


def test_render_segments_show_reset_countdown_only_for_low_quota():
    """A low quota carries its time-to-reset; a healthy one stays a bare percentage."""
    view = TrackerView(
        providers=(
            _provider(
                "codex",
                "Codex",
                (
                    WindowView(
                        "session", "5H", "5H", 12.0, 88.0,
                        "2026-08-22T14:09:17Z", "1h 57m", "warning",
                    ),
                    WindowView(
                        "weekly", "W", "W", 94.0, 6.0,
                        "2026-08-26T11:22:25Z", "3d 23h", "normal",
                    ),
                ),
            ),
        ),
        compact_text="",
        token_totals={},
    )

    segments = widget._render_segments(view, {"codex": {"color": "#35C2FF"}})

    assert [segment.text for segment in segments] == [
        "Codex",
        "12%",
        "5H",
        "·1h57m",
        "·",
        "94%",
        "W",
    ]
    assert segments[-1].gap_after == 0


def test_render_segments_can_omit_reset_countdowns():
    """Compact mode must drop countdowns so quotas still fit narrow overlays."""
    view = TrackerView(
        providers=(
            _provider(
                "codex",
                "Codex",
                (
                    WindowView(
                        "session", "5H", "5H", 9.0, 91.0,
                        "2026-08-22T14:09:17Z", "1h 57m", "critical",
                    ),
                ),
            ),
        ),
        compact_text="",
        token_totals={},
    )

    segments = widget._render_segments(
        view, {"codex": {"color": "#35C2FF"}}, include_countdown=False
    )

    assert [segment.text for segment in segments] == ["Codex", "9%", "5H"]


def test_overlay_position_shrinks_to_desired_content_width():
    """The overlay must hug its content instead of reserving a fixed 460 px."""
    assert widget._taskbar_overlay_position(
        (0, 1032, 1920, 1080),
        460,
        desired_width=300,
    ) == (1390, 1032, 300, 48)


def test_overlay_position_clamps_desired_width_and_keeps_floor():
    """Desired width grows up to the auto-size ceiling but never below the floor."""
    assert widget._taskbar_overlay_position(
        (0, 1032, 1920, 1080),
        460,
        desired_width=5_000,
    ) == (970, 1032, 720, 48)
    assert widget._taskbar_overlay_position(
        (0, 1032, 1920, 1080),
        460,
        desired_width=100,
    ) == (1450, 1032, 240, 48)
    narrow = widget._taskbar_overlay_position(
        (0, 1032, 800, 1080),
        460,
        desired_width=5_000,
    )

    assert narrow[2] == min(720, 500)
    assert narrow[0] == 70


def test_reposition_flags_compact_when_content_exceeds_space(monkeypatch):
    """Countdowns drop to compact mode only when the full text cannot fit."""
    runtime = _runtime(_view("test"))
    runtime.settings.display = {"width": 460}
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 900 if include_countdown else 300,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=_rect_reader((0, 1032, 1920, 1080)),
            SetWindowPos=lambda *args: set_position_calls.append(args) or 1,
        ),
    )

    assert widget._reposition(100) is True
    assert runtime.compact_countdowns is True
    assert set_position_calls[0][2:6] == (970, 0, 720, 48)


def test_reposition_keeps_full_mode_when_content_fits(monkeypatch):
    """Fitting content must keep countdowns visible and size the window to it."""
    runtime = _runtime(_view("test"))
    runtime.settings.display = {"width": 460}
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 436,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=_rect_reader((0, 1032, 1920, 1080)),
            SetWindowPos=lambda *args: set_position_calls.append(args) or 1,
        ),
    )

    assert widget._reposition(100) is True
    assert runtime.compact_countdowns is False
    assert set_position_calls[0][2:6] == (1230, 0, 460, 48)


def test_shell_timer_rechecks_geometry_without_moving_unchanged_window(monkeypatch):
    """Shell checks may recalculate geometry but must not move an unchanged child."""
    current = _view("same")
    reposition_calls = []
    set_position_calls = []
    visibility_syncs = []
    z_order_syncs = []
    monkeypatch.setattr(widget, "_runtime", _runtime(current, ticks=4))
    monkeypatch.setattr(widget, "build_tracker_view", lambda *_: current)
    monkeypatch.setattr(widget, "_reposition", lambda hwnd: reposition_calls.append(hwnd))
    monkeypatch.setattr(
        widget,
        "_sync_overlay_visibility",
        lambda hwnd: visibility_syncs.append(hwnd),
    )
    monkeypatch.setattr(
        widget,
        "_ensure_overlay_above_taskbar",
        lambda hwnd: z_order_syncs.append(hwnd),
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            SetWindowPos=lambda *args: set_position_calls.append(args),
            DefWindowProcW=lambda *_: -1,
        ),
    )

    assert widget._wnd_proc(100, widget.WM_TIMER, widget.SHELL_SYNC_TIMER_ID, 0) == 0
    assert visibility_syncs == [100]
    assert z_order_syncs == [100]
    assert reposition_calls == [100]
    assert set_position_calls == []


def test_shell_timer_repositions_visible_child_after_taskbar_layout_change(monkeypatch):
    """The child must refresh geometry because display broadcasts can skip child windows."""
    current = _view("same")
    reposition_calls = []
    monkeypatch.setattr(widget, "_runtime", _runtime(current, ticks=4))
    monkeypatch.setattr(widget, "_sync_overlay_visibility", lambda _hwnd: None)
    monkeypatch.setattr(
        widget,
        "_reposition",
        lambda hwnd: reposition_calls.append(hwnd) or True,
    )
    monkeypatch.setattr(
        widget,
        "_ensure_overlay_above_taskbar",
        lambda _hwnd: True,
    )
    monkeypatch.setattr(widget, "u32", SimpleNamespace(DefWindowProcW=lambda *_: -1))

    assert widget._wnd_proc(100, widget.WM_TIMER, widget.SHELL_SYNC_TIMER_ID, 0) == 0
    assert reposition_calls == [100]


def test_shell_timer_repairs_presentation_without_loading_quota(monkeypatch):
    """Fast shell checks must not turn into high-frequency state loads."""
    current = _view("same")
    runtime = _runtime(current, ticks=4)
    calls = []
    runtime.store = SimpleNamespace(load=lambda: calls.append("load") or {})
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "_sync_overlay_visibility",
        lambda hwnd: calls.append(("visibility", hwnd)),
    )
    monkeypatch.setattr(
        widget,
        "_ensure_overlay_above_taskbar",
        lambda hwnd: calls.append(("z-order", hwnd)),
    )
    monkeypatch.setattr(
        widget,
        "_reposition",
        lambda hwnd: calls.append(("position", hwnd)) or True,
    )
    monkeypatch.setattr(
        widget,
        "build_tracker_view",
        lambda *_: calls.append("view") or current,
    )
    monkeypatch.setattr(widget, "u32", SimpleNamespace(DefWindowProcW=lambda *_: -1))

    assert widget._wnd_proc(100, widget.WM_TIMER, widget.SHELL_SYNC_TIMER_ID, 0) == 0
    assert calls == [("visibility", 100), ("position", 100), ("z-order", 100)]
    assert runtime.ticks == 4


def test_data_timer_refreshes_quota_without_shell_sync(monkeypatch):
    """The configurable data tick must not duplicate presentation checks."""
    current = _view("same")
    calls = []
    monkeypatch.setattr(widget, "_runtime", _runtime(current, ticks=4))
    monkeypatch.setattr(
        widget,
        "build_tracker_view",
        lambda *_: calls.append("view") or current,
    )
    monkeypatch.setattr(
        widget,
        "_sync_overlay_visibility",
        lambda _hwnd: calls.append("visibility"),
    )
    monkeypatch.setattr(
        widget,
        "_ensure_overlay_above_taskbar",
        lambda _hwnd: calls.append("z-order"),
    )
    monkeypatch.setattr(widget, "u32", SimpleNamespace(DefWindowProcW=lambda *_: -1))

    assert widget._wnd_proc(100, widget.WM_TIMER, widget.DATA_REFRESH_TIMER_ID, 0) == 0
    assert calls == ["view"]
    assert widget._runtime.ticks == 5


def test_close_stops_both_window_timers(monkeypatch):
    """Closing the overlay must not leave either timer registered."""
    calls = []
    monkeypatch.setattr(widget, "_runtime", _runtime(_view("same")))
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            KillTimer=lambda *args: calls.append(("kill", args)),
            DestroyWindow=lambda hwnd: calls.append(("destroy", hwnd)),
            DefWindowProcW=lambda *_: -1,
        ),
    )

    assert widget._wnd_proc(100, widget.WM_CLOSE, 0, 0) == 0
    assert calls == [
        ("kill", (100, widget.DATA_REFRESH_TIMER_ID)),
        ("kill", (100, widget.SHELL_SYNC_TIMER_ID)),
        ("destroy", 100),
    ]


def test_z_order_repair_raises_overlay_when_taskbar_is_above(monkeypatch):
    """A visible taskbar above the overlay must trigger one non-activating raise."""
    calls = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            GetWindow=lambda hwnd, _command: 300 if hwnd == 100 else 0,
            SetWindowPos=lambda *args: calls.append(args) or 1,
        ),
    )

    assert widget._ensure_overlay_above_taskbar(100) is True
    assert calls == [
        (
            100,
            widget.HWND_TOPMOST,
            0,
            0,
            0,
            0,
            widget.SWP_NOMOVE | widget.SWP_NOSIZE | widget.SWP_NOACTIVATE,
        )
    ]


def test_z_order_repair_skips_when_taskbar_is_not_above(monkeypatch):
    """A correctly ordered overlay must not cause periodic compositor churn."""
    calls = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            GetWindow=lambda *_: 0,
            SetWindowPos=lambda *args: calls.append(args),
        ),
    )

    assert widget._ensure_overlay_above_taskbar(100) is True
    assert calls == []


def test_child_z_order_repair_moves_widget_to_top_of_taskbar_band(monkeypatch):
    """A shell child reorder must be repaired within Shell_TrayWnd siblings."""
    calls = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 300,
            IsWindowVisible=lambda _h: 1,
            GetParent=lambda _h: 300,
            GetWindow=lambda _h, _command: 301,
            SetWindowPos=lambda *args: calls.append(args) or 1,
        ),
    )

    assert widget._ensure_overlay_above_taskbar(100) is True
    assert calls == [
        (
            100,
            widget.HWND_TOP,
            0,
            0,
            0,
            0,
            widget.SWP_NOMOVE | widget.SWP_NOSIZE | widget.SWP_NOACTIVATE,
        )
    ]


def test_changed_view_invalidates_without_background_erase(monkeypatch):
    """A quota update must not expose a transparent frame before repainting."""
    current = _view("old")
    changed = _view("new")
    invalidate_calls = []
    monkeypatch.setattr(widget, "_runtime", _runtime(current))
    monkeypatch.setattr(widget, "build_tracker_view", lambda *_: changed)
    monkeypatch.setattr(widget, "_sync_overlay_visibility", lambda _hwnd: None)
    monkeypatch.setattr(widget, "_ensure_overlay_above_taskbar", lambda _hwnd: True)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            InvalidateRect=lambda *args: invalidate_calls.append(args),
            DefWindowProcW=lambda *_: -1,
        ),
    )

    assert widget._wnd_proc(100, widget.WM_TIMER, widget.DATA_REFRESH_TIMER_ID, 0) == 0
    assert widget._runtime.view is changed
    assert invalidate_calls == [(100, None, 0)]


def test_taskbar_overlay_is_a_layered_explorer_taskbar_child(monkeypatch):
    """The child attaches without registering itself as a ReBar toolbar."""
    captured = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(CreateWindowExW=lambda *args: captured.append(args) or 321),
    )

    result = widget._create_taskbar_child(11, "TrackerClass", 400, 99)

    assert result == 321
    assert captured[0][8] == 99
    assert captured[0][1] == "TrackerClass"
    assert captured[0][3] & widget.WS_CHILD
    assert not (captured[0][3] & widget.WS_POPUP)
    assert captured[0][3] & widget.WS_CLIPCHILDREN
    assert captured[0][3] & widget.WS_CLIPSIBLINGS
    assert captured[0][0] & widget.WS_EX_NOACTIVATE
    assert captured[0][0] & widget.WS_EX_LAYERED
    assert captured[0][0] & widget.WS_EX_TOPMOST


def test_create_window_stops_when_taskbar_owner_is_missing(monkeypatch):
    """A missing Explorer taskbar must not recreate the unstable standalone popup."""
    create_calls = []
    monkeypatch.setattr(
        widget,
        "_runtime",
        SimpleNamespace(
            hwnd=None,
            settings=SimpleNamespace(display={"width": 400, "update_interval_ms": 1_000}),
        ),
    )
    monkeypatch.setattr(widget, "_background_brush", None)
    monkeypatch.setattr(widget, "_wndproc_ref", None)
    monkeypatch.setattr(widget, "_reposition", lambda *_: None)
    monkeypatch.setattr(widget, "k32", SimpleNamespace(GetModuleHandleW=lambda *_: 11))
    monkeypatch.setattr(widget, "g32", SimpleNamespace(CreateSolidBrush=lambda *_: 22))
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 0,
            LoadCursorW=lambda *_: 33,
            RegisterClassExW=lambda *_: 1,
            CreateWindowExW=lambda *args: create_calls.append(args) or 321,
            SetLayeredWindowAttributes=lambda *_: 1,
            SetTimer=lambda *_: 1,
            ShowWindow=lambda *_: 1,
            UpdateWindow=lambda *_: 1,
        ),
    )

    assert widget._create_window(max_retries=1, retry_delay=0) is False
    assert create_calls == []


def _codex_view_with_both_windows() -> TrackerView:
    session = WindowView("session", "5H", "5H", 90.0, 10.0, None, "2h 30m", "normal")
    weekly = WindowView("weekly", "Weekly", "W", 80.0, 20.0, None, "6d 2h", "normal")
    provider = _provider("codex", "Codex", (session, weekly))
    return TrackerView(
        providers=(provider,),
        compact_text="",
        token_totals={},
    )


def test_render_segments_include_both_codex_windows():
    """The native overlay must render the 5-hour quota next to the weekly one."""
    view = TrackerView(
        providers=(
            _provider(
                "codex",
                "Codex",
                (
                    _window("session", "5H", 90),
                    _window("weekly", "W", 80),
                ),
            ),
        ),
        compact_text="",
        token_totals={},
    )

    segments = widget._render_segments(view, {"codex": {"color": "#7FE36A"}})
    texts = [segment.text for segment in segments]

    assert texts == ["Codex", "90%", "5H", "·", "80%", "W"]


def test_compact_mode_drops_countdowns_before_dropping_codex_windows():
    """Space pressure removes countdown suffixes first, never a whole window."""
    session = WindowView("session", "5H", "5H", 15.0, 85.0, None, "2h 30m", "warning")
    weekly = WindowView("weekly", "Weekly", "W", 8.0, 92.0, None, "6d 2h", "critical")
    view = TrackerView(
        providers=(_provider("codex", "Codex", (session, weekly)),),
        compact_text="",
        token_totals={},
    )

    full = widget._render_segments(view, {}, include_countdown=True)
    compact = widget._render_segments(view, {}, include_countdown=False)

    full_texts = "".join(segment.text for segment in full)
    compact_texts = "".join(segment.text for segment in compact)
    assert "·2h30m" in full_texts and "·6d2h" in full_texts
    for label in ("15%", "8%"):
        assert label in compact_texts
    assert "·2h30m" not in compact_texts and "·6d2h" not in compact_texts


def test_render_segments_hide_countdown_for_healthy_quota():
    """Reset time only appears once a quota is low enough to matter."""
    texts = "".join(
        segment.text for segment in widget._render_segments(_codex_view_with_both_windows(), {})
    )

    assert "90%" in texts and "80%" in texts
    assert "2h30m" not in texts and "6d2h" not in texts


def test_render_segments_honors_configured_window_map():
    """Settings-driven selection must reach the native overlay renderer."""
    segments = widget._render_segments(
        _codex_view_with_both_windows(),
        {},
        taskbar_window_map={"codex": ("weekly",)},
    )
    texts = "".join(segment.text for segment in segments)

    assert "80%" in texts and "W" in texts
    assert "90%" not in texts and "5H" not in texts


def test_create_window_registers_data_and_shell_timers(monkeypatch):
    """Creation must schedule fast shell checks separately from data refreshes."""
    timer_calls = []
    monkeypatch.setattr(
        widget,
        "_runtime",
        SimpleNamespace(
            hwnd=None,
            settings=SimpleNamespace(display={"width": 400, "update_interval_ms": 1_000}),
        ),
    )
    monkeypatch.setattr(widget, "_background_brush", None)
    monkeypatch.setattr(widget, "_wndproc_ref", None)
    monkeypatch.setattr(widget, "_reposition", lambda *_: True)
    monkeypatch.setattr(widget, "k32", SimpleNamespace(GetModuleHandleW=lambda *_: 11))
    monkeypatch.setattr(widget, "g32", SimpleNamespace(CreateSolidBrush=lambda *_: 22))
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=lambda _h, rect: (
                setattr(rect._obj, "left", 0)
                or setattr(rect._obj, "top", 1032)
                or setattr(rect._obj, "right", 1920)
                or setattr(rect._obj, "bottom", 1080)
                or 1
            ),
            LoadCursorW=lambda *_: 33,
            RegisterClassExW=lambda *_: 1,
            CreateWindowExW=lambda *_: 321,
            SetLayeredWindowAttributes=lambda *_: 1,
            SetTimer=lambda *args: timer_calls.append(args) or args[1],
            ShowWindow=lambda *_: 1,
            UpdateWindow=lambda *_: 1,
        ),
    )

    assert widget._create_window(max_retries=1, retry_delay=0) is True
    assert timer_calls == [
        (321, widget.DATA_REFRESH_TIMER_ID, 1_000, None),
        (321, widget.SHELL_SYNC_TIMER_ID, 10, None),
    ]


def test_run_taskbar_sets_reconnect_timer_when_initial_window_creation_fails(monkeypatch):
    """The thread timer must survive until Explorer creates its taskbar."""
    timer_calls = []
    messages = [SimpleNamespace(message=123)]

    def fake_get_message(msg_ptr, *_args):
        if messages:
            msg = messages.pop(0)
            getattr(msg_ptr, "_obj", msg_ptr).message = msg.message
            return 1
        return 0

    monkeypatch.setattr(widget, "_create_window", lambda *args, **kwargs: False)
    monkeypatch.setattr(widget, "build_tracker_view", lambda *_: _view("test"))
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            SetTimer=lambda *args: timer_calls.append(("set", args)) or 999,
            KillTimer=lambda *args: timer_calls.append(("kill", args)),
            GetMessageW=fake_get_message,
            TranslateMessage=lambda *_: None,
            DispatchMessageW=lambda *_: None,
        ),
    )

    result = widget.run_taskbar(
        store=SimpleNamespace(load=lambda: {}),
        settings=SimpleNamespace(enabled_providers=()),
        on_open=lambda: None,
        on_refresh=lambda: None,
    )

    assert result == 0
    assert ("set", (None, 0, widget.SHELL_RECONNECT_INTERVAL_MS, None)) in timer_calls
    assert ("kill", (None, 999)) in timer_calls


def test_reconnect_timer_recreates_overlay_after_explorer_restart(monkeypatch):
    """A stale child handle must not prevent attachment to the new taskbar."""
    runtime = _runtime(_view("test"))
    runtime.hwnd = 321
    monkeypatch.setattr(widget, "_runtime", runtime)
    destroyed = []
    created = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            IsWindow=lambda hwnd: hwnd == 321,
            GetParent=lambda _hwnd: 88,
            GetWindow=lambda _hwnd, _command: 88,
            DestroyWindow=lambda hwnd: destroyed.append(hwnd) or 1,
        ),
    )
    monkeypatch.setattr(
        widget,
        "_create_window",
        lambda *args, **kwargs: created.append((args, kwargs)) or True,
    )

    assert widget._ensure_taskbar_window() is True
    assert runtime.hwnd is None
    assert destroyed == [321]
    assert created == [((), {"max_retries": 1, "retry_delay": 0})]


def test_unexpected_overlay_destroy_does_not_quit_message_loop(monkeypatch):
    """Explorer-owned destruction should leave the process alive for reconnect."""
    runtime = _runtime(_view("test"))
    runtime.hwnd = 321
    runtime.shutting_down = False
    quit_calls = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "_uninstall_shell_event_hook", lambda: None)
    monkeypatch.setattr(widget._font_cache, "cleanup", lambda: None)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            PostQuitMessage=lambda code: quit_calls.append(code),
            DefWindowProcW=lambda *_: 0,
        ),
    )

    assert widget._wnd_proc(321, widget.WM_DESTROY, 0, 0) == 0
    assert runtime.hwnd is None
    assert quit_calls == []


def test_reposition_ignores_zero_dimensions(monkeypatch):
    """Repositioning must not collapse the window if taskbar has not finished layout."""
    set_position_calls = []
    monkeypatch.setattr(widget, "_runtime", _runtime(_view("test")))

    monkeypatch.setattr(
        widget,
        "_content_width",
        lambda include_countdown=True: 0,
    )
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=lambda _h, r: setattr(r._obj, "right", 0) or setattr(r._obj, "bottom", 0) or 1,
            SetWindowPos=lambda *args: set_position_calls.append(args),
        ),
    )

    widget._reposition(100)
    assert set_position_calls == []


def test_create_window_retries_when_taskbar_has_zero_geometry(monkeypatch):
    """When Explorer exists but has 0 width or 0 height, create_window must wait."""
    create_calls = []
    monkeypatch.setattr(
        widget,
        "_runtime",
        SimpleNamespace(
            hwnd=None,
            settings=SimpleNamespace(display={"width": 400, "update_interval_ms": 1_000}),
        ),
    )
    monkeypatch.setattr(widget, "_background_brush", None)
    monkeypatch.setattr(widget, "_wndproc_ref", None)
    monkeypatch.setattr(widget, "k32", SimpleNamespace(GetModuleHandleW=lambda *_: 11))
    monkeypatch.setattr(widget, "g32", SimpleNamespace(CreateSolidBrush=lambda *_: 22))
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=lambda _h, r: setattr(r._obj, "right", 0) or setattr(r._obj, "bottom", 0) or 1,
            LoadCursorW=lambda *_: 33,
            RegisterClassExW=lambda *_: 1,
            CreateWindowExW=lambda *args: create_calls.append(args) or 321,
            SetLayeredWindowAttributes=lambda *_: 1,
            SetTimer=lambda *_: 1,
            ShowWindow=lambda *_: 1,
            UpdateWindow=lambda *_: 1,
        ),
    )

    assert widget._create_window(max_retries=1, retry_delay=0) is False
    assert create_calls == []


def test_format_tooltip_text_empty_view():
    """Empty tracker view returns waiting message."""
    view = widget.TrackerView(providers=(), compact_text="", token_totals={})
    text = widget.format_tooltip_text(view)
    assert "Waiting for provider quota data" in text


def test_format_tooltip_text_all_providers_and_resets():
    """Tooltip text contains all provider names, quota windows, and reset times."""
    view = widget.TrackerView(
        providers=(
            _provider(
                "agy",
                "Antigravity",
                (
                    WindowView(
                        "session", "Gemini 5H", "5H", 84.0, 16.0,
                        "2026-10-06T12:33:48Z", "4h 26m", "normal",
                    ),
                    WindowView(
                        "weekly", "Gemini Weekly", "W", 90.0, 10.0,
                        "2026-10-08T01:53:07Z", "1d 17h", "normal",
                    ),
                ),
            ),
            _provider(
                "codex",
                "ChatGPT",
                (
                    WindowView(
                        "session", "5H", "5H", 98.0, 2.0,
                        "2026-10-06T08:13:55Z", "6m", "normal",
                    ),
                    WindowView(
                        "weekly", "Weekly", "W", 100.0, 0.0,
                        "2026-10-13T06:16:24Z", "6d 22h", "normal",
                    ),
                ),
            ),
        ),
        compact_text="",
        token_totals={},
    )
    text = widget.format_tooltip_text(view)
    assert "Antigravity:" in text
    assert "Gemini 5H: 84% left · Resets in 4h 26m" in text
    assert "Gemini Weekly: 90% left · Resets in 1d 17h" in text
    assert "ChatGPT:" in text
    assert "5H: 98% left · Resets in 6m" in text
    assert "Weekly: 100% left · Resets in 6d 22h" in text


def test_update_tooltip_refreshes_custom_flyout(monkeypatch):
    """_update_tooltip repaints and repositions an active custom hover flyout."""
    invalidated = []
    shown = []
    view = widget.TrackerView(
        providers=(
            _provider(
                "agy",
                "Antigravity",
                (
                    WindowView("session", "5H", "5H", 80.0, 20.0, None, "2h", "normal"),
                ),
            ),
        ),
        compact_text="",
        token_totals={},
    )
    runtime = _runtime(view)
    runtime.hwnd = 100
    runtime.popup_hwnd = 200
    runtime.tooltip_active = True
    runtime.tooltip_text = ""
    runtime.tooltip_toolinfo = None
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            InvalidateRect=lambda *args: invalidated.append(args) or 1,
            GetWindowRect=lambda _hwnd, rect: (
                setattr(rect._obj, "left", 1400)
                or setattr(rect._obj, "top", 1032)
                or setattr(rect._obj, "right", 1700)
                or setattr(rect._obj, "bottom", 1080)
                or 1
            ),
        ),
    )
    monkeypatch.setattr(
        widget,
        "_show_flyout",
        lambda hwnd, rect: shown.append((hwnd, rect.left, rect.top)),
    )

    widget._update_tooltip()

    assert "Antigravity:" in runtime.tooltip_text
    assert invalidated == [(200, None, 0)]
    assert shown == [(100, 1400, 1032)]


def test_sync_tooltip_hover_activates_flyout(monkeypatch):
    """A sustained hover shows the translucent custom flyout without activation."""
    positioned = []
    shown = []
    invalidated = []
    alpha_calls = []

    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    runtime.popup_hwnd = 200
    runtime.tooltip_toolinfo = None
    runtime.hover_ticks = 44
    runtime.tooltip_active = False
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "_monitor_for_window", lambda *_: None)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            GetCursorPos=lambda pt: setattr(pt._obj, "x", 1500) or setattr(pt._obj, "y", 1050) or 1,
            GetWindowRect=lambda hwnd, rect: (
                setattr(rect._obj, "left", 1400)
                or setattr(rect._obj, "top", 1032)
                or setattr(rect._obj, "right", 1700)
                or setattr(rect._obj, "bottom", 1080)
                or 1
            ),
            SetWindowPos=lambda *args: positioned.append(args) or 1,
            ShowWindow=lambda *args: shown.append(args) or 1,
            InvalidateRect=lambda *args: invalidated.append(args) or 1,
            UpdateWindow=lambda *_: 1,
            SetLayeredWindowAttributes=lambda *args: alpha_calls.append(args) or 1,
            GetDC=lambda *_: 0,
            ReleaseDC=lambda *_: 1,
        ),
    )

    widget._sync_tooltip_hover(100)

    assert runtime.tooltip_active is True
    assert positioned and positioned[0][0] == 200
    assert positioned[0][-1] == (widget.SWP_NOACTIVATE | widget.SWP_SHOWWINDOW)
    assert shown == [(200, widget.SW_SHOWNOACTIVATE)]
    assert invalidated == [(200, None, 0)]
    assert alpha_calls[-1][2:] == (widget.FLYOUT_ALPHA, widget.LWA_ALPHA)


def test_sync_tooltip_hover_waits_before_showing_tooltip(monkeypatch):
    """A brief pointer pass does not flash the hover details immediately."""
    sent_messages = []
    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    runtime.popup_hwnd = 200
    runtime.tooltip_toolinfo = widget.TOOLINFOW()
    runtime.hover_ticks = 1
    runtime.tooltip_active = False
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            GetCursorPos=lambda pt: setattr(pt._obj, "x", 1500) or setattr(pt._obj, "y", 1050) or 1,
            GetWindowRect=lambda hwnd, rect: (
                setattr(rect._obj, "left", 1400)
                or setattr(rect._obj, "top", 1032)
                or setattr(rect._obj, "right", 1700)
                or setattr(rect._obj, "bottom", 1080)
                or 1
            ),
            SendMessageW=lambda *args: sent_messages.append(args) or 1,
            GetDC=lambda *_: 0,
        ),
    )

    widget._sync_tooltip_hover(100)

    assert runtime.tooltip_active is False
    assert runtime.hover_ticks == 2
    assert sent_messages == []


def test_init_tooltip_uses_custom_translucent_flyout(monkeypatch):
    """Hover details use a non-activating layered custom shell-style flyout."""
    create_calls = []
    effects = []

    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "k32", SimpleNamespace(GetModuleHandleW=lambda *_: 11))
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            LoadCursorW=lambda *_: 33,
            RegisterClassExW=lambda *_: 1,
            GetParent=lambda *_: 99,
            CreateWindowExW=lambda *args: create_calls.append(args) or 200,
        ),
    )
    monkeypatch.setattr(
        widget,
        "_apply_flyout_visual_effects",
        lambda hwnd: effects.append(hwnd) or True,
    )

    widget._init_tooltip(100)

    assert create_calls[0][1] == "QTrackerHoverFlyoutV2"
    ex_style = create_calls[0][0]
    assert ex_style & widget.WS_EX_LAYERED
    assert ex_style & widget.WS_EX_NOACTIVATE
    assert ex_style & widget.WS_EX_TOPMOST
    assert not ex_style & widget.WS_EX_TRANSPARENT
    assert create_calls[0][2] is None
    assert create_calls[0][3] == widget.WS_POPUP
    assert create_calls[0][8] == 99
    assert effects == [200]
    assert runtime.popup_hwnd == 200
    assert runtime.tooltip_hwnd == 200
    assert runtime.tooltip_toolinfo is None
    assert runtime.tooltip_active is False
    assert "Q-Tracker" in runtime.tooltip_text


def test_build_flyout_lines_highlights_each_imminent_reset():
    """Reset details within an hour get a bold accent; distant ones stay normal."""
    view = widget.TrackerView(
        providers=(
            _provider(
                "codex",
                "ChatGPT",
                (
                    WindowView("session", "5H", "5H", 80.0, 20.0, None, "6m", "normal"),
                    WindowView("weekly", "Weekly", "W", 95.0, 5.0, None, "6d 22h", "normal"),
                ),
            ),
        ),
        compact_text="",
        token_totals={},
    )

    lines = widget._build_flyout_lines(view, {})
    imminent = next(line for line in lines if "5H: 80%" in line.text)
    distant = next(line for line in lines if "Weekly: 95%" in line.text)

    assert imminent.is_bold is True
    assert imminent.is_highlighted is True
    assert distant.is_bold is False
    assert distant.is_highlighted is False


def _openai_provider() -> ProviderView:
    return ProviderView(
        provider_id="openai_platform",
        display_name="OpenAI API",
        status="ok",
        indicator="",
        compact_text="OpenAI API Used $6.39",
        windows=(),
        source="openai_platform_api",
        observed_at=None,
        refreshed_at=None,
        age_text="just now",
        plan="unknown",
        message="",
        billing={
            "credit": {
                "status": "estimated",
                "allowance_usd": 31.0,
                "used_usd": 6.39,
                "cycle_start": "2026-10-22T00:00:00+07:00",
                "cycle_end": "2026-11-22T00:00:00+07:00",
                "basis": "official_cycle_costs",
            }
        },
    )


def test_flyout_shows_antigravity_and_the_openai_spend():
    """The dashboard includes AGY CLI rows alongside credit spend."""
    view = TrackerView(
        providers=(
            _provider("agy", "Antigravity", (_window("session", "5H", 91),)),
            _openai_provider(),
        ),
        compact_text="",
        token_totals={},
    )

    texts = [line.text for line in widget._build_flyout_lines(view, {}, startup_enabled=False)]

    assert any("Antigravity" in text for text in texts)
    assert any(text.startswith("Used $6.39") for text in texts)


def test_flyout_ends_with_the_right_click_actions():
    """Every command that used to need a right click is reachable in the flyout."""
    view = TrackerView(
        providers=(_provider("codex", "ChatGPT", (_window("session", "5H", 91),)),),
        compact_text="",
        token_totals={},
    )

    lines = widget._build_flyout_lines(view, {}, startup_enabled=True)

    actions = [line for line in lines if line.action]
    assert [line.action for line in actions] == [
        "refresh",
        "opencode_usage",
        "startup",
        "exit",
    ]
    startup = next(line for line in actions if line.action == "startup")
    assert startup.text == "Start with Windows: On"
    assert lines.index(startup) < len(lines) - 1


def test_flyout_layout_and_measurement_agree():
    """The click map must be built from the same rows the painter measured."""
    lines = widget._build_flyout_lines(
        TrackerView(providers=(), compact_text="", token_totals={}), {}, startup_enabled=False
    )
    _width, height = widget._measure_flyout_size(lines)
    rows = widget._flyout_layout(lines, 460)

    assert rows[0][1] == 16
    assert rows[-1][3] + 16 == height


def _packed(x: int, y: int) -> int:
    return (y << 16) | (x & 0xFFFF)


def test_flyout_click_runs_the_matching_command(monkeypatch):
    """A click inside an action row dispatches exactly that command."""
    refreshes = []
    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    runtime.flyout_hits = ((22, 400, 400, 430, "refresh"),)
    runtime.flyout_hover = ""
    runtime.on_refresh = lambda: refreshes.append(True)
    posts = []
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            InvalidateRect=lambda *args: 1,
            PostMessageW=lambda *args: posts.append(args) or 1,
            DefWindowProcW=lambda *args: 0,
        ),
    )

    assert widget._flyout_wnd_proc(200, widget.WM_LBUTTONUP, 0, _packed(100, 410)) == 0
    assert refreshes == [True]
    assert posts == []

    assert widget._flyout_wnd_proc(200, widget.WM_LBUTTONUP, 0, _packed(100, 12)) == 0
    assert refreshes == [True]

    assert widget._flyout_wnd_proc(200, widget.WM_MOUSEMOVE, 0, _packed(100, 410)) == 0
    assert runtime.flyout_hover == "refresh"


def test_flyout_exit_closes_the_overlay(monkeypatch):
    posts = []
    runtime = _runtime(_view("test"))
    runtime.hwnd = 100
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(PostMessageW=lambda *args: posts.append(args) or 1),
    )

    widget._run_command("exit")

    assert posts[0][1] == widget.WM_CLOSE


def test_run_command_refreshes_after_saving_a_key(monkeypatch):
    refreshes = []
    runtime = _runtime(_view("test"))
    runtime.on_refresh = lambda: refreshes.append(True)
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr("openai_credentials.configure_gui", lambda parent=None: True)

    widget._run_command("configure_openai")

    assert refreshes == [True]


def test_native_tooltip_custom_draw_replaces_item_text(monkeypatch):
    """The native tooltip keeps its shell chrome while custom rows can be emphasized."""
    runtime = _runtime(_view("test"))
    runtime.tooltip_hwnd = 200
    monkeypatch.setattr(widget, "_runtime", runtime)
    drawn = []
    monkeypatch.setattr(widget, "_draw_tooltip_content", lambda hdc, rect: drawn.append((hdc, rect)))
    draw = widget.NMTTCUSTOMDRAW()
    draw.nmcd.hdr.hwndFrom = 200
    draw.nmcd.hdr.code = widget.NM_CUSTOMDRAW
    draw.nmcd.dwDrawStage = widget.CDDS_PREPAINT
    draw.nmcd.hdc = 300
    draw.nmcd.rc = widget.wintypes.RECT(0, 0, 420, 160)
    pointer = widget.ctypes.addressof(draw)

    assert widget._wnd_proc(widget.HWND(100), widget.WM_NOTIFY, 0, pointer) == widget.CDRF_NOTIFYITEMDRAW
    draw.nmcd.dwDrawStage = widget.CDDS_ITEMPREPAINT
    assert widget._wnd_proc(widget.HWND(100), widget.WM_NOTIFY, 0, pointer) == widget.CDRF_SKIPDEFAULT
    assert drawn[0][0] == 300
    assert (drawn[0][1].left, drawn[0][1].top, drawn[0][1].right, drawn[0][1].bottom) == (0, 0, 420, 160)


def test_start_menu_temporarily_hiding_tray_does_not_shift_overlay(monkeypatch):
    """The Start animation must not change the overlay's known safe right edge."""
    runtime = _runtime(_view("stable"))
    runtime.settings.display = {"width": 460}
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "_content_width", lambda include_countdown=True: 409)
    shown = [True]
    calls = []
    monkeypatch.setattr(
        widget,
        "_taskbar_notification_bounds",
        lambda _h: (3151, 1392, 3440, 1440) if shown[0] else None,
    )
    monkeypatch.setattr(widget, "_taskbar_primary_controls_bounds", lambda _h: None)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=_rect_reader((0, 1392, 3440, 1440)),
            SetWindowPos=lambda *args: calls.append(args) or 1,
        ),
    )
    assert widget._reposition(100) is True
    anchor = runtime.last_position
    assert len(calls) == 1
    shown[0] = False
    assert widget._reposition(100) is True
    assert runtime.last_position == anchor
    assert len(calls) == 1


def test_cached_tray_boundary_invalidates_on_display_change(monkeypatch):
    """Do not reuse stale notification geometry after a resolution change."""
    runtime = _runtime(_view("stable"))
    runtime.settings.display = {"width": 460}
    monkeypatch.setattr(widget, "_runtime", runtime)
    monkeypatch.setattr(widget, "_content_width", lambda include_countdown=True: 409)
    bounds = [[0, 1392, 3440, 1440]]
    shown = [True]
    calls = []
    def get_rect(_hwnd, ptr):
        rect = ptr._obj
        rect.left, rect.top, rect.right, rect.bottom = bounds[0]
        return 1
    monkeypatch.setattr(
        widget,
        "_taskbar_notification_bounds",
        lambda _h: (3151, 1392, 3440, 1440) if shown[0] else None,
    )
    monkeypatch.setattr(widget, "_taskbar_primary_controls_bounds", lambda _h: None)
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            GetWindowRect=get_rect,
            SetWindowPos=lambda *args: calls.append(args) or 1,
        ),
    )
    assert widget._reposition(100) is True
    shown[0] = False
    bounds[0] = [0, 1032, 1920, 1080]
    assert widget._reposition(100) is True
    assert len(calls) == 2
    assert calls[1][2] + calls[1][4] <= 1920 - widget.TASKBAR_RIGHT_RESERVE


def test_taskbar_child_stays_attached_without_recreating(monkeypatch):
    """The taskbar child survives reconnect checks while its parent lives."""
    runtime = _runtime(_view("stable"))
    runtime.hwnd = 321
    monkeypatch.setattr(widget, "_runtime", runtime)
    calls = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            IsWindow=lambda h: h == 321,
            GetParent=lambda _h: 99,
            GetWindow=lambda h, cmd: 0,
            DestroyWindow=lambda *_: calls.append("destroy"),
        ),
    )
    monkeypatch.setattr(
        widget,
        "_create_window",
        lambda **kwargs: calls.append("create"),
    )
    assert widget._ensure_taskbar_window() is True
    assert runtime.hwnd == 321
    assert calls == []


def test_taskbar_owned_popup_does_not_restack_as_child(monkeypatch):
    """Owned popup must not be reordered among Explorer's child widgets."""
    calls = []
    monkeypatch.setattr(
        widget,
        "u32",
        SimpleNamespace(
            FindWindowW=lambda *_: 99,
            IsWindowVisible=lambda *_: True,
            GetParent=lambda *_: 99,
            GetWindow=lambda _hwnd, cmd: 99 if cmd == widget.GW_OWNER else 0,
            SetWindowPos=lambda *args: calls.append(args) or True,
        ),
    )
    assert widget._ensure_overlay_above_taskbar(321) is True
    assert calls == []
