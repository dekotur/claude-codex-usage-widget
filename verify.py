"""Runnable acceptance checks. --show-desktop temporarily changes foreground windows."""

import argparse
import ctypes as c
import gc
import json
import math
import os
import platform
import subprocess
import sys
import tempfile
import time
import tkinter as tk
import uuid
import winreg
from concurrent.futures import Future, ThreadPoolExecutor
from ctypes import wintypes as w
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import font
from unittest.mock import patch

import desktop
from providers import (PROVIDERS, VPN_DEFAULTS, Quota, Reading, ResetCredit, ResetCredits, SourceError, antigravity_reading, claude_reading,
                       check_ipv4, claude_live, codex_reading, fetch, grok_reading, now, vpn_settings)
from widget import BACKGROUND, COLUMNS, HEIGHT, WIDTH, WINDOW_TITLE, State, Widget, autostart, cell, load_settings, row_cells

VPN_RULES = {**VPN_DEFAULTS, "enabled": True, "allowed": ["1.1.1.1"], "blocked": ["9.9.9.9"]}
REFERENCE = datetime(2026, 12, 31, 21, 0, tzinfo=timezone.utc)


def updater_isolation():
    from headless_console import run_hidden_desktop

    key = "AGY_CLI_DISABLE_AUTO_UPDATE"
    probe = f"import os; print(os.environ.get('{key}'))"

    def check_child(command, cwd, timeout, **kwargs):
        assert command[1:] == ["usage", "--json"]
        result = run_hidden_desktop([sys.executable, "-c", probe], cwd, timeout, **kwargs)
        assert result.returncode == 0, result.stderr
        assert result.stdout.strip() == expected, f"{service} received {result.stdout.strip()!r}"
        raise SourceError("probe complete")

    with patch.dict(os.environ, {key: "0"}), patch("providers.executable", return_value=sys.executable), \
            patch("headless_console.run_hidden_desktop", side_effect=check_child):
        for service, expected in (("Antigravity", "true"), ("Grok", "0")):
            try:
                fetch(service, {})
            except SourceError as error:
                assert str(error) == "probe complete", error
            else:
                raise AssertionError(f"{service} did not reach the probe")
            assert os.environ[key] == "0"
    print("PASS Only the Antigravity quota process disables automatic updates")


def providers():
    short = {"windowDurationMins": 300, "usedPercent": 100, "resetsAt": 1798751000}
    week = {"windowDurationMins": 10080, "usedPercent": 0}
    codex = codex_reading({"rateLimitsByLimitId": {"codex": {"secondary": short, "primary": week}}})
    assert codex.short.left == 0 and codex.total.left == 100 and codex.short.reset is not None
    other = codex_reading({"rateLimits": {"primary": {"windowDurationMins": 60, "usedPercent": 0}}})
    assert other.short.left is None and other.total.left is None
    print("PASS Codex matches the exact windows and preserves 0% remaining")
    expiry = REFERENCE + timedelta(days=1)
    credits = {"availableCount": 3, "credits": [
        {"status": "available", "title": "Full reset (Weekly + 5 hr)", "expiresAt": int(expiry.timestamp())},
        {"status": "used", "title": "Used reset"},
        {"status": "available", "title": None, "expiresAt": None},
    ]}
    assert codex_reading({"rateLimitResetCredits": credits}).resets == ResetCredits(3, (
        ResetCredit("Full reset (Weekly + 5 hr)", expiry), ResetCredit("Limit reset")))
    for data, expected in ((None, None), ({"availableCount": True}, None),
                           ({"availableCount": 0}, ResetCredits(0)),
                           ({"availableCount": 2, "credits": None}, ResetCredits(2))):
        assert codex_reading({"rateLimitResetCredits": data}).resets == expected
    print("PASS Codex reads the reset count, available types and expiry without inventing a zero")

    def group(name, short, week):
        return {"name": name, "buckets": [{"window": "5h", "remaining_fraction": short},
                                         {"window": "weekly", "remaining_fraction": week}]}

    groups = [group("Gemini", 0.9, 0.007), group("Claude", 0.8, 1)]
    envelope = {"status": "SUCCESS", "command": {"name": "usage", "data": {"groups": groups}}}
    agy = antigravity_reading(envelope)
    assert agy.short.left == 80 and math.isclose(agy.total.left, 0.7)
    assert "Gemini · <1%" in agy.total.detail and "Claude · 100%" in agy.total.detail
    groups.append(group("Missing", False, None))
    agy = antigravity_reading(envelope)
    assert agy.short.left is None and agy.total.left is None
    print("PASS Antigravity uses the lowest remaining group and preserves missing data")

    claude = claude_reading("""Usage
        Current session
        0% used
        Resets 2am (Europe/Istanbul)
        Current week (all models)
        82% used
        Resets Jan 3, 2:30pm (Europe/Istanbul) · day 5 of 7
        Current week (Sonnet only)
        1% used
        """, REFERENCE)
    assert claude.short.left == 100 and claude.total.left == 18
    assert claude.short.reset == REFERENCE + timedelta(hours=2)
    assert claude.total.reset == datetime(2027, 1, 3, 11, 30, tzinfo=timezone.utc)
    assert claude_reading("Current session\nLoading", REFERENCE).short.left is None
    print("PASS Claude selects all models and parses local reset times across New Year")

    prompt = "Claude Code v2.1.357\r\n$"
    count = prompt + "  /usage\r\n[4 suggestions]"
    command = "/usage     Show session cost, plan usage, and activity stats"
    usage = ("Current session · 2x\r\n12% used\r\nResets 2am (Europe/Istanbul)\r\n"
             "Current week (all models) · Up to 2x\r\n42% used\r\nResets Jan 3, 2:30pm (Europe/Istanbul)\r\n"
             "What's contributing to your usage?")
    for screens, keys in [
        ([prompt, command, usage], ["/usage", "\r"]),
        ([prompt, count, count, command, usage], ["/usage", "\x1b[B", "\r"]),
        ([prompt, count, "/usage-credits   Configure usage credits\r\n" + command], ["/usage", "\x1b[B"]),
    ]:
        with patch("headless_console.open_terminal") as opened, patch("providers.now", return_value=REFERENCE):
            terminal = opened.return_value.__enter__.return_value
            terminal.read.side_effect = [("\x1b[2J\x1b[H" + s).encode() for s in screens] + [b""]
            if usage in screens:
                result = claude_live("claude", Path.cwd())
                assert (result.short.left, result.total.left) == (88, 58)
                assert (result.short.reset, result.total.reset) == (claude.short.reset, claude.total.reset)
            else:
                try:
                    claude_live("claude", Path.cwd())
                except SourceError:
                    pass
                else:
                    raise AssertionError("Unexpected Claude command accepted")
            assert [call.args[0] for call in terminal.write.call_args_list] == keys
    print("PASS Claude /usage suggestions, command selection and 2x limits")

    grok = grok_reading({"status": "ok", "period": "weekly", "usedPercent": 91.25,
                         "resetsAt": "2026-12-12T16:15:45Z"})
    assert grok.short.absent and grok.short.left is None and grok.total.left == 8.75
    assert grok.total.reset == datetime(2026, 12, 12, 16, 15, 45, tzinfo=timezone.utc)
    assert grok_reading({"status": "ok", "period": "monthly", "usedPercent": None}).total.left is None
    try:
        grok_reading({"status": "error", "usedPercent": 0})
    except SourceError:
        pass
    else:
        raise AssertionError("A Grok error was accepted as usage")
    print("PASS Grok monthly/weekly quotas and no invented 5-hour quota")


def display_states():
    clean = State(updated=REFERENCE)
    stale = State(updated=REFERENCE, error="offline")
    assert cell(Quota(0), clean, REFERENCE)[0] == "0%"
    assert cell(Quota(0.6), clean, REFERENCE)[0] == "<1%"
    assert cell(Quota(), clean, REFERENCE)[0] == "?"
    assert cell(Quota(absent=True), clean, REFERENCE)[0] == "—"
    assert cell(Quota(53), stale, REFERENCE)[0] == "53%*"
    assert cell(Quota(53, REFERENCE), stale, REFERENCE)[0] == "…"
    assert cell(Quota(53), clean, REFERENCE + timedelta(minutes=31))[0] == "?"
    print("PASS Display distinguishes zero, missing, absent, stale and reset")

    short = Quota(61)
    assert row_cells(State(Reading(short, Quota(0)), REFERENCE), REFERENCE)[0][0] == ""
    assert row_cells(State(Reading(short, Quota(0)), REFERENCE, "offline"), REFERENCE)[0][0] == ""
    assert row_cells(State(Reading(short, Quota(0.1)), REFERENCE), REFERENCE)[0][0] == "61%"
    assert row_cells(State(Reading(short, Quota(0, REFERENCE)), REFERENCE), REFERENCE)[0][0] == "61%"
    print("PASS An exact zero Total hides 5h until Total changes or resets")


def tray_interaction(view):
    u = desktop.user32
    popup = view.popup_window
    icon = view.tray.bounds()
    assert icon and icon.right > icon.left and icon.bottom > icon.top
    assert not u.IsWindowVisible(popup)
    initial = view.point

    def pump(seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            view.root.update()
            time.sleep(0.01)

    def panel(canvas):
        return [(canvas.type(i), canvas.coords(i), canvas.itemcget(i, "fill"),
                 canvas.itemcget(i, "text") if canvas.type(i) == "text" else "")
                for i in canvas.find_all()]

    assert panel(view.canvas) == panel(view.popup_canvas)
    for canvas in (view.canvas, view.popup_canvas):
        labels = {canvas.itemcget(i, "text"): i for i in canvas.find_all() if canvas.type(i) == "text"}
        dash, = canvas.find_withtag("quota_dash")
        left, top, right, bottom = canvas.coords(dash)
        assert left < right and (left + right) / 2 == canvas.coords(labels["5h"])[0]
        assert top == bottom == canvas.coords(labels["Grok"])[1]
    print("PASS Grok dash centered under 5h on both panels")

    icon_point = (icon.left + icon.right) // 2, (icon.top + icon.bottom) // 2
    old = view.states["Grok"]
    with patch.object(desktop, "cursor", return_value=icon_point) as cursor, patch("widget.fetch") as fetch:
        with patch.object(view.menu, "tk_popup") as post_menu:
            assert u.PostMessageW(popup, desktop.TRAY_MESSAGE, 0, (1 << 16) | desktop.WM_CONTEXTMENU)
            pump(0.1)
            post_menu.assert_called_once_with(*icon_point)
            assert view.menu.entrycget("end", "label") == "Exit"
        with patch.object(view.menu, "tk_popup") as post_menu:
            view.canvas.event_generate("<Button-3>", x=20, y=20)
            post_menu.assert_called_once()
        assert view.menu.entrycget("end", "label") == "Close widget"
        print("PASS Tray icon opens Exit without hover and desktop keeps Close widget")

        foreground = u.GetForegroundWindow()
        assert u.PostMessageW(popup, desktop.TRAY_MESSAGE, 0, (1 << 16) | desktop.WM_MOUSEMOVE)
        pump(0.8)
        assert u.IsWindowVisible(popup) and u.GetForegroundWindow() == foreground
        style = u.GetWindowLongW(popup, desktop.GWL_EXSTYLE)
        for flag in (desktop.WS_EX_TOPMOST, desktop.WS_EX_TOOLWINDOW, desktop.WS_EX_NOACTIVATE):
            assert style & flag
        assert not style & desktop.WS_EX_APPWINDOW
        x, y = desktop.origin(popup)
        area = desktop.work_area(icon_point)
        assert x >= area.left and y >= area.top and x + view.w <= area.right and y + view.h <= area.bottom
        assert y + view.h <= icon.top or y >= icon.bottom
        assert (view.popup.winfo_width(), view.popup.winfo_height()) == (view.w, view.h)
        print("PASS Tray hover opens the same panel without taking focus")

        outside = area.left - 10, area.top - 10
        cursor.return_value = outside
        pump(0.3)
        assert u.IsWindowVisible(popup)
        row_y = view.pixels(107)
        cursor.return_value = x + 20, y + row_y
        view.popup_canvas.event_generate("<Enter>", x=20, y=row_y)
        pump(0.8)
        assert view.hover == "Grok" and view.tip and not view.raised
        tip = desktop.window_id(view.tip)
        label = view.tip.winfo_children()[0]
        assert "no 5-hour limit" in label.cget("text") and "68% left" in label.cget("text")
        assert u.GetParent(view.window) == view.host and desktop.origin(view.window) == initial
        view.popup_canvas.event_generate("<Leave>")
        cursor.return_value = outside
        pump(0.3)
        left, top = desktop.origin(tip)
        cursor.return_value = left + 15, top + 15
        pump(0.8)
        assert view.tip and u.IsWindowVisible(tip) and u.IsWindowVisible(popup)

        view.states["Grok"] = State(Reading(Quota(absent=True), Quota(37)), now())
        view.root.after_cancel(view.job)
        view.tick()
        assert "37% left" in label.cget("text")
        assert panel(view.canvas) == panel(view.popup_canvas)
        assert any(item[-1] == "37%" for item in panel(view.canvas))
        fetch.assert_not_called()
        print("PASS Both panels and the open tooltip share live changes without another poll")

        cursor.return_value = outside
        pump(0.32)
        assert u.IsWindowVisible(popup) and view.tip
        pump(0.26)
        assert not u.IsWindowVisible(popup) and not view.tip
        assert view.point == initial and desktop.origin(view.window) == initial
        view.states["Grok"] = old
        view.render()
        print("PASS Tray to row to tooltip, delayed hide and unchanged desktop position")


def ipv4_guard(view):
    def run_cycle(second, manual=False):
        with patch("widget.time.monotonic", return_value=second):
            if manual:
                view.menu.invoke(0)
            view.poll()
            assert view.next_refresh == second + 60
            if view.ip_check:
                view.ip_check.exception(timeout=3)
                view.poll()
            for job in list(view.pending.values()):
                job.exception(timeout=3)
            view.poll()
            assert not view.ip_check and not view.pending
            view.render()
            for panel in (view.canvas, view.popup_canvas):
                labels = [panel.itemcget(i, "text") for i in panel.find_all() if panel.type(i) == "text"]
                assert ("Paused" in labels) == view.paused

    previous, saved = view.states, view.settings
    view.states = {name: State(state.reading, state.updated) for name, state in previous.items()}
    view.settings = {"vpnCheck": VPN_RULES}
    view.next_refresh = 0
    with patch("providers.subprocess.run") as curl, patch("widget.fetch") as fetch:
        curl.return_value = subprocess.CompletedProcess([], 0, b"9.9.9.9\r\n")
        run_cycle(0)
        curl.assert_called_once()
        command = curl.call_args.args[0]
        assert "-4" in command and command[-1] == "https://ipv4.icanhazip.com/"
        assert curl.call_args.kwargs["creationflags"] == subprocess.CREATE_NO_WINDOW
        assert view.paused
        fetch.assert_not_called()
        assert all("9.9.9.9" in view.tip_text(name) for name in PROVIDERS)
        assert "78%*" in view.tip_text("Codex")
        print("PASS Blocked IPv4: 0 client calls")

        curl.return_value.stdout = b"1.1.1.1\n"
        fetch.side_effect = lambda name, settings: previous[name].reading
        run_cycle(60)
        assert curl.call_count == 2
        assert not view.paused
        assert sorted(call.args[0] for call in fetch.call_args_list) == sorted(PROVIDERS)
        assert all(not state.error for state in view.states.values())
        print("PASS Fresh IPv4 check after 60 seconds: 4 clients resumed")

        fetch.reset_mock()
        view.ip_check = Future()
        view.menu.invoke(0)
        view.poll()
        assert curl.call_count == 2
        fetch.assert_not_called()
        view.ip_check.set_result(None)
        curl.return_value.stdout = b"9.9.9.9"
        run_cycle(120)
        assert curl.call_count == 3
        fetch.assert_not_called()
        assert view.paused
        print("PASS Pending or expired IPv4 check cannot start clients")
        run_cycle(121, manual=True)
        assert curl.call_count == 4
        for invalid in (b"8.8.8.8", b"", b"::1", b"192.168.0.1", b"<html>", b"1.1.1.1\n9.9.9.9"):
            curl.return_value.stdout = invalid
            run_cycle(122, manual=True)
            assert all(state.error for state in view.states.values())
        with patch.dict(view.settings, vpnCheck={**VPN_RULES, "allowed": ["9.9.9.9"]}):
            curl.return_value.stdout = b"9.9.9.9"
            run_cycle(123, manual=True)
            assert view.paused
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired("curl", 5), subprocess.CalledProcessError(22, "curl")):
            curl.side_effect = failure
            run_cycle(124, manual=True)
            assert all("paused" in state.error.lower() for state in view.states.values())
        fetch.assert_not_called()
        print("PASS Manual refresh, invalid IPv4 and curl failures: 0 client calls")
    view.states, view.settings = previous, saved
    view.paused = False
    view.next_refresh = math.inf


def vpn_settings_window(view):
    previous, saved = view.states, view.settings
    view.states = {name: State(state.reading, state.updated) for name, state in previous.items()}
    # Drive every poll here. The widget's own timer would run a second one.
    view.root.after_cancel(view.job)
    view.settings = {"position": [12, 34], "vpnCheck": {**VPN_RULES, "allowed": ["8.8.4.4"]}}

    def pump(done):
        deadline = time.monotonic() + 5
        while not done():
            assert time.monotonic() < deadline, "The settings window did not respond"
            view.root.update()
            time.sleep(0.01)

    def cycle():
        view.poll()
        pump(lambda: not view.ip_check or view.ip_check.done())
        view.poll()
        pump(lambda: all(job.done() for job in view.pending.values()))
        view.poll()
        assert not view.ip_check and not view.pending

    def open_window():
        view.menu.invoke(3)
        view.root.update()
        return view.vpn_window

    def put(field, value):
        if isinstance(field, tk.Text):
            field.delete("1.0", "end")
            field.insert("1.0", value)
        else:
            field.set(value)

    def status(form):
        return form.status.cget("text")

    with tempfile.TemporaryDirectory() as folder, patch("providers.subprocess.run") as curl, \
            patch("widget.fetch", side_effect=lambda name, settings: previous[name].reading) as fetch:
        path = Path(folder) / "settings.json"
        with patch.multiple("widget", DATA_DIR=path.parent, SETTINGS_FILE=path):
            curl.return_value = subprocess.CompletedProcess([], 0, b"8.8.8.8\n")
            form = open_window()
            assert form.window.winfo_viewable() and form.allowed.get("1.0", "end").split() == ["8.8.4.4"]
            assert open_window() is form
            form.cancel_button.invoke()
            assert not form.window.winfo_exists() and not path.exists()
            form = open_window()
            form.window.event_generate("<Escape>")
            assert not form.window.winfo_exists() and not path.exists()
            print("PASS The menu opens one VPN settings window, Cancel and Esc save nothing")

            form = open_window()
            for field, value, message in (
                    (form.allowed, "8.8.8", "8.8.8 is not"), (form.blocked, "::1", "::1 is not"),
                    (form.allowed, "8.8.8.8/24", "8.8.8.8/24 is not"),
                    (form.service, "http://example.com/", "https://"), (form.service, "https://a b", "https://"),
                    (form.interval, "29", "from 30 to 300"), (form.interval, "abc", "from 30 to 300"),
                    (form.timeout, "21", "from 1 to 20")):
                form.fill(VPN_RULES)
                put(field, value)
                form.save_button.invoke()
                assert message in status(form) and form.window.winfo_exists() and not path.exists(), status(form)
            form.defaults_button.invoke()
            assert not form.enabled.instate(["selected"]) and not form.allowed.get("1.0", "end").strip()
            form.enabled.invoke()
            form.save_button.invoke()
            assert "turn the check off" in status(form) and not path.exists()
            form.test_button.invoke()
            pump(lambda: "8.8.8.8" in status(form))
            form.allow_button.invoke()
            assert form.allowed.get("1.0", "end").split() == ["8.8.8.8"] and not path.exists()
            print("PASS Wrong VPN settings stay in the window with a reason and are not saved")

            form.fill(VPN_RULES)
            form.test_button.invoke()
            pump(lambda: "8.8.8.8" in status(form))
            assert status(form) == "8.8.8.8 is not allowed." and not path.exists()
            fetch.assert_not_called()
            form.allow_button.invoke()
            put(form.service, "https://api.ipify.org/")
            put(form.interval, "120")
            put(form.timeout, "7")
            form.test_button.invoke()
            pump(lambda: "is allowed" in status(form))
            print("PASS Test reports the address with the values on screen and starts no client")

            view.ip_check = stale = Future()
            view.next_refresh = math.inf
            form.save_button.invoke()
            assert not form.window.winfo_exists() and view.ip_check is None
            stale.set_result(None)
            fetch.assert_not_called()
            stored = json.loads(path.read_text(encoding="utf-8"))
            assert stored == {"position": [12, 34], "vpnCheck": {
                "enabled": True, "allowed": ["8.8.8.8", "1.1.1.1"], "blocked": ["9.9.9.9"],
                "service": "https://api.ipify.org/", "interval": 120, "timeout": 7}}
            assert load_settings() == stored
            curl.reset_mock()
            start = time.monotonic()
            cycle()
            command = curl.call_args.args[0]
            assert command[-1] == "https://api.ipify.org/" and command[command.index("--max-time") + 1] == "7"
            assert fetch.call_count == 4 and not view.paused and 120 <= view.next_refresh - start < 125
            print("PASS Save keeps the position, drops the old check and applies new rules at once")

            def poll_with(address=b"8.8.8.8", **changes):
                view.settings = {"vpnCheck": {**VPN_RULES, **changes}}
                curl.reset_mock()
                curl.return_value.stdout = address
                fetch.reset_mock()
                view.next_refresh = 0
                cycle()
                assert view.paused == (fetch.call_count == 0)
                return fetch.call_count

            assert poll_with(allowed=["8.8.8.0/24"]) == 4
            assert poll_with(allowed=["8.8.8.0/24"], blocked=["8.8.8.8"]) == 0
            assert poll_with(allowed=[]) == 4
            assert poll_with(b"9.9.9.9", allowed=[]) == 0
            assert poll_with(b"192.168.0.1", allowed=[]) == 0
            assert poll_with(enabled=False) == 4
            curl.assert_not_called()
            print("PASS Address ranges, blocked priority, any address and a disabled check")

            assert poll_with(interval="60") == 0
            curl.assert_not_called()
            assert "Refresh must be from 30 to 300" in view.tip_text("Codex")
            for broken in ([], {"allowed": "8.8.8.8"}, {"allowed": [8]}, {"enabled": 1}, {"service": None},
                           {"service": "-o"}, {"timeout": True}):
                try:
                    vpn_settings({"vpnCheck": broken})
                except ValueError:
                    continue
                raise AssertionError(f"Broken settings accepted: {broken}")
            for text, expected in (("{broken", {"vpnCheck": None}), ("[]", {"vpnCheck": None})):
                path.write_text(text, encoding="utf-8")
                assert load_settings() == expected
            path.unlink()
            assert load_settings() == {} and not vpn_settings({})["enabled"]
            form = open_window()
            assert "Saved settings are wrong" in status(form)
            with patch("widget.save_settings", side_effect=PermissionError):
                form.save_button.invoke()
            assert "could not save" in status(form) and view.settings["vpnCheck"]["interval"] == "60"
            form.window.destroy()
            print("PASS Broken saved settings and a failed save keep polling paused and name the reason")
    view.states, view.settings = previous, saved
    view.paused = False
    view.next_refresh = math.inf
    view.tick()


def interaction(view, read_pixel=None):
    initial = view.point
    target = desktop.clamp((initial[0] - 80, initial[1] - 65), view.w, view.h)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder)
        with patch.multiple("widget", DATA_DIR=path, SETTINGS_FILE=path / "settings.json"):
            with patch.object(desktop, "cursor", return_value=initial):
                view.canvas.event_generate("<ButtonPress-1>")
            with patch.object(desktop, "cursor", return_value=(initial[0] - 80, initial[1] - 65)):
                view.canvas.event_generate("<B1-Motion>")
            u = desktop.user32
            assert u.GetAncestor(view.window, 2) == view.window
            drag_style = u.GetWindowLongW(view.window, desktop.GWL_EXSTYLE)
            assert drag_style & desktop.WS_EX_TOPMOST and drag_style & desktop.WS_EX_TOOLWINDOW
            assert not drag_style & desktop.WS_EX_APPWINDOW
            view.canvas.event_generate("<ButtonRelease-1>")
            assert u.GetParent(view.window) == view.host
            assert not u.GetWindowLongW(view.window, desktop.GWL_EXSTYLE) & desktop.WS_EX_TOPMOST
            assert desktop.origin(view.window) == target
            assert load_settings()["position"] == list(target)
            if read_pixel:
                x, y = target
                expected_pixel = int.from_bytes(bytes.fromhex(BACKGROUND[1:]), "little")
                deadline = time.monotonic() + 2
                while time.monotonic() < deadline:
                    view.root.update()
                    if read_pixel(x + view.pixels(7), y + view.pixels(7)) == expected_pixel:
                        break
                    time.sleep(0.05)
                else:
                    raise AssertionError("The returned widget did not paint after dragging")
                print("PASS The widget still paints after returning from a drag")
            view.reset_position()
            assert load_settings()["position"] == list(view.point)
    print("PASS Dragging lifts the widget above windows, then returns it to the desktop and saves its position")

    view.hover = "Codex"
    view.show_tip()
    wrapper = desktop.user32.GetParent(view.tip.winfo_id())
    u = desktop.user32
    assert u.GetAncestor(wrapper, 2) == wrapper
    tooltip_style = u.GetWindowLongW(wrapper, desktop.GWL_EXSTYLE)
    assert tooltip_style & desktop.WS_EX_TOPMOST and tooltip_style & desktop.WS_EX_TOOLWINDOW
    assert u.GetAncestor(view.window, 2) == view.window
    assert u.GetWindowLongW(view.window, desktop.GWL_EXSTYLE) & desktop.WS_EX_TOPMOST
    assert "5h · 78% left" in view.tip.winfo_children()[0].cget("text")
    with patch.object(desktop, "pointer_over", side_effect=lambda window: window == wrapper):
        view.finish_hover()
        assert view.tip is not None and view.raised
    with patch.object(desktop, "pointer_over", return_value=False):
        view.finish_hover()
        assert view.tip is None and not view.raised
        assert u.GetParent(view.window) == view.host
    previous = view.states["Codex"]
    view.states["Codex"] = State(Reading(Quota(78), Quota(0)), now())
    view.hover = "Codex"
    view.show_tip()
    details = view.tip.winfo_children()[0].cget("text")
    assert "Total · 0% left" in details and "5h" not in details and "Early resets" not in details
    tip = view.tip
    before = w.RECT()
    assert u.GetWindowRect(desktop.window_id(tip), c.byref(before))
    expiry = now() + timedelta(days=1)
    available = ResetCredits(1, (ResetCredit("Full reset (Weekly + 5 hr)", expiry),))
    view.states["Codex"] = State(Reading(Quota(54), Quota(15), available), now())
    view.root.after_cancel(view.job)
    view.tick()
    details = tip.winfo_children()[0].cget("text")
    assert view.tip is tip and "5h · 54% left" in details and "Total · 15% left" in details
    assert "Early resets available · 1" in details and "Full reset (Weekly + 5 hr)" in details
    assert f"expires {expiry.astimezone():%d.%m %H:%M}" in details
    after = w.RECT()
    assert u.GetWindowRect(desktop.window_id(tip), c.byref(after))
    assert after.bottom - after.top > before.bottom - before.top
    with patch("widget.now", return_value=expiry + timedelta(seconds=1)):
        view.states["Codex"] = State(Reading(Quota(54), Quota(15), available), expiry)
        view.update_tip()
        details = tip.winfo_children()[0].cget("text")
        assert "Last known early resets · 1" in details and "Full reset" not in details
    view.states["Codex"] = State(Reading(Quota(54), Quota(15), ResetCredits(0)), now())
    view.update_tip()
    assert "Early resets available · 0" in tip.winfo_children()[0].cget("text")
    print("PASS The open tooltip updates the limits, reset count and expiry in place")
    view.clear_hover()
    view.states["Codex"] = previous
    assert view.root.title() == WINDOW_TITLE == "Usage Limits Widget"
    assert [view.menu.entrycget(index, "label") for index in (0, 1, 2, 3, 5)] == [
        "Refresh now", "Move to corner", "Start with Windows", "VPN check settings…", "Close widget"]
    print("PASS Widget and tooltip stay above windows until the pointer leaves both")
    print("PASS English menu and tooltips, with 5h hidden at Total zero")

    ipv4_guard(view)
    vpn_settings_window(view)

    def offline(*_):
        raise SourceError("offline test")

    with patch("widget.check_ipv4"), patch("widget.fetch", offline):
        view.root.after_cancel(view.job)
        view.next_refresh = 100
        with patch("widget.time.monotonic", return_value=100):
            view.tick()
        assert view.next_refresh == 160
        deadline = time.monotonic() + 3
        while (view.ip_check or view.pending) and time.monotonic() < deadline:
            view.root.update()
            time.sleep(0.06)
    assert not view.ip_check and not view.pending
    assert all(state.error == "offline test" for state in view.states.values())
    assert cell(view.states["Codex"].reading.short, view.states["Codex"], now())[0] == "78%*"
    print("PASS Automatic polling schedules the next refresh after exactly 60 seconds")
    print("PASS Source failures keep a marked last reading and leave the widget responsive")

    startup_key = fr"Software\LimitsWidgetVerify-{uuid.uuid4()}"
    with patch("widget.RUN_KEY", startup_key):
        try:
            assert autostart() is False
            autostart(True)
            assert autostart() is True
            autostart(False)
            assert autostart() is False
        finally:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, startup_key)
    print("PASS Windows startup entry can be enabled and removed")


def native_desktop(show_desktop):
    u = desktop.user32
    u.IsWindow.argtypes = [w.HWND]
    u.IsWindow.restype = w.BOOL
    scale = desktop.enable_dpi()
    root = tk.Tk()
    root.withdraw()
    view = Widget(root, scale, {"position": [40000, 40000]}, sample=True)
    root.update()
    try:
        assert u.GetParent(view.window) == desktop.desktop_host()
        style = u.GetWindowLongW(view.window, desktop.GWL_STYLE)
        extended = u.GetWindowLongW(view.window, desktop.GWL_EXSTYLE)
        assert style & desktop.WS_CHILD and not style & desktop.WS_POPUP
        assert extended & desktop.WS_EX_TOOLWINDOW and not extended & desktop.WS_EX_APPWINDOW
        top_level = []

        @desktop.ENUMPROC
        def find_top_level(window, _):
            if window == view.window:
                top_level.append(window)
            return True

        u.EnumWindows(find_top_level, 0)
        assert not top_level
        assert u.IsWindowVisible(view.window)
        assert (root.winfo_width(), root.winfo_height()) == (round(WIDTH * scale), round(HEIGHT * scale))
        labels = {view.canvas.itemcget(item, "text"): item for item in view.canvas.find_all()
                  if view.canvas.type(item) == "text"}
        assert {"5h", "Total", *PROVIDERS} <= labels.keys()
        assert view.canvas.bbox(labels["Antigravity"])[2] < view.pixels(COLUMNS[0][0])
        for zoom in (1, 1.25, 1.5, 1.75, 2):
            provider_font = font.Font(root, family="Consolas", size=-round(14 * zoom))
            percent_font = font.Font(root, family="Consolas", size=-round(13 * zoom))
            assert round(10 * zoom) + provider_font.measure("Antigravity") < round(COLUMNS[0][0] * zoom)
            for start, end in COLUMNS:
                gap = round(end * zoom) - round((start + 17) * zoom)
                assert percent_font.measure("100%*") <= gap, f"Percentage overlaps gauge at {zoom:.0%}"
        print("PASS Console labels and percentages fit from 100% to 200%")
        assert desktop.origin(view.window) == view.point
        x, y = view.point
        work = desktop.work_area(view.point)
        assert x >= work.left and y >= work.top and x + view.w <= work.right and y + view.h <= work.bottom
        print(f"PASS Desktop parent, task switch styles and visible position · {WIDTH}x{HEIGHT} at {scale:.0%}")

        instance = desktop.single_instance()
        assert instance is not None and desktop.single_instance() is None
        desktop.kernel32.CloseHandle(instance)
        print("PASS Windows rejects a second widget instance")
        tray_interaction(view)

        if show_desktop:
            view.settings = {}
            view.place(view.saved_point())
            root.update()
            x, y = view.point
            u.WindowFromPoint.argtypes = [w.POINT]
            u.WindowFromPoint.restype = w.HWND
            u.IsChild.argtypes = [w.HWND, w.HWND]
            u.IsChild.restype = w.BOOL
            u.GetDC.argtypes = [w.HWND]
            u.GetDC.restype = w.HDC
            u.ReleaseDC.argtypes = [w.HWND, w.HDC]
            u.keybd_event.argtypes = [w.BYTE, w.BYTE, w.DWORD, c.c_size_t]
            u.keybd_event.restype = None
            gdi = desktop.gdi32
            gdi.GetPixel.argtypes = [w.HDC, c.c_int, c.c_int]
            gdi.GetPixel.restype = w.DWORD

            def read_pixel(x, y):
                dc = u.GetDC(None)
                try:
                    return gdi.GetPixel(dc, x, y)
                finally:
                    u.ReleaseDC(None, dc)

            probe = tk.Toplevel(root)
            probe.title("Limits Widget desktop check")
            probe.geometry(f"{view.w}x{view.h}+{x}+{y}")
            probe.update()
            probe_hwnd = desktop.window_id(probe)
            probe.lift()
            u.SetWindowPos(probe_hwnd, None, x, y, view.w, view.h, desktop.SWP_SHOWWINDOW)
            probe.focus_force()
            spot = w.POINT(x + view.w // 2, y + view.h // 2)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                root.update()
                if u.GetAncestor(u.WindowFromPoint(spot), 2) == probe_hwnd:
                    break
                time.sleep(0.05)
            else:
                hit = u.GetAncestor(u.WindowFromPoint(spot), 2)
                raise AssertionError(f"The probe window {probe_hwnd} did not cover the widget at {spot.x}, {spot.y}; hit {hit}")

            def toggle_desktop():
                for key, flags in ((0x5B, 0), (0x44, 0), (0x44, 2), (0x5B, 2)):
                    u.keybd_event(key, 0, flags, 0)  # Win down, D down, D up, Win up.

            toggles = 0
            try:
                # Explorer may already be in Show Desktop mode before the probe opens.
                for _ in range(2):
                    toggle_desktop()
                    toggles += 1
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        root.update()
                        if probe.state() == "iconic":
                            break
                        time.sleep(0.05)
                    if probe.state() == "iconic":
                        break
                assert probe.state() == "iconic", "Explorer did not minimize the probe window"
                deadline = time.monotonic() + 4
                # GetPixel returns COLORREF, with red in the low byte.
                expected_pixel = int.from_bytes(bytes.fromhex(BACKGROUND[1:]), "little")
                while time.monotonic() < deadline:
                    root.update()
                    hit = u.WindowFromPoint(spot)
                    pixel = read_pixel(x + view.pixels(7), y + view.pixels(7))
                    if (hit == view.window or u.IsChild(view.window, hit)) and pixel == expected_pixel:
                        break
                    time.sleep(0.05)
                else:
                    raise AssertionError(f"Show Desktop pixel {pixel:#x}, expected {expected_pixel:#x}, "
                                         f"hit {hit}, widget {view.window}, position {(x, y)}")
                print("PASS Normal windows cover the widget and Show Desktop reveals rendered pixels")
                interaction(view, read_pixel)
            finally:
                probe.destroy()
                if toggles % 2:
                    toggle_desktop()
        else:
            interaction(view)

        with patch.object(view.menu, "tk_popup") as post_menu:
            view.tray_hover()
            root.update()
            assert u.IsWindowVisible(view.popup_window)
            view.popup_canvas.event_generate("<Button-3>", x=20, y=20)
            post_menu.assert_called_once()
        assert view.menu.entrycget("end", "label") == "Exit"
        with patch.object(view.menu, "tk_popup") as post_menu:
            assert u.PostMessageW(view.popup_window, desktop.TRAY_MESSAGE, 0, (1 << 16) | desktop.WM_CONTEXTMENU)
            root.update()
            post_menu.assert_called_once()
            assert not u.IsWindowVisible(view.popup_window)
        assert view.menu.entrycget("end", "label") == "Exit"
        view.menu.invoke("end")
    finally:
        if u.IsWindow(view.window):
            view.close()
    assert not u.IsWindow(view.window) and not u.IsWindow(view.popup_window)
    assert view.tray.bounds() is None
    print("PASS Tray icon right-click Exit closes both windows and removes the tray icon")


def live_sources():
    settings = load_settings()
    try:
        check_ipv4(settings)
    except SourceError as error:
        print(f"SKIP Live clients · {error}")
        return
    print("PASS Live VPN IPv4 check")
    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = {name: pool.submit(fetch, name, settings) for name in PROVIDERS}
        failed = []
        for name, job in jobs.items():
            try:
                reading = job.result()
                assert reading.total.left is not None, "total quota unavailable"
                if name == "Grok":
                    assert reading.short.absent
                    short = "not_offered"
                else:
                    assert reading.short.left is not None, "5-hour quota unavailable"
                    short = "valid"
                for quota in (reading.short, reading.total):
                    assert not quota.reset or quota.reset > now(), "source returned an expired window"
                print(f"PASS {name} live · 5h {short} · total valid")
            except (SourceError, AssertionError) as error:
                print(f"FAIL {name} live · {error}")
                failed.append(name)
        if failed:
            raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--show-desktop", action="store_true")
    parser.add_argument("--no-window", action="store_true", help="skip the checks that need an interactive desktop")
    options = parser.parse_args()
    print(f"Windows {platform.win32_ver()[0]} · build {platform.version()}")
    providers()
    updater_isolation()
    display_states()
    if not options.no_window:
        native_desktop(options.show_desktop)
    if options.live:
        gc.collect()  # Collect closed Tk objects on the main thread before starting workers.
        live_sources()
