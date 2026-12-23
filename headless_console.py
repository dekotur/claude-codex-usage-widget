"""Run an interactive Windows client in a native pseudoconsole."""

import ctypes as c
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
import msvcrt
import os
import subprocess
import tempfile
import time

import _winapi


class ConsoleSize(c.Structure):
    _fields_ = [("columns", w.SHORT), ("rows", w.SHORT)]


class StartupInfo(c.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
                ("title", w.LPWSTR), ("x", w.DWORD), ("y", w.DWORD), ("width", w.DWORD),
                ("height", w.DWORD), ("columns", w.DWORD), ("rows", w.DWORD),
                ("fill", w.DWORD), ("flags", w.DWORD), ("show_window", w.WORD),
                ("reserved_size", w.WORD), ("reserved_bytes", c.c_void_p),
                ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE)]


class StartupInfoEx(c.Structure):
    _fields_ = [("startup", StartupInfo), ("attributes", c.c_void_p)]


class ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


kernel32 = c.WinDLL("kernel32", use_last_error=True)
user32 = c.WinDLL("user32", use_last_error=True)
PVOID, SIZE_T = c.c_void_p, c.c_size_t
PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE = 0x00020016
EXTENDED_STARTUPINFO_PRESENT = 0x00080000
CREATE_UNICODE_ENVIRONMENT = 0x00000400

for name, result, *arguments in (
    ("InitializeProcThreadAttributeList", w.BOOL, PVOID, w.DWORD, w.DWORD, c.POINTER(SIZE_T)),
    ("UpdateProcThreadAttribute", w.BOOL, PVOID, w.DWORD, SIZE_T, PVOID, SIZE_T, PVOID, PVOID),
    ("DeleteProcThreadAttributeList", None, PVOID),
    ("CreateProcessW", w.BOOL, w.LPCWSTR, w.LPWSTR, PVOID, PVOID, w.BOOL, w.DWORD,
     PVOID, w.LPCWSTR, c.POINTER(StartupInfoEx), c.POINTER(ProcessInfo)),
):
    native = getattr(kernel32, name)
    native.restype, native.argtypes = result, arguments

user32.CreateDesktopW.restype = w.HANDLE
user32.CreateDesktopW.argtypes = (w.LPCWSTR, w.LPCWSTR, PVOID, w.DWORD, w.DWORD, PVOID)
user32.CloseDesktop.restype = w.BOOL
user32.CloseDesktop.argtypes = (w.HANDLE,)


def run_hidden_desktop(command, cwd, timeout, *, env=None):
    """Run a console client and all of its children off the user's desktop."""
    flags = subprocess.CREATE_NEW_CONSOLE
    environment = None
    if env is not None:
        # CreateProcessW requires a sorted, double-NUL-terminated Unicode block.
        environment = c.create_unicode_buffer("".join(f"{key}={env[key]}\0" for key in sorted(env, key=str.upper)))
        flags |= CREATE_UNICODE_ENVIRONMENT
    client = os.path.splitext(os.path.basename(command[0]))[0]
    name = f"LimitsWidgetHidden{os.getpid()}{client}"
    desktop = user32.CreateDesktopW(name, None, None, 0, 0x10000000, None)
    if not desktop:
        raise c.WinError(c.get_last_error())
    try:
        with tempfile.TemporaryFile("w+b", dir=cwd) as output, \
                tempfile.TemporaryFile("w+b", dir=cwd) as error, open(os.devnull, "rb") as stdin:
            handles = [msvcrt.get_osfhandle(file.fileno()) for file in (stdin, output, error)]
            for handle in handles:
                os.set_handle_inheritable(handle, True)
            try:
                startup = StartupInfoEx()
                startup.startup.cb = c.sizeof(StartupInfo)
                startup.startup.desktop = f"WinSta0\\{name}"
                startup.startup.flags = _winapi.STARTF_USESHOWWINDOW | _winapi.STARTF_USESTDHANDLES
                startup.startup.show_window = _winapi.SW_HIDE
                startup.startup.stdin, startup.startup.stdout, startup.startup.stderr = map(w.HANDLE, handles)
                info = ProcessInfo()
                args = c.create_unicode_buffer(subprocess.list2cmdline(command))
                if not kernel32.CreateProcessW(command[0], args, None, None, True, flags,
                                               environment, str(cwd), c.byref(startup), c.byref(info)):
                    raise c.WinError(c.get_last_error())
            finally:
                for handle in handles:
                    os.set_handle_inheritable(handle, False)
            _winapi.CloseHandle(info.thread)
            try:
                if _winapi.WaitForSingleObject(info.process, int(timeout * 1000)) == _winapi.WAIT_TIMEOUT:
                    _winapi.TerminateProcess(info.process, 1)
                    _winapi.WaitForSingleObject(info.process, 2000)
                    raise subprocess.TimeoutExpired(command, timeout)
                code = _winapi.GetExitCodeProcess(info.process)
            finally:
                _winapi.CloseHandle(info.process)
            output.seek(0)
            error.seek(0)
            return subprocess.CompletedProcess(command, code, output.read().decode("utf-8-sig", "replace"),
                                               error.read().decode("utf-8-sig", "replace"))
    finally:
        user32.CloseDesktop(desktop)


def start_process(command, cwd, console):
    size = SIZE_T()
    kernel32.InitializeProcThreadAttributeList(None, 1, 0, c.byref(size))
    attributes = c.create_string_buffer(size.value)
    if not kernel32.InitializeProcThreadAttributeList(attributes, 1, 0, c.byref(size)):
        raise c.WinError(c.get_last_error())
    try:
        if not kernel32.UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
                                                  console, c.sizeof(w.HANDLE), None, None):
            raise c.WinError(c.get_last_error())
        startup = StartupInfoEx(attributes=c.cast(attributes, PVOID))
        startup.startup.cb = c.sizeof(startup)
        # Null standard handles let the pseudoconsole supply them even when the parent is redirected.
        startup.startup.flags = _winapi.STARTF_USESHOWWINDOW | _winapi.STARTF_USESTDHANDLES
        startup.startup.show_window = _winapi.SW_HIDE
        info = ProcessInfo()
        args = c.create_unicode_buffer(subprocess.list2cmdline(command))
        if not kernel32.CreateProcessW(command[0], args, None, None, False, EXTENDED_STARTUPINFO_PRESENT,
                                       None, str(cwd), c.byref(startup), c.byref(info)):
            raise c.WinError(c.get_last_error())
        _winapi.CloseHandle(info.thread)
        return info.process
    finally:
        kernel32.DeleteProcThreadAttributeList(attributes)


class Terminal:
    def __init__(self, input_pipe, output_pipe):
        self.input_pipe = input_pipe
        self.output_pipe = output_pipe

    def read(self, timeout=0.35):
        deadline = time.monotonic() + timeout
        while True:
            try:
                available, _ = _winapi.PeekNamedPipe(self.output_pipe, 0)
                if available:
                    data, _ = _winapi.ReadFile(self.output_pipe, min(available, 8192))
                    return data
            except BrokenPipeError:
                return b""
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            time.sleep(min(remaining, 0.02))

    def write(self, text):
        _winapi.WriteFile(self.input_pipe, text.encode("utf-8"))


@contextmanager
def open_terminal(command, cwd, rows, columns):
    try:
        create = kernel32.CreatePseudoConsole
        close = kernel32.ClosePseudoConsole
    except AttributeError as error:
        raise OSError("This Windows version does not support pseudoconsoles.") from error
    create.restype = c.HRESULT
    create.argtypes = (ConsoleSize, w.HANDLE, w.HANDLE, w.DWORD, c.POINTER(w.HANDLE))
    close.restype, close.argtypes = None, (w.HANDLE,)

    # Close the output pipe before the pseudoconsole, which can wait for output on older Windows.
    with ExitStack() as session, ExitStack() as pipes:
        with ExitStack() as console_ends:
            input_read, input_write = _winapi.CreatePipe(None, 0)
            console_ends.callback(_winapi.CloseHandle, input_read)
            pipes.callback(_winapi.CloseHandle, input_write)
            output_read, output_write = _winapi.CreatePipe(None, 0)
            pipes.callback(_winapi.CloseHandle, output_read)
            console_ends.callback(_winapi.CloseHandle, output_write)
            console = w.HANDLE()
            create(ConsoleSize(columns, rows), input_read, output_write, 0, c.byref(console))
            session.callback(close, console)
            process = start_process(command, cwd, console)
            session.callback(_winapi.CloseHandle, process)
        try:
            yield Terminal(input_write, output_read)
        finally:
            if _winapi.WaitForSingleObject(process, 0) == _winapi.WAIT_TIMEOUT:
                try:
                    _winapi.TerminateProcess(process, 1)
                except PermissionError:
                    if _winapi.WaitForSingleObject(process, 0) == _winapi.WAIT_TIMEOUT:
                        raise
                _winapi.WaitForSingleObject(process, 2000)
