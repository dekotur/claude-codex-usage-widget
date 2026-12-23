"""Compact Windows desktop widget for four subscription limits."""

import argparse
import json
import math
import subprocess
import sys
import time
import tkinter as tk
import winreg
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from tkinter import font, messagebox, ttk

import desktop
from providers import (DATA_DIR, INTERVAL_RANGE, PROVIDERS, REFRESH_SECONDS, TIMEOUT_RANGE, VPN_DEFAULTS, Quota, Reading,
                       SourceError, check_ipv4, fetch, ipv4_allowed, ipv4_listed, now, percent, read_ipv4, vpn_settings)

SETTINGS_FILE = DATA_DIR / "settings.json"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "LimitsWidget"
WINDOW_TITLE = "Usage Limits Widget"
IPV4_SERVICES = "https://ipv4.icanhazip.com/", "https://api.ipify.org/", "https://checkip.amazonaws.com/"
STALE_SECONDS, EXPIRE_SECONDS = 600, 1800
WIDTH, HEIGHT = 222, 125
COLUMNS = ((104, 160), (163, 218))
TRAY_HIDE_SECONDS = 0.45
BACKGROUND = "#121317"
EDGE = "#32343b"
TEXT = "#e4e6ec"
MUTED = "#9298a6"
TRACK = "#383c46"
OLD = "#dbc192"


def load_settings():
    try:
        value = json.loads(SETTINGS_FILE.read_text(encoding="utf-8-sig"))
        if isinstance(value, dict):
            return value
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        pass
    # The unreadable file may have had the VPN check turned on. An invalid value keeps polling paused.
    return {"vpnCheck": None}


def save_settings(settings):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = SETTINGS_FILE.with_suffix(".tmp")
    temp.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(SETTINGS_FILE)


def autostart(enabled=None):
    if enabled is None:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
                winreg.QueryValueEx(key, RUN_NAME)
                return True
        except FileNotFoundError:
            return False
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            command = [sys.executable]
            if not getattr(sys, "frozen", False):
                command = [str(Path(sys.executable).with_name("pythonw.exe")), str(Path(__file__).resolve())]
            winreg.SetValueEx(key, RUN_NAME, 0, winreg.REG_SZ, subprocess.list2cmdline(command))
        else:
            try:
                winreg.DeleteValue(key, RUN_NAME)
            except FileNotFoundError:
                pass


@dataclass
class State:
    reading: Reading = Reading(Quota(), Quota())
    updated: datetime | None = None
    error: str = ""


def cell(quota, state, current):
    if quota.absent:
        return "—", None, MUTED
    if quota.reset is not None and current >= quota.reset:
        return "…", None, OLD
    if quota.left is None:
        return ("?" if state.updated or state.error else "…"), None, MUTED
    age = (current - state.updated).total_seconds() if state.updated else 0
    if age > EXPIRE_SECONDS:
        return "?", None, MUTED
    if state.error or age > STALE_SECONDS:
        return percent(quota.left) + "*", quota.left, OLD
    return percent(quota.left), quota.left, TEXT


def row_cells(state, current):
    total = cell(state.reading.total, state, current)
    short = ("", None, MUTED) if total[1] == 0 else cell(state.reading.short, state, current)
    return short, total


class Widget:
    def __init__(self, root, scale, settings, sample=False):
        self.root, self.settings, self.scale = root, settings, scale
        self.w, self.h = self.pixels(WIDTH), self.pixels(HEIGHT)
        self.host = None
        self.point = self.saved_point()
        self.drag = None
        self.raised = False
        self.hover = None
        self.hover_popup = False
        self.popup_job = None
        self.menu_job = None
        self.hover_task = None
        self.hover_exit = None
        self.tip = None
        self.last_frame = None
        self.states = {name: State() for name in PROVIDERS}
        self.pool = ThreadPoolExecutor(max_workers=5)  # 4 clients and the address test.
        self.ip_check = None
        self.vpn_window = None
        self.paused = False
        self.pending = {}
        self.next_refresh = math.inf if sample else 0
        self.startup = tk.BooleanVar(root, value=autostart())
        if sample:
            for name, pair in zip(PROVIDERS, ((78, 42), (96, 7), (54, 0), (None, 68))):
                short = Quota(pair[0], period="5 hours", absent=pair[0] is None)
                self.states[name] = State(Reading(short, Quota(pair[1], period="Week")), now())

        root.title(WINDOW_TITLE)
        root.overrideredirect(True)
        root.attributes("-toolwindow", True)
        root.geometry(f"{self.w}x{self.h}+32767+32767")
        root.configure(background=BACKGROUND)
        self.canvas = self.make_canvas(root)
        self.popup = tk.Toplevel(root)
        self.popup.withdraw()
        self.popup.overrideredirect(True)
        self.popup.attributes("-toolwindow", True)
        self.popup.geometry(f"{self.w}x{self.h}+32767+32767")
        self.popup_canvas = self.make_canvas(self.popup)
        self.popup_canvas.bind("<Enter>", self.watch_hover)
        self.mono = font.Font(root, family="Consolas", size=-self.pixels(14))
        self.header = font.Font(root, family="Consolas", size=-self.pixels(13))

        self.menu = tk.Menu(root, tearoff=False)
        self.menu.add_command(label="Refresh now", command=self.refresh)
        self.menu.add_command(label="Move to corner", command=self.reset_position)
        self.menu.add_checkbutton(label="Start with Windows", variable=self.startup, command=self.toggle_startup)
        self.menu.add_command(label="VPN check settings…", command=self.open_vpn_settings)
        self.menu.add_separator()
        self.menu.add_command(label="Close widget", command=self.close)

        self.canvas.bind("<ButtonPress-1>", self.begin_drag)
        self.canvas.bind("<B1-Motion>", self.move_drag)
        self.canvas.bind("<ButtonRelease-1>", self.end_drag)
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.deiconify()
        root.update_idletasks()
        self.window = desktop.window_id(root)
        self.popup_window = desktop.window_id(self.popup)
        desktop.prevent_activation(self.popup_window)
        desktop.round_corners(self.popup_window, self.w, self.h, self.pixels(5))
        self.tray = desktop.TrayIcon(self.popup_window, self.tray_hover, self.tray_menu)
        self.render()
        self.tick()

    def make_canvas(self, parent):
        canvas = tk.Canvas(parent, width=self.w, height=self.h, highlightthickness=0, background=BACKGROUND)
        canvas.pack(fill="both", expand=True)
        canvas.bind("<Button-3>", self.open_menu)
        canvas.bind("<Motion>", self.watch_hover)
        canvas.bind("<Leave>", self.schedule_hover_exit)
        return canvas

    def pixels(self, size):
        return round(size * self.scale)

    def saved_point(self):
        point = self.settings.get("position")
        if isinstance(point, list) and len(point) == 2 and all(type(value) is int and abs(value) < 100_000 for value in point):
            return tuple(point)
        area = desktop.work_area((0, 0))
        return area.right - self.w - self.pixels(16), area.top + self.pixels(16)

    def place(self, point):
        if self.host or self.raised:
            self.point = desktop.clamp(point, self.w, self.h)
            desktop.move(self.window, None if self.raised else self.host, self.point, self.w, self.h)

    def raise_window(self):
        if not self.raised:
            desktop.detach(self.window)
            self.raised = True

    def return_to_desktop(self):
        if not self.raised:
            return
        self.raised = False
        self.host = desktop.desktop_host()
        if not self.host:
            desktop.user32.ShowWindow(self.window, 0)
            return
        desktop.attach(self.window, self.host, self.w, self.h, self.pixels(5))
        self.place(self.point)

    def save_position(self):
        self.settings["position"] = list(self.point)
        try:
            save_settings(self.settings)
        except OSError:
            messagebox.showwarning(WINDOW_TITLE, "Windows could not save the widget position.")

    def reset_position(self):
        self.settings.pop("position", None)
        self.place(self.saved_point())
        self.save_position()

    def begin_drag(self, _):
        self.clear_hover(keep_raised=True)
        x, y = desktop.cursor()
        left, top = desktop.origin(self.window)
        self.drag = x - left, y - top

    def move_drag(self, _):
        if self.drag:
            self.raise_window()
            x, y = desktop.cursor()
            self.place((x - self.drag[0], y - self.drag[1]))

    def end_drag(self, _):
        if self.drag:
            self.drag = None
            if self.raised:
                self.return_to_desktop()
                self.save_position()

    def tray_menu(self):
        if not self.menu_job:
            self.menu_job = self.root.tk.createtimerhandler(0, self.open_menu)

    def open_menu(self, event=None):
        self.clear_hover()
        if event is None:
            if self.popup_job:
                self.popup_job.deletetimerhandler()
                self.popup_job = None
                self.popup.withdraw()
            desktop.user32.SetForegroundWindow(self.popup_window)
        self.startup.set(autostart())
        on_desktop = event is not None and event.widget is self.canvas
        self.menu.entryconfigure("end", label="Close widget" if on_desktop else "Exit")
        try:
            self.menu.tk_popup(*desktop.cursor())
        finally:
            self.menu_job = None
            self.menu.grab_release()

    def toggle_startup(self):
        try:
            autostart(self.startup.get())
        except OSError:
            self.startup.set(autostart())
            messagebox.showwarning(WINDOW_TITLE, "Windows could not save the startup setting.")

    def open_vpn_settings(self):
        if self.vpn_window and self.vpn_window.window.winfo_exists():
            self.vpn_window.window.lift()
            self.vpn_window.window.focus_force()
        else:
            self.vpn_window = VpnWindow(self)

    def apply_vpn_settings(self, options):
        settings = {**self.settings, "vpnCheck": options}
        save_settings(settings)
        self.settings = settings
        # Drop a running check: it follows the old rules.
        self.ip_check = None
        self.next_refresh = 0

    def refresh(self):
        if self.ip_check or self.pending:
            return
        try:
            interval = vpn_settings(self.settings)["interval"]
        except ValueError:
            interval = REFRESH_SECONDS
        self.next_refresh = time.monotonic() + interval
        self.ip_check = self.pool.submit(check_ipv4, self.settings.copy())

    def poll(self):
        if time.monotonic() >= self.next_refresh:
            self.refresh()
        if self.ip_check and self.ip_check.done():
            error = self.ip_check.exception()
            self.ip_check = None
            # Discard old checks after the computer wakes from sleep.
            if time.monotonic() >= self.next_refresh:
                self.refresh()
                return
            if error:
                self.paused = True
                reason = str(error) if isinstance(error, SourceError) else "Polling paused. VPN check failed."
                for state in self.states.values():
                    state.error = reason
            else:
                if self.paused:
                    self.paused = False
                    for state in self.states.values():
                        state.error = "Updating limits…"
                self.pending = {name: self.pool.submit(fetch, name, self.settings.copy()) for name in PROVIDERS}
        for name, result in list(self.pending.items()):
            if result.done():
                try:
                    self.states[name] = State(result.result(), now())
                except SourceError as error:
                    self.states[name].error = str(error)
                except Exception:
                    self.states[name].error = "The widget could not read the client response."
                del self.pending[name]

    def tick(self):
        if self.drag and self.raised and desktop.user32.GetCapture() != self.canvas.winfo_id():
            self.end_drag(None)
        host = desktop.desktop_host()
        if host and not self.raised and (host != self.host or desktop.user32.GetParent(self.window) != host):
            desktop.attach(self.window, host, self.w, self.h, self.pixels(5))
            self.host = host
            self.place(self.point)
        elif host and self.point != desktop.clamp(self.point, self.w, self.h):
            self.place(self.point)
        self.poll()
        self.render()
        self.update_tip()
        self.job = self.root.after(500 if self.ip_check or self.pending else 1500, self.tick)

    def render(self):
        current = now()
        frame = tuple(row_cells(state, current) for state in self.states.values())
        if (self.paused, frame) == self.last_frame:
            return
        self.last_frame = self.paused, frame
        self.draw(self.canvas, frame)
        self.draw(self.popup_canvas, frame)

    def draw(self, canvas, frame):
        def text(x, y, value, fill, style=None, anchor="w"):
            canvas.create_text(self.pixels(x), self.pixels(y), text=value, anchor=anchor,
                               fill=fill, font=style or self.mono)

        canvas.delete("all")
        canvas.create_rectangle(0, 0, self.w - 1, self.h - 1, outline=EDGE)
        canvas.create_line(self.pixels(9), self.pixels(25), self.pixels(213), self.pixels(25), fill=EDGE)
        if self.paused:
            text(10, 13, "Paused", OLD, self.header)
        for (start, end), label in zip(COLUMNS, ("5h", "Total")):
            text((start + end) / 2, 13, label, MUTED, self.header, "center")
        for row, (name, values) in enumerate(zip(PROVIDERS, frame)):
            y = 41 + row * 22
            text(10, y, name, TEXT)
            for (x, right), (label, left, color) in zip(COLUMNS, values):
                if left is not None:
                    for segment in range(6):
                        column = x + segment * 3
                        left_edge = self.pixels(column)
                        top_edge, bottom_edge = self.pixels(y - 2), self.pixels(y + 2)
                        right_edge = self.pixels(column + 2)
                        canvas.create_rectangle(left_edge, top_edge, right_edge, bottom_edge, width=0, fill=TRACK)
                        portion = min(max(left * 6 / 100 - segment, 0), 1)
                        if portion:
                            filled_edge = left_edge + max(1, round((right_edge - left_edge) * portion))
                            canvas.create_rectangle(left_edge, top_edge, filled_edge, bottom_edge, width=0, fill=color)
                if label == "—":
                    center_x = self.pixels((x + right) / 2)
                    center_y = self.pixels(y)
                    half_length = self.pixels(4)
                    canvas.create_line(center_x - half_length, center_y, center_x + half_length, center_y,
                                       fill=color, width=self.pixels(1), tags="quota_dash")
                elif label:
                    text(right, y, label, color, self.header, "e")

    def tray_hover(self):
        if not self.popup_job and not self.menu_job and not self.drag:
            # Queue directly on Tk's event loop. Evaluating Tcl inside the Win32 callback is unsafe.
            self.popup_job = self.root.tk.createtimerhandler(0, self.show_popup)

    def show_popup(self):
        self.clear_hover()
        self.icon_rect = self.tray.bounds()
        if not self.icon_rect:
            self.popup_job = None
            return
        point = desktop.popup_point(self.icon_rect, self.w, self.h, self.pixels(5))
        self.popup.deiconify()
        self.popup.update_idletasks()
        desktop.move(self.popup_window, None, point, self.w, self.h)
        self.hide_at = None
        self.check_popup()

    def check_popup(self):
        x, y = desktop.cursor()
        rect = self.icon_rect
        over_icon = rect.left <= x < rect.right and rect.top <= y < rect.bottom
        over_tip = self.hover_popup and self.tip and desktop.pointer_over(desktop.window_id(self.tip))
        current = time.monotonic()
        if over_icon or desktop.pointer_over(self.popup_window) or over_tip:
            self.hide_at = None
        elif self.hide_at is None:
            self.hide_at = current + TRAY_HIDE_SECONDS
        elif current >= self.hide_at:
            if self.hover_popup:
                self.clear_hover()
            self.popup.withdraw()
            self.popup_job = None
            return
        delay_ms = 60
        if self.hide_at is not None:
            delay_ms = min(delay_ms, math.ceil((self.hide_at - current) * 1000))
        self.popup_job = self.root.tk.createtimerhandler(delay_ms, self.check_popup)

    def watch_hover(self, event):
        if self.drag:
            return
        self.cancel_hover_exit()
        row = (event.y - self.pixels(30)) * 4 // self.pixels(88)
        name = PROVIDERS[row] if 0 <= row < len(PROVIDERS) else None
        popup = event.widget is self.popup_canvas
        if name != self.hover or popup != self.hover_popup:
            self.clear_hover(keep_raised=bool(name) and not popup)
            self.hover = name
            self.hover_popup = popup
            if name:
                self.hover_task = self.root.after(450, self.show_tip)

    def schedule_hover_exit(self, _):
        if self.drag or (self.hover_popup and self.tip):
            return
        self.cancel_hover_exit()
        if self.raised:
            self.hover_exit = self.root.after(240, self.finish_hover)
        else:
            self.clear_hover()

    def cancel_hover_exit(self, _=None):
        if self.hover_exit:
            self.root.after_cancel(self.hover_exit)
            self.hover_exit = None

    def finish_hover(self):
        self.hover_exit = None
        if desktop.pointer_over(self.window) or (self.tip and desktop.pointer_over(desktop.window_id(self.tip))):
            return
        self.clear_hover()

    def clear_hover(self, keep_raised=False):
        self.cancel_hover_exit()
        if self.hover_task:
            self.root.after_cancel(self.hover_task)
            self.hover_task = None
        if self.tip:
            self.tip.destroy()
            self.tip = None
        self.hover = None
        self.hover_popup = False
        if not keep_raised:
            self.return_to_desktop()

    def tip_text(self, name):
        state = self.states[name]
        lines = [name]
        current = now()
        cells = row_cells(state, current)
        for (title, quota), (label, _, _) in zip((("5h", state.reading.short), ("Total", state.reading.total)), cells):
            if not label:
                continue
            if quota.absent:
                value = "this plan has no 5-hour limit"
            elif quota.reset and current >= quota.reset:
                value = "waiting for data after reset"
            elif label in ("?", "…"):
                value = "no recent data"
            else:
                value = f"{label} left"
                if title == "Total" and quota.period:
                    value += f" · {quota.period.lower()}"
                if quota.reset:
                    value += f" · resets {quota.reset.astimezone():%d.%m %H:%M}"
            lines.append(f"{title} · {value}")
            if quota.detail and label not in ("?", "…"):
                lines.extend("  " + detail for detail in quota.detail.splitlines())
        resets = state.reading.resets
        age = (current - state.updated).total_seconds() if state.updated else 0
        if resets is not None and age <= EXPIRE_SECONDS:
            available = [item for item in resets.details if item.expires is None or item.expires > current]
            old = state.error or age > STALE_SECONDS or len(available) < len(resets.details)
            caption = "Last known early resets" if old else "Early resets available"
            lines.append(f"{caption} · {resets.count}")
            for item in available:
                expiry = f" · expires {item.expires.astimezone():%d.%m %H:%M}" if item.expires else ""
                lines.append(f"  {item.title}{expiry}")
        if state.updated:
            lines.append(f"Updated at {state.updated.astimezone():%H:%M}")
        if state.error:
            lines.append(state.error)
        if any(label.endswith("*") for label, _, _ in cells):
            lines.append("* Last known values")
        return "\n".join(lines)

    def show_tip(self):
        self.hover_task = None
        self.tip = tk.Toplevel(self.root)
        self.tip.withdraw()
        self.tip.overrideredirect(True)
        self.tip.attributes("-toolwindow", True)
        self.tip.bind("<Enter>", self.cancel_hover_exit)
        self.tip.bind("<Leave>", self.schedule_hover_exit)
        tk.Label(self.tip, text=self.tip_text(self.hover), justify="left", background=BACKGROUND, foreground=TEXT,
                 font=self.header, padx=self.pixels(9), pady=self.pixels(6), highlightbackground=EDGE,
                 highlightthickness=1, wraplength=self.pixels(330)).pack()
        if not self.hover_popup:
            self.raise_window()
            self.place(self.point)
        self.tip.geometry("+32767+32767")
        self.tip.deiconify()
        self.tip.update_idletasks()
        desktop.prevent_activation(desktop.window_id(self.tip))
        self.position_tip()

    def update_tip(self):
        if not self.tip:
            return
        label = self.tip.winfo_children()[0]
        text = self.tip_text(self.hover)
        if text != label.cget("text"):
            label.configure(text=text)
            self.tip.update_idletasks()
            self.position_tip()

    def position_tip(self):
        width, height = self.tip.winfo_reqwidth(), self.tip.winfo_reqheight()
        left, top = desktop.origin(self.popup_window if self.hover_popup else self.window)
        area = desktop.work_area((left + self.w // 2, top + self.h // 2))
        margin = self.pixels(5)
        x = left + self.w + margin
        if x + width > area.right:
            x = left - width - margin
        y = top + self.pixels(30 + PROVIDERS.index(self.hover) * 22)
        x, y = desktop.clamp((x, y), width, height, area)
        desktop.move(desktop.window_id(self.tip), None, (x, y), width, height)

    def close(self):
        self.tray.close()
        if self.popup_job:
            self.popup_job.deletetimerhandler()
        self.clear_hover(keep_raised=True)
        self.root.after_cancel(self.job)
        # Release Tcl resources on the window thread before the background jobs finish.
        del self.startup, self.mono, self.header
        self.root.destroy()
        self.pool.shutdown(wait=True, cancel_futures=True)


class VpnWindow:
    """Edit the IPv4 check that runs before each refresh."""

    def __init__(self, view):
        self.view = view
        self.found = None
        self.window = window = tk.Toplevel(view.root)
        window.withdraw()
        window.title("VPN check settings")
        window.attributes("-toolwindow", True)
        window.resizable(False, False)
        window.bind("<Escape>", lambda _: window.destroy())
        gap = view.pixels(6)
        body = ttk.Frame(window, padding=view.pixels(14))
        body.pack()

        def row(line, label, field):
            ttk.Label(body, text=label, justify="left").grid(row=line, column=0, sticky="nw", padx=(0, gap * 2), pady=gap)
            field.grid(row=line, column=1, sticky="w", pady=gap)
            return field

        def address_list():
            return tk.Text(body, width=34, height=3, font="TkFixedFont", relief="solid", borderwidth=1,
                           padx=view.pixels(4), pady=view.pixels(3))

        self.enabled = ttk.Checkbutton(body, text="Check the IPv4 address before each refresh")
        self.enabled.grid(row=0, column=0, columnspan=2, sticky="w", pady=gap)
        self.allowed = row(1, "Allowed addresses\nOne per line.\nEmpty: any address.", address_list())
        self.blocked = row(2, "Blocked addresses\nOne per line.\nAlways win.", address_list())
        self.service = row(3, "Address service", ttk.Combobox(body, values=IPV4_SERVICES, width=36))
        self.interval = row(4, "Refresh, seconds", ttk.Spinbox(body, from_=INTERVAL_RANGE[0], to=INTERVAL_RANGE[1],
                                                                increment=10, width=6))
        self.timeout = row(5, "Timeout, seconds", ttk.Spinbox(body, from_=TIMEOUT_RANGE[0], to=TIMEOUT_RANGE[1], width=6))
        self.status = ttk.Label(body, wraplength=view.pixels(400))
        self.status.grid(row=6, column=0, columnspan=2, sticky="w", pady=gap)
        buttons = ttk.Frame(body)
        buttons.grid(row=7, column=0, columnspan=2, sticky="ew", pady=(gap, 0))
        self.test_button = ttk.Button(buttons, text="Test", command=self.test)
        self.allow_button = ttk.Button(buttons, text="Allow this address", command=self.allow, state="disabled")
        self.defaults_button = ttk.Button(buttons, text="Defaults", command=lambda: self.fill(VPN_DEFAULTS))
        self.save_button = ttk.Button(buttons, text="Save", command=self.save)
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=window.destroy)
        for button in (self.test_button, self.allow_button, self.defaults_button):
            button.pack(side="left", padx=(0, gap))
        for button in (self.cancel_button, self.save_button):
            button.pack(side="right", padx=(gap, 0))

        try:
            self.fill(vpn_settings(view.settings))
        except ValueError as error:
            self.fill(VPN_DEFAULTS)
            self.status.configure(text=f"Saved settings are wrong, defaults shown. {error}")
        window.update_idletasks()
        width, height = window.winfo_reqwidth(), window.winfo_reqheight() + view.pixels(40)  # Leave room for the title bar.
        x, y = desktop.cursor()
        x, y = desktop.clamp((x - width // 2, y - height // 2), width, height, desktop.work_area((x, y)))
        window.geometry(f"+{x}+{y}")
        window.deiconify()
        window.lift()
        window.focus_force()

    def fill(self, options):
        self.enabled.state(["!alternate", "selected" if options["enabled"] else "!selected"])
        for field, key in ((self.allowed, "allowed"), (self.blocked, "blocked")):
            field.delete("1.0", "end")
            field.insert("1.0", "\n".join(options[key]))
        for field, key in ((self.service, "service"), (self.interval, "interval"), (self.timeout, "timeout")):
            field.set(options[key])
        self.status.configure(text="")

    def read(self, testing=False):
        """Return the settings on screen, or show what is wrong and return None."""
        def seconds(field):
            text = field.get().strip()
            return int(text) if text.isdecimal() else None

        # A test may run before the first address is added.
        options = {"enabled": not testing and self.enabled.instate(["selected"]), "allowed": self.allowed.get("1.0", "end").split(),
                   "blocked": self.blocked.get("1.0", "end").split(), "service": self.service.get().strip(),
                   "interval": seconds(self.interval), "timeout": seconds(self.timeout)}
        try:
            return vpn_settings({"vpnCheck": options})
        except ValueError as error:
            self.status.configure(text=str(error))

    def test(self):
        options = self.read(testing=True)
        if options:
            self.test_button.state(["disabled"])
            self.allow_button.state(["disabled"])
            self.status.configure(text="Checking the address…")
            self.show_test(options, self.view.pool.submit(read_ipv4, options))

    def show_test(self, options, result):
        if not self.window.winfo_exists():
            return
        if not result.done():
            self.view.root.after(100, self.show_test, options, result)
            return
        self.test_button.state(["!disabled"])
        try:
            self.found = result.result()
        except SourceError as error:
            self.status.configure(text=str(error))
            return
        self.status.configure(text=f"{self.found} is {'allowed' if ipv4_allowed(self.found, options) else 'not allowed'}.")
        if self.found.is_global and not ipv4_listed(self.found, options["blocked"] + options["allowed"]):
            self.allow_button.state(["!disabled"])

    def allow(self):
        self.allowed.insert("1.0", f"{self.found}\n")
        self.allow_button.state(["disabled"])
        self.status.configure(text=f"{self.found} added. Select Save to apply.")

    def save(self):
        options = self.read()
        if options:
            try:
                self.view.apply_vpn_settings(options)
            except OSError:
                self.status.configure(text="Windows could not save the settings.")
            else:
                self.window.destroy()


def main():
    parser = argparse.ArgumentParser(description="Subscription limits on the Windows desktop")
    parser.add_argument("--sample", action="store_true", help="show a sample using test data")
    args = parser.parse_args()
    instance = desktop.single_instance()
    if not instance:
        return
    try:
        scale = desktop.enable_dpi()
        root = tk.Tk()
        root.withdraw()
        Widget(root, scale, load_settings(), sample=args.sample)
        root.mainloop()
    finally:
        desktop.kernel32.CloseHandle(instance)


if __name__ == "__main__":
    main()
