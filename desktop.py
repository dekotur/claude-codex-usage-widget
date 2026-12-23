"""Place the widget in Explorer's desktop window and keep its location on-screen."""

import ctypes as c
from ctypes import wintypes as w

user32 = c.WinDLL("user32", use_last_error=True)
kernel32 = c.WinDLL("kernel32", use_last_error=True)
shell32 = c.WinDLL("shell32")
comctl32 = c.WinDLL("comctl32")
ENUMPROC = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
SUBCLASSPROC = c.WINFUNCTYPE(w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.WPARAM, w.WPARAM)


class MonitorInfo(c.Structure):
    _fields_ = [("size", w.DWORD), ("monitor", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


class NotifyIconData(c.Structure):
    _fields_ = [("size", w.DWORD), ("window", w.HWND), ("id", w.UINT), ("flags", w.UINT),
                ("message", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128),
                ("state", w.DWORD), ("mask", w.DWORD), ("info", w.WCHAR * 256), ("version", w.UINT),
                ("title", w.WCHAR * 64), ("info_flags", w.DWORD), ("guid", w.BYTE * 16), ("balloon", w.HICON)]


class NotifyIconId(c.Structure):
    _fields_ = [("size", w.DWORD), ("window", w.HWND), ("id", w.UINT), ("guid", w.BYTE * 16)]


for library, signature in (
    (user32, ("SetProcessDpiAwarenessContext", w.BOOL, w.HANDLE)),
    (user32, ("GetDpiForSystem", w.UINT)),
    (user32, ("GetAncestor", w.HWND, w.HWND, w.UINT)),
    (user32, ("GetShellWindow", w.HWND)),
    (user32, ("GetParent", w.HWND, w.HWND)),
    (user32, ("FindWindowExW", w.HWND, w.HWND, w.HWND, w.LPCWSTR, w.LPCWSTR)),
    (user32, ("EnumWindows", w.BOOL, ENUMPROC, w.LPARAM)),
    (user32, ("IsWindowVisible", w.BOOL, w.HWND)),
    (user32, ("GetWindowLongW", w.LONG, w.HWND, c.c_int)),
    (user32, ("SetWindowLongW", w.LONG, w.HWND, c.c_int, w.LONG)),
    (user32, ("SetParent", w.HWND, w.HWND, w.HWND)),
    (user32, ("SetLayeredWindowAttributes", w.BOOL, w.HWND, w.DWORD, w.BYTE, w.DWORD)),
    (user32, ("ShowWindow", w.BOOL, w.HWND, c.c_int)),
    (user32, ("SetForegroundWindow", w.BOOL, w.HWND)),
    (user32, ("SetWindowPos", w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)),
    (user32, ("SetWindowRgn", c.c_int, w.HWND, w.HRGN, w.BOOL)),
    (user32, ("ScreenToClient", w.BOOL, w.HWND, c.POINTER(w.POINT))),
    (user32, ("GetCapture", w.HWND)),
    (user32, ("GetCursorPos", w.BOOL, c.POINTER(w.POINT))),
    (user32, ("IsChild", w.BOOL, w.HWND, w.HWND)),
    (user32, ("WindowFromPoint", w.HWND, w.POINT)),
    (user32, ("GetWindowRect", w.BOOL, w.HWND, c.POINTER(w.RECT))),
    (user32, ("MonitorFromPoint", w.HMONITOR, w.POINT, w.DWORD)),
    (user32, ("GetMonitorInfoW", w.BOOL, w.HMONITOR, c.POINTER(MonitorInfo))),
    (user32, ("CreateIcon", w.HICON, w.HINSTANCE, c.c_int, c.c_int, w.BYTE, w.BYTE, w.LPVOID, w.LPVOID)),
    (user32, ("DestroyIcon", w.BOOL, w.HICON)),
    (user32, ("RegisterWindowMessageW", w.UINT, w.LPCWSTR)),
    (shell32, ("Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(NotifyIconData))),
    (shell32, ("Shell_NotifyIconGetRect", w.LONG, c.POINTER(NotifyIconId), c.POINTER(w.RECT))),
    (comctl32, ("SetWindowSubclass", w.BOOL, w.HWND, SUBCLASSPROC, w.WPARAM, w.WPARAM)),
    (comctl32, ("RemoveWindowSubclass", w.BOOL, w.HWND, SUBCLASSPROC, w.WPARAM)),
    (comctl32, ("DefSubclassProc", w.LPARAM, w.HWND, w.UINT, w.WPARAM, w.LPARAM)),
    (kernel32, ("CreateMutexW", w.HANDLE, w.LPVOID, w.BOOL, w.LPCWSTR)),
    (kernel32, ("CloseHandle", w.BOOL, w.HANDLE)),
):
    name, result, *arguments = signature
    function = getattr(library, name)
    function.restype = result
    function.argtypes = arguments

gdi32 = c.WinDLL("gdi32")
gdi32.CreateRoundRectRgn.argtypes = [c.c_int] * 6
gdi32.CreateRoundRectRgn.restype = w.HRGN
gdi32.DeleteObject.argtypes = [w.HANDLE]
gdi32.DeleteObject.restype = w.BOOL

GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_CHILD = 0x40000000
WS_POPUP = 0x80000000
WS_CLIPSIBLINGS = 0x04000000
WS_EX_TOOLWINDOW = 0x80
WS_EX_TOPMOST = 0x08
WS_EX_APPWINDOW = 0x40000
WS_EX_LAYERED = 0x80000
WS_EX_NOREDIRECTIONBITMAP = 0x200000
WS_EX_NOACTIVATE = 0x08000000
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
TRAY_MESSAGE = 0x8001  # WM_APP + 1
WM_CONTEXTMENU = 0x007B
WM_MOUSEMOVE, NIN_POPUPOPEN = 0x0200, 0x0406
NIM_ADD, NIM_DELETE, NIM_SETVERSION = 0, 2, 4
NIF_MESSAGE, NIF_ICON = 1, 2


def enable_dpi():
    user32.SetProcessDpiAwarenessContext(-2)  # Match Explorer's system DPI context.
    return user32.GetDpiForSystem() / 96


def single_instance():
    c.set_last_error(0)
    handle = kernel32.CreateMutexW(None, False, r"Local\LimitsWidget.Desktop")
    if not handle:
        raise c.WinError(c.get_last_error())
    if c.get_last_error() == 183:
        kernel32.CloseHandle(handle)
        return None
    return handle


def desktop_host():
    shell = user32.GetShellWindow()
    if not shell:
        return None
    if user32.FindWindowExW(shell, None, "SHELLDLL_DefView", None):
        return shell
    candidate = None

    @ENUMPROC
    def find(window, _):
        nonlocal candidate
        if user32.IsWindowVisible(window) and user32.FindWindowExW(window, None, "SHELLDLL_DefView", None):
            candidate = window
            return False
        return True

    user32.EnumWindows(find, 0)
    return candidate


def window_id(widget):
    return user32.GetAncestor(widget.winfo_id(), 2)  # Top-level Tk wrapper before reparenting.


def cursor():
    point = w.POINT()
    user32.GetCursorPos(c.byref(point))
    return point.x, point.y


def pointer_over(window):
    hit = user32.WindowFromPoint(w.POINT(*cursor()))
    return hit == window or user32.IsChild(window, hit)


def origin(window):
    rect = w.RECT()
    user32.GetWindowRect(window, c.byref(rect))
    return rect.left, rect.top


def work_area(point):
    monitor = user32.MonitorFromPoint(w.POINT(*point), 2)
    info = MonitorInfo(size=c.sizeof(MonitorInfo))
    if not user32.GetMonitorInfoW(monitor, c.byref(info)):
        raise c.WinError(c.get_last_error())
    return info.work


def clamp(point, width, height, area=None):
    x, y = point
    if area is None:
        area = work_area((x + width // 2, y + height // 2))
    return (min(max(x, area.left), max(area.left, area.right - width)),
            min(max(y, area.top), max(area.top, area.bottom - height)))


def percent_icon():
    # Explorer scales the 32-bit icon down to the taskbar's current DPI.
    pixels = (w.DWORD * (64 * 64))()
    mask = (w.BYTE * (64 * 8))()
    for y in range(64):
        for x in range(64):
            if max(13 - x, x - 50, 0) ** 2 + max(13 - y, y - 50, 0) ** 2 > 13 ** 2:
                continue
            slash = abs(x + y - 63) <= 4 and abs(x - y) <= 38
            ring = any(4 ** 2 <= (x - p) ** 2 + (y - p) ** 2 <= 10 ** 2 for p in (19, 44))
            pixels[y * 64 + x] = 0xFFFFFFFF if slash or ring else 0xFF121317
    return user32.CreateIcon(None, 64, 64, 1, 32, mask, pixels)


def popup_point(rect, width, height, gap):
    x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    area = work_area((x, y))
    top = rect.top - height - gap if rect.top - area.top >= height + gap else rect.bottom + gap
    return clamp((x - width // 2, top), width, height, area)


class TrayIcon:
    """Receive Explorer notifications on the popup's Tk thread, even while it is hidden."""

    def __init__(self, window, on_hover, on_menu):
        # The widget provides its own hover panel, so omit Explorer's tooltip text.
        self.data = NotifyIconData(size=c.sizeof(NotifyIconData), window=window, id=1, flags=NIF_MESSAGE | NIF_ICON,
                                   message=TRAY_MESSAGE, icon=percent_icon(), version=4)
        self.identifier = NotifyIconId(c.sizeof(NotifyIconId), window, self.data.id)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        self.on_hover = on_hover
        self.on_menu = on_menu
        self.callback = SUBCLASSPROC(self.handle_message)
        if not self.data.icon or not comctl32.SetWindowSubclass(window, self.callback, 1, 0):
            if self.data.icon:
                user32.DestroyIcon(self.data.icon)
            raise c.WinError(c.get_last_error())
        self.add()

    def add(self):
        if shell32.Shell_NotifyIconW(NIM_ADD, c.byref(self.data)):
            shell32.Shell_NotifyIconW(NIM_SETVERSION, c.byref(self.data))

    def handle_message(self, window, message, wp, lp, _id, _data):
        if message == TRAY_MESSAGE:
            event = lp & 0xFFFF
            if event == WM_CONTEXTMENU:
                self.on_menu()
            elif event in (WM_MOUSEMOVE, NIN_POPUPOPEN):
                self.on_hover()
            return 0
        if message == self.taskbar_created:
            self.add()
        return comctl32.DefSubclassProc(window, message, wp, lp)

    def bounds(self):
        rect = w.RECT()
        if shell32.Shell_NotifyIconGetRect(c.byref(self.identifier), c.byref(rect)) == 0:
            return rect

    def close(self):
        shell32.Shell_NotifyIconW(NIM_DELETE, c.byref(self.data))
        comctl32.RemoveWindowSubclass(self.data.window, self.callback, 1)
        user32.DestroyIcon(self.data.icon)


def attach(window, host, width, height, radius):
    style = user32.GetWindowLongW(window, GWL_STYLE)
    extended = user32.GetWindowLongW(window, GWL_EXSTYLE)
    if extended & WS_EX_TOPMOST:
        user32.SetWindowPos(window, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)
    user32.SetWindowLongW(window, GWL_STYLE, (style & ~WS_POPUP) | WS_CHILD | WS_CLIPSIBLINGS)
    # Discard the old desktop or popup surface before attaching to Explorer.
    user32.SetWindowLongW(window, GWL_EXSTYLE, (extended & ~(WS_EX_APPWINDOW | WS_EX_TOPMOST | WS_EX_LAYERED))
                         | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
    user32.SetParent(window, host)
    if user32.GetParent(window) != host:
        raise c.WinError(c.get_last_error())
    if user32.GetWindowLongW(host, GWL_EXSTYLE) & WS_EX_NOREDIRECTIONBITMAP:
        # Explorer's raised desktop composites child windows that have their own surface.
        style = user32.GetWindowLongW(window, GWL_EXSTYLE)
        user32.SetWindowLongW(window, GWL_EXSTYLE, style | WS_EX_LAYERED)
        user32.SetLayeredWindowAttributes(window, 0, 255, 2)
    round_corners(window, width, height, radius)


def round_corners(window, width, height, radius):
    region = gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius, radius)
    if region and not user32.SetWindowRgn(window, region, True):
        gdi32.DeleteObject(region)


def prevent_activation(window):
    style = user32.GetWindowLongW(window, GWL_EXSTYLE)
    user32.SetWindowLongW(window, GWL_EXSTYLE, style | WS_EX_NOACTIVATE)


def detach(window):
    c.set_last_error(0)
    if not user32.SetParent(window, None) and c.get_last_error():
        raise c.WinError(c.get_last_error())
    style = user32.GetWindowLongW(window, GWL_STYLE)
    user32.SetWindowLongW(window, GWL_STYLE, (style & ~WS_CHILD) | WS_POPUP)


def move(window, host, point, width, height):
    native_point = w.POINT(*point)
    if host:
        user32.ScreenToClient(host, c.byref(native_point))
    user32.SetWindowPos(window, None if host else HWND_TOPMOST, native_point.x, native_point.y, width, height,
                        SWP_NOACTIVATE | SWP_FRAMECHANGED | SWP_SHOWWINDOW)
