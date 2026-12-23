"""Verify that the packaged Windows GUI polls without opening a console."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import subprocess
import time

from desktop import kernel32, single_instance, user32
from providers import PROVIDERS, executable
from widget import load_settings


class ProcessEntry(c.Structure):
    _fields_ = [("size", w.DWORD), ("usage", w.DWORD), ("pid", w.DWORD), ("heap", c.c_size_t),
                ("module", w.DWORD), ("threads", w.DWORD), ("parent", w.DWORD), ("priority", w.LONG),
                ("flags", w.DWORD), ("name", w.WCHAR * 260)]


WIN_EVENT = c.WINFUNCTYPE(None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD)
FOREGROUND, CREATE, SHOW = 3, 0x8000, 0x8002
CONSOLE_CLASSES = {"ConsoleWindowClass", "PseudoConsoleWindow", "CASCADIA_HOSTING_WINDOW_CLASS"}

for library, signature in (
    (kernel32, ("CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)),
    (kernel32, ("Process32FirstW", w.BOOL, w.HANDLE, c.POINTER(ProcessEntry))),
    (kernel32, ("Process32NextW", w.BOOL, w.HANDLE, c.POINTER(ProcessEntry))),
    (user32, ("SetWinEventHook", w.HANDLE, w.DWORD, w.DWORD, w.HMODULE, WIN_EVENT, w.DWORD, w.DWORD, w.DWORD)),
    (user32, ("UnhookWinEvent", w.BOOL, w.HANDLE)),
    (user32, ("GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)),
    (user32, ("GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)),
    (user32, ("PeekMessageW", w.BOOL, c.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT)),
    (user32, ("DispatchMessageW", w.LPARAM, c.POINTER(w.MSG))),
):
    name, result, *arguments = signature
    native = getattr(library, name)
    native.restype, native.argtypes = result, arguments


def processes():
    snapshot = kernel32.CreateToolhelp32Snapshot(2, 0)
    if snapshot == w.HANDLE(-1).value:
        raise c.WinError(c.get_last_error())
    found = {}
    try:
        entry = ProcessEntry(size=c.sizeof(ProcessEntry))
        more = kernel32.Process32FirstW(snapshot, c.byref(entry))
        while more:
            found[entry.pid] = entry.parent, entry.name.lower()
            more = kernel32.Process32NextW(snapshot, c.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return found


def descends_from(pid, ancestor, entries):
    for _ in range(16):
        if pid == ancestor:
            return True
        if pid not in entries:
            break
        pid = entries[pid][0]
    return False


def monitor(child, consoles):
    settings = load_settings()
    clients = {Path(executable(name, settings)).name.lower(): name for name in PROVIDERS}
    if len(clients) != len(PROVIDERS):
        raise RuntimeError("The check requires a distinct executable name for each client.")
    starts = {name: [] for name in PROVIDERS}
    seen = set()
    message = w.MSG()
    settled = None
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        while user32.PeekMessageW(c.byref(message), None, 0, 0, 1):
            user32.DispatchMessageW(c.byref(message))
        if consoles:
            raise RuntimeError(consoles[0])
        if child.poll() is not None:
            raise RuntimeError(f"Widget exited during the poll check: {child.returncode}")
        entries = processes()
        current = time.monotonic()
        active = False
        for pid, (parent, filename) in entries.items():
            if filename not in clients or not descends_from(pid, child.pid, entries):
                continue
            if clients[filename] == "Antigravity" and entries.get(parent, (0, ""))[1] == filename:
                raise RuntimeError("Antigravity launched a nested client during quota polling")
            active = True
            if pid not in seen:
                seen.add(pid)
                times = starts[clients[filename]]
                if not times or current - times[-1] >= 55:
                    times.append(current)
        if all(len(times) >= 3 for times in starts.values()) and not active:
            settled = current if settled is None else settled
            if current - settled >= 1:
                intervals = {name: [finish - start for start, finish in zip(times, times[1:])]
                             for name, times in starts.items()}
                if any(not 55 <= interval <= 70 for values in intervals.values() for interval in values):
                    raise RuntimeError(f"Unexpected poll intervals: {intervals}")
                print("PASS Startup and two retries reached all four clients; "
                      "0 visible consoles, 0 Claude consoles, 0 Grok/Antigravity consoles on the user desktop.")
                return
        else:
            settled = None
        time.sleep(0.06)
    raise RuntimeError(f"Did not observe three complete rounds: {[(name, len(times)) for name, times in starts.items()]}")


def check_update_logs(folder, previous):
    # Three ordinary polls can all fall inside the updater's 15-minute cooldown.
    confirmed = 0
    for path in set(folder.glob("cli-*.log")) - previous:
        log = path.read_text(encoding="utf-8", errors="replace")
        if "Auto-update disabled via environment variable AGY_CLI_DISABLE_AUTO_UPDATE" in log:
            confirmed += 1
    if confirmed < 3:
        raise RuntimeError(f"Antigravity confirmed disabled updates on only {confirmed} of 3 polls")
    print("PASS Antigravity confirmed automatic updates disabled on all 3 polls")


def main():
    instance = single_instance()
    if not instance:
        raise SystemExit("Close the running widget before this check.")
    kernel32.CloseHandle(instance)
    consoles = []
    child = None
    claude_name = Path(executable("Claude", load_settings())).name.lower()
    grok_name = Path(executable("Grok", load_settings())).name.lower()
    antigravity_name = Path(executable("Antigravity", load_settings())).name.lower()

    @WIN_EVENT
    def observe(_hook, event, hwnd, object_id, child_id, _thread, _moment):
        if not hwnd or object_id or child_id or user32.GetAncestor(hwnd, 2) != hwnd:
            return
        classname = c.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, classname, len(classname))
        if event == CREATE and classname.value == "ConsoleWindowClass":
            pid = w.DWORD()
            user32.GetWindowThreadProcessId(hwnd, c.byref(pid))
            entries = processes()
            if child and descends_from(pid.value, child.pid, entries):
                name = entries.get(pid.value, (0, ""))[1]
                title = c.create_unicode_buffer(512)
                user32.GetWindowTextW(hwnd, title, len(title))
                for client, filename in (("Grok", grok_name), ("Antigravity", antigravity_name)):
                    if name == filename or filename in title.value.lower():
                        consoles.append(f"Observed a {client} console window on the user desktop")
                claude_processes = {claude_name, "winpty-agent.exe"}
                if pid.value == child.pid or any(
                        owner in claude_processes and descends_from(pid.value, ancestor, entries)
                        for ancestor, (_, owner) in entries.items()):
                    consoles.append(f"Observed a classic console window created during Claude polling: {name}")
        elif classname.value in CONSOLE_CLASSES and (event == FOREGROUND or user32.IsWindowVisible(hwnd)
                                                       or event == SHOW and classname.value == "ConsoleWindowClass"):
            consoles.append(f"Observed a console show or receive focus: {classname.value}")

    hooks = []
    try:
        for event in (FOREGROUND, CREATE, SHOW):
            hook = user32.SetWinEventHook(event, event, None, observe, 0, 0, 2)
            if not hook:
                raise c.WinError(c.get_last_error())
            hooks.append(hook)
        app = Path(__file__).resolve().parent / "dist" / "LimitsWidget" / "LimitsWidget.exe"
        logs = Path.home() / ".gemini" / "antigravity-cli" / "log"
        previous = set(logs.glob("cli-*.log"))
        with subprocess.Popen([str(app)]) as child:
            try:
                monitor(child, consoles)
                check_update_logs(logs, previous)
            finally:
                if child.poll() is None:
                    child.terminate()
    finally:
        for hook in hooks:
            user32.UnhookWinEvent(hook)


if __name__ == "__main__":
    main()
