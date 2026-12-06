"""Win32 helpers: monitors, browser lookup, desktop layer, audio device, input forwarding."""
import ctypes
import ctypes.wintypes as wt
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from dataclasses import dataclass

user32 = ctypes.windll.user32
HWND = wt.HWND
LRESULT = ctypes.c_ssize_t
CREATE_NO_WINDOW = 0x08000000
DEVNULL = subprocess.DEVNULL

EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, HWND, wt.LPARAM)
HookProc = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, wt.WPARAM, wt.LPARAM)
MonitorEnumProc = ctypes.WINFUNCTYPE(wt.BOOL, ctypes.c_void_p, ctypes.c_void_p,
                                     ctypes.POINTER(wt.RECT), wt.LPARAM)


def set_dpi_awareness():
    """Per-monitor DPI awareness so every screen reports real pixels."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            user32.SetProcessDPIAware()
        except Exception:
            pass


user32.FindWindowW.restype = HWND
user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
user32.FindWindowExW.restype = HWND
user32.FindWindowExW.argtypes = [HWND, HWND, wt.LPCWSTR, wt.LPCWSTR]
user32.SetParent.restype = HWND
user32.SetParent.argtypes = [HWND, HWND]
user32.IsWindow.argtypes = [HWND]
user32.GetWindowRect.argtypes = [HWND, ctypes.POINTER(wt.RECT)]
user32.IsWindowVisible.argtypes = [HWND]
user32.GetClassNameW.argtypes = [HWND, wt.LPWSTR, ctypes.c_int]
user32.SetWindowPos.argtypes = [HWND, HWND, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, ctypes.c_int, wt.UINT]
user32.SendMessageTimeoutW.argtypes = [HWND, wt.UINT, wt.WPARAM, wt.LPARAM,
                                       wt.UINT, wt.UINT, ctypes.c_void_p]
user32.SetWindowLongPtrW.argtypes = [HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.EnumWindows.argtypes = [EnumProc, wt.LPARAM]
user32.EnumChildWindows.argtypes = [HWND, EnumProc, wt.LPARAM]
user32.ScreenToClient.argtypes = [HWND, ctypes.POINTER(wt.POINT)]
user32.PostMessageW.argtypes = [HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.GetForegroundWindow.restype = HWND
user32.GetKeyState.argtypes = [ctypes.c_int]
user32.PeekMessageW.argtypes = [ctypes.POINTER(wt.MSG), HWND, wt.UINT, wt.UINT, wt.UINT]
user32.WindowFromPoint.restype = HWND
user32.WindowFromPoint.argtypes = [wt.POINT]
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetWindowThreadProcessId.argtypes = [HWND, ctypes.POINTER(wt.DWORD)]
user32.GetWindowThreadProcessId.restype = wt.DWORD
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.SystemParametersInfoW.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.UINT]
user32.SetWindowsHookExW.restype = ctypes.c_void_p
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HookProc, wt.HINSTANCE, wt.DWORD]
user32.CallNextHookEx.restype = LRESULT
user32.CallNextHookEx.argtypes = [ctypes.c_void_p, ctypes.c_int, wt.WPARAM, wt.LPARAM]
user32.UnhookWindowsHookEx.argtypes = [ctypes.c_void_p]
user32.EnumDisplayMonitors.argtypes = [ctypes.c_void_p, ctypes.c_void_p, MonitorEnumProc, wt.LPARAM]
user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = ctypes.c_int
user32.PostThreadMessageW.argtypes = [wt.DWORD, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.ShowWindow.argtypes = [HWND, ctypes.c_int]
user32.GetDoubleClickTime.restype = wt.UINT
user32.SendInput.restype = wt.UINT
user32.SendInput.argtypes = [wt.UINT, ctypes.c_void_p, ctypes.c_int]
kernel32 = ctypes.windll.kernel32
kernel32.GetCurrentThreadId.restype = wt.DWORD
kernel32.GetCurrentThread.restype = ctypes.c_void_p
kernel32.SetThreadPriority.argtypes = [ctypes.c_void_p, ctypes.c_int]
WM_QUIT, WM_USER = 0x0012, 0x0400

GWL_STYLE = -16
WS_CHILD = 0x40000000
WS_VISIBLE = 0x10000000
SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x0001, 0x0002, 0x0010, 0x0020


# ---------------------------------------------------------------- monitors
class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("rcMonitor", wt.RECT), ("rcWork", wt.RECT),
                ("dwFlags", wt.DWORD), ("szDevice", wt.WCHAR * 32)]


@dataclass
class Monitor:
    device: str
    rect: tuple      # full monitor (l, t, r, b), virtual-screen pixels
    work: tuple      # minus taskbar
    primary: bool
    dpi: int = 96

    @property
    def width(self):
        return self.rect[2] - self.rect[0]

    @property
    def height(self):
        return self.rect[3] - self.rect[1]

    @property
    def number(self):
        m = re.search(r"(\d+)$", self.device)
        return m.group(1) if m else "?"

    @property
    def name(self):
        return f"Display {self.number}"


def list_monitors():
    mons = []
    shcore = ctypes.windll.shcore
    shcore.GetDpiForMonitor.argtypes = [ctypes.c_void_p, ctypes.c_int,
                                        ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]

    def cb(hmon, hdc, rect, lparam):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            dpi = 96
            try:
                dx, dy = ctypes.c_uint(), ctypes.c_uint()
                if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dx), ctypes.byref(dy)) == 0:
                    dpi = dx.value or 96
            except Exception:
                pass
            r, w = mi.rcMonitor, mi.rcWork
            mons.append(Monitor(mi.szDevice, (r.left, r.top, r.right, r.bottom),
                                (w.left, w.top, w.right, w.bottom), bool(mi.dwFlags & 1), dpi))
        return True

    user32.EnumDisplayMonitors(None, None, MonitorEnumProc(cb), 0)
    mons.sort(key=lambda m: m.device)
    return mons


# ----------------------------------------------------------------- browser
def find_browser(setting):
    if setting and setting.lower() != "auto":
        if os.path.exists(setting):
            return setting
        raise RuntimeError(f"Browser path from config not found: {setting}")
    candidates = [shutil.which("msedge"), shutil.which("chrome")]
    for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
        base = os.environ.get(env)
        if base:
            candidates += [
                os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe"),
                os.path.join(base, "Google", "Chrome", "Application", "chrome.exe"),
            ]
    for c in candidates:
        if c and os.path.exists(c):
            return c
    raise RuntimeError('Could not find Edge or Chrome. Set the browser path in the app.')


def chromium_windows():
    found = set()
    buf = ctypes.create_unicode_buffer(256)

    def cb(hwnd, _):
        user32.GetClassNameW(hwnd, buf, 256)
        if buf.value == "Chrome_WidgetWin_1" and user32.IsWindowVisible(hwnd):
            found.add(hwnd)
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return found


def window_pid(hwnd):
    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def kill_tree(pid):
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], creationflags=CREATE_NO_WINDOW,
                       stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, timeout=10)
    except Exception:
        pass


def kill_orphans(profile_root):
    """Kill leftover browsers that still use our profile folders (e.g. after a crash)."""
    ps = ("Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -and "
          "$_.CommandLine.Contains($env:DW_ROOT) -and ($_.Name -eq 'msedge.exe' -or $_.Name -eq 'chrome.exe') } | "
          "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    try:
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       env=dict(os.environ, DW_ROOT=profile_root), creationflags=CREATE_NO_WINDOW,
                       stdin=DEVNULL, stdout=DEVNULL, stderr=DEVNULL, timeout=15)
    except Exception:
        pass


# ------------------------------------------------------------- timing
def timer_resolution(on):
    """1 ms timer ticks instead of ~15 ms, so sleeps and waits in this process stay short."""
    try:
        (ctypes.windll.winmm.timeBeginPeriod if on else ctypes.windll.winmm.timeEndPeriod)(1)
    except Exception:
        pass


# ----------------------------------------------------------- desktop icons
def _icon_list():
    """The desktop's icon list window (SysListView32), wherever Explorer keeps it."""
    found = []

    def cb(hwnd, _):
        view = user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None)
        if view:
            lv = user32.FindWindowExW(view, None, "SysListView32", None)
            if lv:
                found.append(lv)
                return False
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return found[0] if found else None


def hide_desktop_icons(on, marker):
    """Hide the desktop icons so they can never react to the pointer (the wallpaper owns the desktop).

    A marker file records that WE hid them, so icons the user hid themselves are never switched
    back on, and a crash or a killed process is repaired the next time the app starts.
    """
    lv = _icon_list()
    if not lv:
        return False
    if on:
        if user32.IsWindowVisible(lv):
            try:
                open(marker, "w").close()
            except OSError:
                pass
            user32.ShowWindow(lv, 0)                    # SW_HIDE
    elif os.path.exists(marker):
        user32.ShowWindow(lv, 5)                        # SW_SHOW
        try:
            os.remove(marker)
        except OSError:
            pass
    return True


# --------------------------------------------------------- desktop layer
def desktop_ready():
    """True once Explorer's desktop and at least one monitor exist (matters at login)."""
    try:
        return bool(user32.FindWindowW("Progman", None)) and bool(list_monitors())
    except Exception:
        return False


def get_desktop_layer():
    progman = user32.FindWindowW("Progman", None)
    user32.SendMessageTimeoutW(progman, 0x052C, 0xD, 1, 0, 1000, None)
    w = user32.FindWindowExW(progman, None, "WorkerW", None)  # newer Windows 11
    if w:
        return w
    result = []

    def cb(hwnd, _):
        if user32.FindWindowExW(hwnd, None, "SHELLDLL_DefView", None):
            sib = user32.FindWindowExW(None, hwnd, "WorkerW", None)
            if sib:
                result.append(sib)
        return True

    user32.EnumWindows(EnumProc(cb), 0)
    return result[0] if result else progman


def parent_to_desktop(hwnd, layer, x, y, w, h):
    """Attach hwnd to the desktop layer; x/y are screen coordinates."""
    pt = wt.POINT(x, y)
    user32.ScreenToClient(layer, ctypes.byref(pt))   # layer origin = virtual-screen origin
    user32.SetParent(hwnd, layer)
    user32.SetWindowLongPtrW(hwnd, GWL_STYLE, WS_CHILD | WS_VISIBLE)
    user32.SetWindowPos(hwnd, None, pt.x, pt.y, w, h, SWP_NOACTIVATE | SWP_FRAMECHANGED)


def _render_rect(hwnd):
    """Screen rect of the browser's page area (the child window that really shows the page)."""
    found = []

    def cb(child, _):
        if _class_of(child) == "Chrome_RenderWidgetHostHWND":
            found.append(child)
            return False
        return True

    user32.EnumChildWindows(hwnd, EnumProc(cb), 0)
    if not found:
        return None
    r = wt.RECT()
    if not user32.GetWindowRect(found[0], ctypes.byref(r)):
        return None
    return r


def fit_content(hwnd, layer, rect, fix_top, sleep, tries=8):
    """Grow / shift the browser window until its PAGE exactly fills `rect` (screen pixels).

    A Chromium window keeps invisible borders (about 8 px left, right and bottom) that stay
    after it is turned into a child of the desktop, which left a gap round the wallpaper.
    The page's own child window tells us where the page really is, so we measure the
    difference on each side and enlarge the window by exactly that. fix_top=False leaves the
    top alone (title bar kept visible). Returns True once all four sides are within 1 px.
    """
    l, t, r, b = rect
    for _ in range(tries):
        page = _render_rect(hwnd)
        win = wt.RECT()
        if page is None or not user32.GetWindowRect(hwnd, ctypes.byref(win)):
            sleep(0.3)                         # the page window is made a moment after the frame
            continue
        dl = page.left - l
        dt = (page.top - t) if fix_top else 0
        dr = r - page.right
        db = b - page.bottom
        if max(abs(dl), abs(dt), abs(dr), abs(db)) <= 1:
            return True
        nl, nt = win.left - dl, win.top - dt
        nr, nb = win.right + dr, win.bottom + db
        pt = wt.POINT(nl, nt)
        user32.ScreenToClient(layer, ctypes.byref(pt))
        user32.SetWindowPos(hwnd, None, pt.x, pt.y, nr - nl, nb - nt, SWP_NOACTIVATE)
        sleep(0.3)                             # let Chromium lay the page out again, then re-measure
    return False


def grow_window(hwnd, layer, dw, dh):
    """Make the window dw / dh pixels wider / taller, keeping its top-left corner where it is."""
    win = wt.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(win)):
        return
    pt = wt.POINT(win.left, win.top)
    user32.ScreenToClient(layer, ctypes.byref(pt))
    user32.SetWindowPos(hwnd, None, pt.x, pt.y, win.right - win.left + dw,
                        win.bottom - win.top + dh, SWP_NOACTIVATE)


def covered_by_fullscreen(rect, own):
    """True if the foreground window (not the desktop/taskbar, not ours) fills this monitor rect."""
    fg = user32.GetForegroundWindow()
    if not fg or fg in own or not user32.IsWindowVisible(fg) or user32.IsIconic(fg):
        return False
    if _class_of(fg) in DESKTOP_CLASSES or _class_of(fg) in ("Shell_TrayWnd", "Shell_SecondaryTrayWnd"):
        return False
    r = wt.RECT()
    if not user32.GetWindowRect(fg, ctypes.byref(r)):
        return False
    l, t, rr, b = rect
    return r.left <= l and r.top <= t and r.right >= rr and r.bottom >= b


def raise_window(hwnd):
    user32.SetWindowPos(hwnd, None, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)


def keep_awake(on):
    """Stop Windows turning the display off / sleeping (call from one persistent thread)."""
    k = ctypes.windll.kernel32
    k.SetThreadExecutionState.argtypes = [ctypes.c_uint]
    k.SetThreadExecutionState.restype = ctypes.c_uint
    ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x1, 0x2
    k.SetThreadExecutionState(ES_CONTINUOUS | ((ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) if on else 0))


def pump():
    msg = wt.MSG()
    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))


# ------------------------------------------------------- audio device
# Reads which playback device Windows currently uses as its default (Core Audio, plain ctypes).
# The engine compares it between polls so a browser can be restarted when the default changes
# (e.g. USB speaker -> Bluetooth headphones), because Chromium does not always follow the switch.
class _GUID(ctypes.Structure):
    _fields_ = [("Data1", wt.DWORD), ("Data2", wt.WORD), ("Data3", wt.WORD), ("Data4", ctypes.c_ubyte * 8)]


class _PROPERTYKEY(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", wt.DWORD)]


class _PROPVARIANT(ctypes.Structure):          # 16 bytes on x86, 24 on x64 - same as the Windows one
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("ptr", ctypes.c_void_p), ("pad", ctypes.c_void_p)]


def _guid(text):
    return _GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_CLSID_MMDEVICEENUMERATOR = _guid("BCDE0395-E52F-467C-8E3D-C4579291692E")
_IID_IMMDEVICEENUMERATOR = _guid("A95664D2-9614-4F35-A746-DE8DB63617E6")
_PKEY_DEVICE_FRIENDLYNAME = _PROPERTYKEY(_guid("A45C254E-DF1C-4EFC-8020-0E0AC5ECA4E1"), 14)
_ole32 = ctypes.windll.ole32
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_ole32.CoTaskMemFree.restype = None
_com_ready = set()                             # threads that already called CoInitializeEx


def _vcall(obj, index, argtypes, *args):
    """Call method number `index` of a COM interface pointer."""
    vtbl = ctypes.cast(ctypes.cast(obj, ctypes.POINTER(ctypes.c_void_p))[0], ctypes.POINTER(ctypes.c_void_p))
    fn = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, *argtypes)(vtbl[index])
    return fn(obj, *args)


def default_audio_device():
    """(endpoint id, friendly name) of the Windows default playback device, or None if unknown."""
    try:
        tid = threading.get_ident()
        if tid not in _com_ready:
            _ole32.CoInitializeEx(None, 2)     # apartment threaded; fine if already initialised
            _com_ready.add(tid)
        enum = ctypes.c_void_p()
        hr = _ole32.CoCreateInstance(ctypes.byref(_CLSID_MMDEVICEENUMERATOR), None, 23,
                                     ctypes.byref(_IID_IMMDEVICEENUMERATOR), ctypes.byref(enum))
        if hr != 0 or not enum:
            return None
        try:
            dev = ctypes.c_void_p()           # IMMDeviceEnumerator::GetDefaultAudioEndpoint(eRender, eConsole)
            if _vcall(enum, 4, (ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)),
                      0, 0, ctypes.byref(dev)) != 0 or not dev:
                return None
            try:
                raw = ctypes.c_void_p()       # IMMDevice::GetId
                if _vcall(dev, 5, (ctypes.POINTER(ctypes.c_void_p),), ctypes.byref(raw)) != 0 or not raw:
                    return None
                dev_id = ctypes.wstring_at(raw.value)
                _ole32.CoTaskMemFree(raw)
                name = dev_id
                store = ctypes.c_void_p()     # IMMDevice::OpenPropertyStore(STGM_READ) -> friendly name
                if _vcall(dev, 4, (ctypes.c_uint, ctypes.POINTER(ctypes.c_void_p)), 0, ctypes.byref(store)) == 0 and store:
                    try:
                        pv = _PROPVARIANT()
                        if _vcall(store, 5, (ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)),
                                  ctypes.byref(_PKEY_DEVICE_FRIENDLYNAME), ctypes.byref(pv)) == 0:
                            if pv.vt == 31 and pv.ptr:         # VT_LPWSTR
                                name = ctypes.wstring_at(pv.ptr)
                            _ole32.PropVariantClear(ctypes.byref(pv))
                    finally:
                        _vcall(store, 2, ())
                return dev_id, name
            finally:
                _vcall(dev, 2, ())
        finally:
            _vcall(enum, 2, ())
    except Exception:
        return None


# ----------------------------------------------------- input forwarding
# The desktop icon layer swallows input, so we watch mouse/keyboard globally and,
# while the pointer is over the bare desktop, re-send events to the browser window
# of whichever screen the pointer is on. Typing that goes to the wallpaper is held
# back from the desktop, which would otherwise act on it too (alert sound, previews).
WH_KEYBOARD_LL, WH_MOUSE_LL = 13, 14
WM_MOUSEMOVE, WM_LBUTTONDOWN, WM_LBUTTONUP = 0x200, 0x201, 0x202
WM_RBUTTONDOWN, WM_RBUTTONUP = 0x204, 0x205
WM_MBUTTONDOWN, WM_MBUTTONUP, WM_MOUSEWHEEL, WM_MOUSEHWHEEL = 0x207, 0x208, 0x20A, 0x20E
WM_KEYUP, WM_SYSKEYUP = 0x101, 0x105
WHEEL_MSGS = (WM_MOUSEWHEEL, WM_MOUSEHWHEEL)
# The hook reports left/right modifier keys; window messages carry the generic Shift / Ctrl / Alt.
GENERIC_VK = {0xA0: 0x10, 0xA1: 0x10, 0xA2: 0x11, 0xA3: 0x11, 0xA4: 0x12, 0xA5: 0x12}
# Typing and editing keys (never Shift / Ctrl / Alt / Win / Caps Lock, which Windows must see).
TYPING_VKS = frozenset([0x08, 0x09, 0x0D, 0x1B, 0x20, *range(0x21, 0x29), 0x2D, 0x2E,
                        *range(0x30, 0x3A), *range(0x41, 0x5B), *range(0x60, 0x70),
                        *range(0xBA, 0xC1), *range(0xDB, 0xE0), 0xE2])
# With Ctrl held, only text editing combinations: Backspace, Delete, Home / End, arrows, A C V X Y Z.
CTRL_EDIT_VKS = frozenset([0x08, 0x2E, *range(0x23, 0x29), *map(ord, "ACVXYZ")])
LVM_GETSELECTEDCOUNT, SMTO_ABORTIFHUNG = 0x1032, 0x0002
DESKTOP_CLASSES = {"SysListView32", "SHELLDLL_DefView", "Progman", "WorkerW"}
UP_TO_DOWN = {WM_LBUTTONUP: WM_LBUTTONDOWN, WM_RBUTTONUP: WM_RBUTTONDOWN, WM_MBUTTONUP: WM_MBUTTONDOWN}
DOWNS = (WM_LBUTTONDOWN, WM_RBUTTONDOWN, WM_MBUTTONDOWN)
MOUSE_MSGS = {WM_MOUSEMOVE, *WHEEL_MSGS, *UP_TO_DOWN, *DOWNS}


class MSLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("mouseData", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [("vkCode", wt.DWORD), ("scanCode", wt.DWORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [("cbSize", wt.DWORD), ("flags", wt.DWORD), ("hwndActive", HWND), ("hwndFocus", HWND),
                ("hwndCapture", HWND), ("hwndMenuOwner", HWND), ("hwndMoveSize", HWND),
                ("hwndCaret", HWND), ("rcCaret", wt.RECT)]


user32.GetGUIThreadInfo.argtypes = [wt.DWORD, ctypes.POINTER(GUITHREADINFO)]


_TLS = threading.local()


def _class_of(hwnd):
    buf = getattr(_TLS, "buf", None)            # one buffer per thread: no allocation per call
    if buf is None:
        buf = _TLS.buf = ctypes.create_unicode_buffer(128)
    user32.GetClassNameW(hwnd, buf, 128)
    return buf.value


def _focused_window():
    """The window that has keyboard focus in the foreground, or None."""
    info = GUITHREADINFO(cbSize=ctypes.sizeof(GUITHREADINFO))
    if not user32.GetGUIThreadInfo(0, ctypes.byref(info)):        # 0 = foreground
        return None
    return info.hwndFocus or None


def _typing_is_for_wallpaper():
    """True while the bare desktop is in front and no desktop icon is selected."""
    if _class_of(user32.GetForegroundWindow()) not in DESKTOP_CLASSES:
        return False
    focus = _focused_window()
    if not focus:
        return True
    kind = _class_of(focus)
    if kind not in DESKTOP_CLASSES:
        # Windows already delivers typing there (the wallpaper window itself after it took
        # focus, or the box for renaming an icon), so forwarding would type twice.
        return False
    if kind == "SysListView32":                  # the icon list: selected icons own the keyboard
        count = ctypes.c_size_t(0)
        if user32.SendMessageTimeoutW(focus, LVM_GETSELECTEDCOUNT, 0, 0, SMTO_ABORTIFHUNG, 100,
                                      ctypes.byref(count)) and count.value:
            return False
    return True


def _hold_back(vk):
    """Should this key be kept from the desktop? Windows and Alt shortcuts always pass."""
    def down(key):
        return bool(user32.GetAsyncKeyState(key) & 0x8000)

    if down(0x5B) or down(0x5C):                 # Windows keys
        return False
    ctrl, alt = down(0x11), down(0x12)
    if ctrl and down(0xA5):                      # AltGr types characters
        ctrl = alt = False
    if alt:
        return False
    return vk in (CTRL_EDIT_VKS if ctrl else TYPING_VKS)


# ---- keyboard through DevTools (Input.dispatchKeyEvent): no window focus needed, like the mouse
KEY_NAMES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Escape", 0x20: " ",
             0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home", 0x25: "ArrowLeft",
             0x26: "ArrowUp", 0x27: "ArrowRight", 0x28: "ArrowDown", 0x2D: "Insert",
             0x2E: "Delete", 0x10: "Shift", 0x11: "Control", 0x12: "Alt", 0x14: "CapsLock"}
KEY_CODES = {0x08: "Backspace", 0x09: "Tab", 0x0D: "Enter", 0x1B: "Escape", 0x20: "Space",
             0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home", 0x25: "ArrowLeft",
             0x26: "ArrowUp", 0x27: "ArrowRight", 0x28: "ArrowDown", 0x2D: "Insert",
             0x2E: "Delete", 0xBA: "Semicolon", 0xBB: "Equal", 0xBC: "Comma", 0xBD: "Minus",
             0xBE: "Period", 0xBF: "Slash", 0xC0: "Backquote", 0xDB: "BracketLeft",
             0xDC: "Backslash", 0xDD: "BracketRight", 0xDE: "Quote"}
CTRL_COMMANDS = {ord("A"): "selectAll", ord("C"): "copy", ord("V"): "paste",
                 ord("X"): "cut", ord("Z"): "undo", ord("Y"): "redo"}
user32.ToUnicodeEx.argtypes = [wt.UINT, wt.UINT, ctypes.c_void_p, wt.LPWSTR, ctypes.c_int,
                               wt.UINT, wt.HKL]
user32.ToUnicodeEx.restype = ctypes.c_int
user32.GetKeyboardLayout.argtypes = [wt.DWORD]
user32.GetKeyboardLayout.restype = wt.HKL


def _typed_text(vk, scan):
    """The character this key types right now ('' for none), using the real modifier state."""
    state = (ctypes.c_ubyte * 256)()
    for key in (0x10, 0x11, 0x12, 0xA0, 0xA1, 0xA2, 0xA3, 0xA4, 0xA5):
        if user32.GetAsyncKeyState(key) & 0x8000:
            state[key] = 0x80
    if user32.GetKeyState(0x14) & 1:
        state[0x14] = 1
    buf = ctypes.create_unicode_buffer(8)
    # flag 0x4: do not disturb the dead-key state of the real keyboard
    n = user32.ToUnicodeEx(vk, scan, state, buf, 8, 0x4, user32.GetKeyboardLayout(0))
    if n == 1 and buf.value >= " " and buf.value != "\x7f":
        return buf.value
    return ""


def _cdp_key_params(down, info):
    vk = GENERIC_VK.get(info.vkCode, info.vkCode)
    mods = ((1 if user32.GetAsyncKeyState(0x12) & 0x8000 else 0)
            | (2 if user32.GetAsyncKeyState(0x11) & 0x8000 else 0)
            | (8 if user32.GetAsyncKeyState(0x10) & 0x8000 else 0))
    altgr = bool(user32.GetAsyncKeyState(0xA5) & 0x8000) and mods & 2
    text = _typed_text(info.vkCode, info.scanCode) if down else ""
    if mods & 2 and not altgr:
        text = ""                                  # Ctrl+letter is a shortcut, not typing
    if 0x41 <= vk <= 0x5A:
        code = "Key" + chr(vk)
    elif 0x30 <= vk <= 0x39:
        code = "Digit" + chr(vk)
    elif 0x70 <= vk <= 0x87:
        code = "F%d" % (vk - 0x6F)
    else:
        code = KEY_CODES.get(vk, "")
    key = text or KEY_NAMES.get(vk) or (chr(vk).lower() if 0x30 <= vk <= 0x5A else "Unidentified")
    if 0x70 <= vk <= 0x87:
        key = "F%d" % (vk - 0x6F)
    params = {"type": ("keyDown" if text else "rawKeyDown") if down else "keyUp",
              "modifiers": mods, "key": key, "code": code,
              "windowsVirtualKeyCode": vk, "nativeVirtualKeyCode": vk}
    if text:
        params["text"] = params["unmodifiedText"] = text
    if down and mods & 2 and not altgr and vk in CTRL_COMMANDS:
        params["commands"] = [CTRL_COMMANDS[vk]]
    return params


def _wheel_setting(action):
    """Windows "lines / characters per wheel notch" setting (3 if unknown or "one page")."""
    value = wt.UINT(3)
    if not user32.SystemParametersInfoW(action, 0, ctypes.byref(value), 0) or value.value > 100:
        return 3
    return value.value


BUTTON_BIT = {WM_LBUTTONDOWN: 1, WM_RBUTTONDOWN: 2, WM_MBUTTONDOWN: 4}   # Chromium's `buttons` mask

# A drag on the wallpaper must not also draw the desktop's selection box. The desktop gets the
# press (so it takes focus and deselects icons) followed at once by a release that we inject.
WM_RELEASE_DESKTOP = 0x8001                        # WM_APP + 1, posted to the hook thread
INJECTED_RELEASE = 0x44575550                      # marks our own release so the hook ignores it
INPUT_MOUSE, MOUSEEVENTF_LEFTUP, MOUSEEVENTF_RIGHTUP, SM_SWAPBUTTON = 0, 0x0004, 0x0010, 23


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wt.LONG), ("dy", wt.LONG), ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class INPUT(ctypes.Structure):                     # MOUSEINPUT is the largest member of the union
    _fields_ = [("type", wt.DWORD), ("mi", MOUSEINPUT)]


def release_left_button():
    """Tell Windows the primary button is up, although it is still physically held."""
    # SendInput speaks in physical buttons: with swapped buttons the primary one is on the right.
    flag = MOUSEEVENTF_RIGHTUP if user32.GetSystemMetrics(SM_SWAPBUTTON) else MOUSEEVENTF_LEFTUP
    event = INPUT(INPUT_MOUSE, MOUSEINPUT(0, 0, 0, flag, 0, INJECTED_RELEASE))
    user32.SendInput(1, ctypes.byref(event), ctypes.sizeof(INPUT))


# ----------------------------------------------------------- icon under the pointer
LVM_HITTEST = 0x1012
PROCESS_VM = 0x0008 | 0x0010 | 0x0020              # operation, read, write
MEM_COMMIT_RESERVE, MEM_RELEASE, PAGE_READWRITE = 0x3000, 0x8000, 0x04


class LVHITTESTINFO(ctypes.Structure):
    _fields_ = [("pt", wt.POINT), ("flags", wt.UINT), ("iItem", ctypes.c_int),
                ("iSubItem", ctypes.c_int), ("iGroup", ctypes.c_int)]


kernel32.OpenProcess.restype = wt.HANDLE
kernel32.OpenProcess.argtypes = [wt.DWORD, wt.BOOL, wt.DWORD]
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualAllocEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD, wt.DWORD]
kernel32.VirtualFreeEx.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wt.DWORD]
kernel32.WriteProcessMemory.argtypes = [wt.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                        ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [wt.HANDLE]


def icon_at(pt):
    """True if a visible desktop icon (picture or label) is at this screen position."""
    view = user32.WindowFromPoint(pt)
    if not view or _class_of(view) != "SysListView32":      # also the case while icons are hidden
        return False
    info = LVHITTESTINFO(pt=wt.POINT(pt.x, pt.y))
    user32.ScreenToClient(view, ctypes.byref(info.pt))
    # The list belongs to Explorer, so the question has to be written into Explorer's memory.
    process = kernel32.OpenProcess(PROCESS_VM, False, window_pid(view))
    if not process:
        return False
    try:
        size = ctypes.sizeof(info)
        remote = kernel32.VirtualAllocEx(process, None, size, MEM_COMMIT_RESERVE, PAGE_READWRITE)
        if not remote:
            return False
        answered = False
        try:
            if not kernel32.WriteProcessMemory(process, remote, ctypes.byref(info), size, None):
                return False
            index = ctypes.c_size_t(0)
            answered = bool(user32.SendMessageTimeoutW(view, LVM_HITTEST, 0, remote, SMTO_ABORTIFHUNG,
                                                       100, ctypes.byref(index)))
            return answered and ctypes.c_int32(index.value & 0xFFFFFFFF).value >= 0      # -1 = none
        finally:
            if answered:      # after a timeout Explorer may still write there: leave the few bytes
                kernel32.VirtualFreeEx(process, remote, 0, MEM_RELEASE)
    finally:
        kernel32.CloseHandle(process)


class _HookThread(threading.Thread):
    """Owns the mouse / keyboard hooks and does nothing but pump messages.

    Windows calls a low-level hook on the thread that installed it, and holds up ALL mouse and
    keyboard input until that thread answers. Pumping from a thread that mostly sleeps made the
    pointer stutter system-wide (and the wallpaper with it); a thread blocked in GetMessage
    answers within microseconds.
    """

    def __init__(self, forwarder):
        super().__init__(daemon=True, name="DeskWallpaperHooks")
        self.fw = forwarder
        self.ready = threading.Event()
        self.tid = 0
        self.hooks = []

    def run(self):
        self.tid = kernel32.GetCurrentThreadId()
        try:
            kernel32.SetThreadPriority(kernel32.GetCurrentThread(), 2)      # THREAD_PRIORITY_HIGHEST
        except Exception:
            pass
        msg = wt.MSG()
        user32.PeekMessageW(ctypes.byref(msg), None, WM_USER, WM_USER, 0)   # creates this thread's queue
        fw = self.fw
        if fw.fwd_mouse:
            self.hooks.append(user32.SetWindowsHookExW(WH_MOUSE_LL, fw._mouse_cb, None, 0))
        if fw.fwd_keys:
            self.hooks.append(user32.SetWindowsHookExW(WH_KEYBOARD_LL, fw._key_cb, None, 0))
        self.ready.set()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_RELEASE_DESKTOP:     # posted by the hook: the press is delivered now
                release_left_button()
                continue
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for h in self.hooks:
            if h:
                user32.UnhookWindowsHookEx(h)
        self.hooks = []

    def stop(self):
        if self.tid:
            user32.PostThreadMessageW(self.tid, WM_QUIT, 0, 0)
        self.join(2)


class InputForwarder:
    """get_windows() returns objects with .rect (monitor rect), .hwnd, .target,
    .scale (DPI factor) and .scroller (cdp.InputSender or None).

    Mouse: moves, buttons and the wheel are replayed into the page through DevTools, so hover,
    dragging and double clicks behave like in a normal browser tab. A press that starts on the
    wallpaper owns the pointer until it is released, even if the pointer leaves the desktop.
    A press on a desktop icon stays with the desktop. swallow_right (used while the icons are
    hidden) sends right clicks to the page only; otherwise they only open Explorer's menu."""

    def __init__(self, get_windows, fwd_mouse, fwd_keys, swallow_right=False):
        self.get_windows = get_windows
        self.fwd_mouse, self.fwd_keys = bool(fwd_mouse), bool(fwd_keys)
        self.swallow_right = bool(swallow_right)
        self.pressed = {}        # DOWN message -> window we forwarded it to
        self.drag = None         # window that owns the pointer while a forwarded button is down
        self.hover = None        # window the pointer is currently over
        self.mask = 0            # forwarded buttons held right now
        self.last_click = (0, 0.0, 0, 0, 0)     # button, time, x, y, count
        self.held = {}           # key held down -> (target hwnd, kept from the desktop, wallpaper window)
        self.thread = None
        self._mouse_cb = HookProc(self._mouse_proc)   # keep refs: no GC
        self._key_cb = HookProc(self._key_proc)

    def install(self):
        self.scroll_lines = _wheel_setting(0x0068)      # SPI_GETWHEELSCROLLLINES
        self.scroll_chars = _wheel_setting(0x006C)      # SPI_GETWHEELSCROLLCHARS
        self.double_click = user32.GetDoubleClickTime() / 1000.0
        if self.fwd_mouse or self.fwd_keys:
            self.thread = _HookThread(self)
            self.thread.start()
            self.thread.ready.wait(3)

    def uninstall(self):
        if self.thread:
            self.thread.stop()
            self.thread = None
        for win in {self.hover, self.drag}:
            if win and win.scroller:
                win.scroller.leave()
        self.pressed.clear()
        self.drag = self.hover = None
        self.mask = 0

    def _window_at(self, x, y):
        for w in self.get_windows():
            l, t, r, b = w.rect
            if l <= x < r and t <= y < b:
                return w
        return None

    def _target(self, w):
        """The child window Chromium actually reads input from."""
        if w.target and user32.IsWindow(w.target):
            return w.target
        now = time.monotonic()
        if now - getattr(w, "target_tried", 0.0) < 1.0:      # Chromium makes it a moment after the
            return w.hwnd                                    # window; do not search on every event
        w.target_tried = now
        found = []

        def cb(hwnd, _):
            if _class_of(hwnd) == "Chrome_RenderWidgetHostHWND":
                found.append(hwnd)
                return False
            return True

        user32.EnumChildWindows(w.hwnd, EnumProc(cb), 0)
        if found:
            w.target = found[0]
            return w.target
        return w.hwnd

    _desk_cache = {}

    @classmethod
    def _over_desktop(cls, pt):
        hwnd = user32.WindowFromPoint(pt)
        if not hwnd:
            return False
        hit = cls._desk_cache.get(hwnd)
        if hit is None:                          # class of a window never changes: look it up once
            if len(cls._desk_cache) > 256:
                cls._desk_cache.clear()
            hit = cls._desk_cache[hwnd] = _class_of(hwnd) in DESKTOP_CLASSES
        return hit

    @staticmethod
    def _modifiers():
        """Chromium modifier mask: 1 Alt, 2 Ctrl, 8 Shift."""
        return ((1 if user32.GetAsyncKeyState(0x12) & 0x8000 else 0)
                | (2 if user32.GetAsyncKeyState(0x11) & 0x8000 else 0)
                | (8 if user32.GetAsyncKeyState(0x10) & 0x8000 else 0))

    def _page_xy(self, win, pt):
        """Screen position -> position inside the page, in CSS pixels."""
        p = wt.POINT(pt.x, pt.y)
        user32.ScreenToClient(self._target(win), ctypes.byref(p))
        return p.x / win.scale, p.y / win.scale

    def _wheel(self, win, msg, info):
        if not win.scroller:
            return
        x, y = self._page_xy(win, info.pt)
        notches = ctypes.c_short((info.mouseData >> 16) & 0xFFFF).value / 120
        shift = bool(user32.GetAsyncKeyState(0x10) & 0x8000)
        horizontal = msg == WM_MOUSEHWHEEL
        # One notch at the default setting of 3 is 100 page pixels, the same as in a normal window.
        amount = notches * (self.scroll_chars if horizontal else self.scroll_lines) * 100 / 3
        if horizontal:
            dx, dy = amount, 0                  # positive = tilted right
        elif shift:
            dx, dy = -amount, 0                 # Shift + wheel scrolls sideways
        else:
            dx, dy = 0, -amount                 # positive wheel = away from you = scroll up
        win.scroller.scroll(x, y, dx, dy, self._modifiers())

    def _clicks(self, bit, pt):
        """1 for a single click, 2 / 3 for quick repeats at the same spot (double / triple click)."""
        now = time.monotonic()
        last_bit, last_t, lx, ly, n = self.last_click
        if (bit == last_bit and now - last_t <= self.double_click
                and abs(pt.x - lx) <= 4 and abs(pt.y - ly) <= 4):
            n = n + 1 if n < 3 else 1
        else:
            n = 1
        self.last_click = (bit, now, pt.x, pt.y, n)
        return n

    def _post_mouse(self, win, msg, info):
        """Fallback when DevTools is not available: post the raw window message."""
        target = self._target(win)
        # our own record of the held buttons: Windows is told early that the left one is up
        flags = (self.mask & 0x0003) | (0x0010 if self.mask & 4 else 0)
        if user32.GetKeyState(0x10) & 0x8000: flags |= 0x0004
        if user32.GetKeyState(0x11) & 0x8000: flags |= 0x0008
        pt = wt.POINT(info.pt.x, info.pt.y)
        user32.ScreenToClient(target, ctypes.byref(pt))
        user32.PostMessageW(target, msg, flags, ((pt.y & 0xFFFF) << 16) | (pt.x & 0xFFFF))

    def _leave(self, win):
        if win and win.scroller:
            win.scroller.leave()

    def _mouse(self, msg, info):
        """Handle one mouse event on the hook thread. True = keep it from the desktop."""
        pt = info.pt
        if msg == WM_MOUSEMOVE:
            win = self.drag
            if win is None and self._over_desktop(pt):
                win = self._window_at(pt.x, pt.y)
            if win is not self.hover:               # moved to another screen, or off the desktop
                self._leave(self.hover)
                self.hover = win
            if win:
                if win.scroller:
                    x, y = self._page_xy(win, pt)
                    win.scroller.move(x, y, self.mask, self._modifiers() if self.mask else 0)
                else:
                    self._post_mouse(win, msg, info)
            return False
        if msg in WHEEL_MSGS:
            if self._over_desktop(pt):
                win = self._window_at(pt.x, pt.y)
                if win:
                    self._wheel(win, msg, info)
            return False
        if msg in DOWNS:
            win = self._window_at(pt.x, pt.y) if self._over_desktop(pt) else None
            if not win or (msg == WM_RBUTTONDOWN and not self.swallow_right) or icon_at(pt):
                return False                        # this press belongs to the desktop alone
            self.pressed[msg] = win
            self.drag = self.hover = win
            self.mask |= BUTTON_BIT[msg]
            if win.scroller:
                x, y = self._page_xy(win, pt)
                win.scroller.button(True, x, y, BUTTON_BIT[msg], self.mask,
                                    self._clicks(BUTTON_BIT[msg], pt), self._modifiers())
            else:
                self._post_mouse(win, msg, info)
            if msg == WM_LBUTTONDOWN and self.thread:
                user32.PostThreadMessageW(self.thread.tid, WM_RELEASE_DESKTOP, 0, 0)
            return msg == WM_RBUTTONDOWN and self.swallow_right
        if msg in UP_TO_DOWN:
            down = UP_TO_DOWN[msg]
            win = self.pressed.pop(down, None)
            if not win:
                return False
            self.mask &= ~BUTTON_BIT[down]
            if win.scroller:
                x, y = self._page_xy(win, pt)
                win.scroller.button(False, x, y, BUTTON_BIT[down], self.mask,
                                    self.last_click[4] or 1, self._modifiers())
            else:
                self._post_mouse(win, msg, info)
            if not self.pressed:                    # drag over: the pointer is free again
                self.drag = None
                if not (self._over_desktop(pt) and self._window_at(pt.x, pt.y) is win):
                    self._leave(win)
                    self.hover = None
            return down == WM_RBUTTONDOWN and self.swallow_right
        return False

    def _mouse_proc(self, code, wparam, lparam):
        try:
            msg = int(wparam)
            if code >= 0 and msg in MOUSE_MSGS:
                info = ctypes.cast(lparam, ctypes.POINTER(MSLLHOOKSTRUCT)).contents
                if info.dwExtraInfo != INJECTED_RELEASE and self._mouse(msg, info):
                    return 1                        # right click: the desktop menu stays closed
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)  # everything else passes through

    @staticmethod
    def _post_key(target, msg, info, win=None):
        up = msg in (WM_KEYUP, WM_SYSKEYUP)
        if win is not None and win.scroller:      # preferred: real key events via DevTools
            win.scroller.key(_cdp_key_params(not up, info))
            return
        vk = GENERIC_VK.get(info.vkCode, info.vkCode)
        extended = (info.flags & 0x01) and vk != 0x10     # arrows, Home, Delete, ...
        lp = 1 | (info.scanCode << 16) | (bool(extended) << 24)
        lp |= (info.flags & 0x20) << 24                   # Alt held (bit 29)
        if up:
            lp |= (1 << 30) | (1 << 31)
        # Fallback (no DevTools): window messages only. WM_CHAR is not sent here.
        user32.PostMessageW(target, msg, vk, lp)

    def _forward_key(self, msg, info):
        """Copy one key event to the wallpaper. True = keep it from the desktop."""
        up = msg in (WM_KEYUP, WM_SYSKEYUP)
        held = self.held.pop(info.vkCode, None)
        if up and held:             # finish the press where it started, even if focus has moved
            self._post_key(held[0], msg, info, held[2])
            return held[1]
        win = None
        if _typing_is_for_wallpaper():
            cur = wt.POINT()
            user32.GetCursorPos(ctypes.byref(cur))
            wins = self.get_windows()
            win = self._window_at(cur.x, cur.y) or (wins[0] if wins else None)
        if not win:
            if held:                # still held after focus moved: release it in the page
                self._post_key(held[0], WM_KEYUP, info, held[2])
            return False
        target = self._target(win)
        self._post_key(target, msg, info, win)
        if up:
            return False
        swallow = _hold_back(info.vkCode)
        self.held[info.vkCode] = (target, swallow, win)
        return swallow

    def _key_proc(self, code, wparam, lparam):
        try:
            if code >= 0:
                info = ctypes.cast(lparam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
                if self._forward_key(int(wparam), info):
                    return 1        # handled: the desktop and other apps do not get this key
        except Exception:
            pass
        return user32.CallNextHookEx(None, code, wparam, lparam)
