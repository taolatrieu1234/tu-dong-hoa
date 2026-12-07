import ctypes
import sys
import time
from ctypes import wintypes

IS_WINDOWS = sys.platform == "win32"

# Virtual Key codes pho bien
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt
VK_SHIFT = 0x10
VK_TAB = 0x09
VK_BACK = 0x08
VK_RETURN = 0x0D
VK_ESCAPE = 0x1B
VK_DELETE = 0x2E
VK_Z = 0x5A
VK_N = 0x4E
VK_A = 0x41

SW_MAXIMIZE = 3
SW_RESTORE = 9

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
WHEEL_DELTA = 120

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

KEY_NAME_TO_VK: dict[str, int] = {
    "ctrl": VK_CONTROL,
    "control": VK_CONTROL,
    "alt": VK_MENU,
    "menu": VK_MENU,
    "shift": VK_SHIFT,
    "win": 0x5B,
    "lwin": 0x5B,
    "cmd": 0x5B,
    "super": 0x5B,
    "tab": VK_TAB,
    "back": VK_BACK,
    "backspace": VK_BACK,
    "enter": VK_RETURN,
    "return": VK_RETURN,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "space": 0x20,
    "pageup": 0x21,
    "pgup": 0x21,
    "pagedown": 0x22,
    "pgdn": 0x22,
    "end": 0x23,
    "home": 0x24,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "insert": 0x2D,
    "delete": VK_DELETE,
    "del": VK_DELETE,
    "`": 0xC0,
    "~": 0xC0,
    "backtick": 0xC0,
    "backquote": 0xC0,
    "grave": 0xC0,
    "tilde": 0xC0,
    "oem_3": 0xC0,
    "oem3": 0xC0,
    "-": 0xBD,
    "_": 0xBD,
    "minus": 0xBD,
    "hyphen": 0xBD,
    "oem_minus": 0xBD,
    "=": 0xBB,
    "+": 0xBB,
    "equal": 0xBB,
    "equals": 0xBB,
    "plus": 0xBB,
    "oem_plus": 0xBB,
    "[": 0xDB,
    "{": 0xDB,
    "lbracket": 0xDB,
    "oem_4": 0xDB,
    "]": 0xDD,
    "}": 0xDD,
    "rbracket": 0xDD,
    "oem_6": 0xDD,
    "\\": 0xDC,
    "|": 0xDC,
    "backslash": 0xDC,
    "pipe": 0xDC,
    "oem_5": 0xDC,
    ";": 0xBA,
    ":": 0xBA,
    "semicolon": 0xBA,
    "oem_1": 0xBA,
    "'": 0xDE,
    '"': 0xDE,
    "quote": 0xDE,
    "apostrophe": 0xDE,
    "oem_7": 0xDE,
    ",": 0xBC,
    "<": 0xBC,
    "comma": 0xBC,
    "oem_comma": 0xBC,
    ".": 0xBE,
    ">": 0xBE,
    "period": 0xBE,
    "dot": 0xBE,
    "oem_period": 0xBE,
    "/": 0xBF,
    "?": 0xBF,
    "slash": 0xBF,
    "oem_2": 0xBF,
}
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    KEY_NAME_TO_VK[_ch.lower()] = ord(_ch)
for _digit in "0123456789":
    KEY_NAME_TO_VK[_digit] = ord(_digit)
for _fn in range(1, 13):
    KEY_NAME_TO_VK[f"f{_fn}"] = 0x6F + _fn

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

SRCCOPY = 0x00CC0020
DIB_RGB_COLORS = 0

ULONG_PTR = ctypes.c_uint64 if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_uint32


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def _ensure_windows():
    if not IS_WINDOWS:
        raise RuntimeError("Win32 input chi ho tro tren Windows.")


def enable_dpi_awareness() -> bool:
    """Bat Per-Monitor DPI Aware de toa do man hinh khop tuyet doi voi chuot."""
    if not IS_WINDOWS:
        return False
    try:
        shcore = ctypes.windll.shcore
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        res = shcore.SetProcessDpiAwareness(2)
        if res == 0:
            return True
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        return True
    except Exception:
        return False


def get_virtual_screen_bounds() -> tuple[int, int, int, int]:
    _ensure_windows()
    user32 = ctypes.windll.user32
    left = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    width = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    height = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    return left, top, width, height


def _send_inputs(inputs: list[INPUT]):
    _ensure_windows()
    arr = (INPUT * len(inputs))(*inputs)
    sent = ctypes.windll.user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise OSError(f"SendInput chi gui duoc {sent}/{len(inputs)} su kien.")


def _to_absolute_coords(x: int, y: int) -> tuple[int, int]:
    v_left, v_top, v_width, v_height = get_virtual_screen_bounds()
    abs_x = int(round((x - v_left) * 65535 / max(1, v_width - 1)))
    abs_y = int(round((y - v_top) * 65535 / max(1, v_height - 1)))
    return max(0, min(65535, abs_x)), max(0, min(65535, abs_y))


def move_mouse(x: int, y: int):
    _ensure_windows()
    abs_x, abs_y = _to_absolute_coords(int(x), int(y))
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs([inp])


def mouse_down(x: int, y: int):
    move_mouse(x, y)
    abs_x, abs_y = _to_absolute_coords(int(x), int(y))
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_LEFTDOWN | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs([inp])


def mouse_up(x: int, y: int):
    move_mouse(x, y)
    abs_x, abs_y = _to_absolute_coords(int(x), int(y))
    inp = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_LEFTUP | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs([inp])


def click_at(x: int, y: int, pause_s: float = 0.03):
    mouse_down(x, y)
    time.sleep(pause_s)
    mouse_up(x, y)


def double_click_at(x: int, y: int, gap_s: float = 0.06):
    click_at(x, y, pause_s=0.025)
    time.sleep(gap_s)
    click_at(x, y, pause_s=0.025)


def right_click_at(x: int, y: int, pause_s: float = 0.03):
    move_mouse(x, y)
    abs_x, abs_y = _to_absolute_coords(int(x), int(y))
    down = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_RIGHTDOWN | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    up = INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(
            mi=MOUSEINPUT(
                dx=abs_x,
                dy=abs_y,
                mouseData=0,
                dwFlags=MOUSEEVENTF_RIGHTUP | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                time=0,
                dwExtraInfo=0,
            )
        ),
    )
    _send_inputs([down])
    time.sleep(pause_s)
    _send_inputs([up])


def scroll_wheel(delta_clicks: int, x: int | None = None, y: int | None = None):
    """Cuon con lan chuot: delta_clicks > 0 cuon len, < 0 cuon xuong."""
    _ensure_windows()
    if x is not None and y is not None:
        move_mouse(x, y)
        time.sleep(0.02)
    step = WHEEL_DELTA if delta_clicks >= 0 else -WHEEL_DELTA
    count = max(1, min(20, abs(int(delta_clicks))))
    inputs = [
        INPUT(
            type=INPUT_MOUSE,
            union=_INPUT_UNION(
                mi=MOUSEINPUT(
                    dx=0,
                    dy=0,
                    mouseData=ctypes.c_uint32(step).value,
                    dwFlags=MOUSEEVENTF_WHEEL,
                    time=0,
                    dwExtraInfo=0,
                )
            ),
        )
        for _ in range(count)
    ]
    _send_inputs(inputs)


def drag_path(points: list[tuple[int, int]], step_delay_s: float = 0.004):
    """Keo chuot lien tuc qua danh sach diem (x, y) tren man hinh."""
    if not points:
        return
    if len(points) == 1:
        click_at(points[0][0], points[0][1])
        return

    x0, y0 = points[0]
    mouse_down(x0, y0)
    time.sleep(0.015)
    try:
        for x, y in points[1:]:
            move_mouse(x, y)
            if step_delay_s > 0:
                time.sleep(step_delay_s)
    finally:
        xf, yf = points[-1]
        time.sleep(0.012)
        mouse_up(xf, yf)


def send_hotkey(*vk_codes: int):
    _ensure_windows()
    downs = [
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
            ),
        )
        for vk in vk_codes
    ]
    ups = [
        INPUT(
            type=INPUT_KEYBOARD,
            union=_INPUT_UNION(
                ki=KEYBDINPUT(
                    wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0
                )
            ),
        )
        for vk in reversed(vk_codes)
    ]
    _send_inputs(downs + ups)


def resolve_key_vks(keys: list[str]) -> list[int]:
    """Chuyen danh sach ten phim ['Ctrl', 'Shift', '`'] thanh ma VK Win32 (ho tro ca ky tu OEM)."""
    vks: list[int] = []
    for raw in keys or []:
        s = str(raw).strip()
        if not s:
            continue
        if s == "+":
            part_list = ["+"]
        elif "+" in s:
            has_trailing_plus = s.endswith("++")
            part_list = [p.strip().lower() for p in s.split("+") if p.strip()]
            if has_trailing_plus:
                part_list.append("+")
        else:
            part_list = [p.strip().lower() for p in s.split() if p.strip()]

        for token in part_list:
            if token in KEY_NAME_TO_VK:
                vks.append(KEY_NAME_TO_VK[token])
            elif len(token) == 1 and token.isascii() and token.isalnum():
                vks.append(ord(token.upper()))
            else:
                raise ValueError(f"Phim khong ho tro: {raw}")
    return vks


def configure_hud_overlay_window(hwnd: int) -> bool:
    """Cau hinh cua so Progress HUD: khong cuop focus (NOACTIVATE), xuyen chuot (TRANSPARENT) va an khoi Screen Capture."""
    if not IS_WINDOWS or not hwnd:
        return False
    user32 = ctypes.windll.user32
    gwl_exstyle = -20
    ws_ex_layered = 0x00080000
    ws_ex_transparent = 0x00000020
    ws_ex_toolwindow = 0x00000080
    ws_ex_noactivate = 0x08000000
    wda_exclude_from_capture = 0x00000011

    try:
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
        user32.SetWindowLongW.restype = ctypes.c_long
        old_ex = user32.GetWindowLongW(hwnd, gwl_exstyle)
        new_ex = old_ex | ws_ex_layered | ws_ex_transparent | ws_ex_toolwindow | ws_ex_noactivate
        user32.SetWindowLongW(hwnd, gwl_exstyle, new_ex)
        # An khoi GDI BitBlt chup man hinh tren Windows 10 2004+ / Win 11
        user32.SetWindowDisplayAffinity(hwnd, wda_exclude_from_capture)
        return True
    except Exception:
        return False


def show_window_no_activate(hwnd: int):
    """Hien thi cua so ma tuyet doi khong cuop focus khoi app dang thao tac."""
    if not IS_WINDOWS or not hwnd:
        return
    # SW_SHOWNOACTIVATE = 4
    ctypes.windll.user32.ShowWindow(hwnd, 4)


def send_key_combo(keys: list[str]):
    vks = resolve_key_vks(keys)
    if not vks:
        raise ValueError("Danh sach phim rong.")
    send_hotkey(*vks)


def _setup_clipboard_ctypes():
    kernel32 = ctypes.windll.kernel32
    user32 = ctypes.windll.user32
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.IsClipboardFormatAvailable.argtypes = [wintypes.UINT]
    user32.IsClipboardFormatAvailable.restype = wintypes.BOOL
    return kernel32, user32


def set_clipboard_text(text: str) -> bool:
    """Ghi chuoi Unicode vao Windows Clipboard an toan 64-bit."""
    _ensure_windows()
    kernel32, user32 = _setup_clipboard_ctypes()
    raw = (text or "").encode("utf-16-le") + b"\x00\x00"
    hmem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(raw))
    if not hmem:
        return False
    ptr = kernel32.GlobalLock(hmem)
    if not ptr:
        kernel32.GlobalFree(hmem)
        return False
    try:
        ctypes.memmove(ptr, raw, len(raw))
    finally:
        kernel32.GlobalUnlock(hmem)

    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.03)
    if not opened:
        kernel32.GlobalFree(hmem)
        return False

    try:
        user32.EmptyClipboard()
        res = user32.SetClipboardData(CF_UNICODETEXT, hmem)
        if not res:
            kernel32.GlobalFree(hmem)
            return False
        return True
    finally:
        user32.CloseClipboard()


def get_clipboard_text() -> str:
    """Doc chuoi Unicode tu Windows Clipboard."""
    _ensure_windows()
    kernel32, user32 = _setup_clipboard_ctypes()
    if not user32.IsClipboardFormatAvailable(CF_UNICODETEXT):
        return ""
    opened = False
    for _ in range(5):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.03)
    if not opened:
        return ""
    try:
        hmem = user32.GetClipboardData(CF_UNICODETEXT)
        if not hmem:
            return ""
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(hmem)
    finally:
        user32.CloseClipboard()


def paste_text_via_clipboard(text: str):
    if not set_clipboard_text(text):
        send_text_unicode(text)
        return
    time.sleep(0.03)
    send_key_combo(["Ctrl", "V"])


def is_key_pressed(vk_code: int) -> bool:
    """Kiem tra phim cung dang duoc nhan (dung cho phim Esc dung khan cap)."""
    if not IS_WINDOWS:
        return False
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk_code) & 0x8000)


def send_text_unicode(text: str):
    """Nhap chuoi ky tu truc tiep bang KEYEVENTF_UNICODE (khong phu thuoc bo go)."""
    _ensure_windows()
    if not text:
        return
    events = []
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            events.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    union=_INPUT_UNION(
                        ki=KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
                    ),
                )
            )
            events.append(
                INPUT(
                    type=INPUT_KEYBOARD,
                    union=_INPUT_UNION(
                        ki=KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
                    ),
                )
            )
            continue
        code = ord(ch)
        events.append(
            INPUT(
                type=INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=KEYBDINPUT(
                        wVk=0,
                        wScan=code,
                        dwFlags=KEYEVENTF_UNICODE,
                        time=0,
                        dwExtraInfo=0,
                    )
                ),
            )
        )
        events.append(
            INPUT(
                type=INPUT_KEYBOARD,
                union=_INPUT_UNION(
                    ki=KEYBDINPUT(
                        wVk=0,
                        wScan=code,
                        dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP,
                        time=0,
                        dwExtraInfo=0,
                    )
                ),
            )
        )
    if events:
        _send_inputs(events)


def get_window_text(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value


def get_window_class(hwnd: int) -> str:
    user32 = ctypes.windll.user32
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def get_window_rect(hwnd: int) -> tuple[int, int, int, int]:
    """Tra ve (left, top, right, bottom) theo pixel vat ly."""
    rect = wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def find_windows(title_contains: str = "", class_name: str = "") -> list[dict]:
    _ensure_windows()
    user32 = ctypes.windll.user32
    results = []
    title_filter = title_contains.lower().strip()
    class_filter = class_name.lower().strip()

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        title = get_window_text(hwnd)
        cls = get_window_class(hwnd)
        if title_filter and title_filter not in title.lower():
            return True
        if class_filter and cls.lower() != class_filter:
            return True
        left, top, right, bottom = get_window_rect(hwnd)
        if right - left < 50 or bottom - top < 50:
            return True
        results.append(
            {
                "hwnd": int(hwnd),
                "title": title,
                "class": cls,
                "rect": (left, top, right, bottom),
            }
        )
        return True

    user32.EnumWindows(WNDENUMPROC(callback), 0)
    return results


def find_child_windows(parent_hwnd: int) -> list[dict]:
    _ensure_windows()
    user32 = ctypes.windll.user32
    children = []
    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def callback(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        left, top, right, bottom = get_window_rect(hwnd)
        children.append(
            {
                "hwnd": int(hwnd),
                "title": get_window_text(hwnd),
                "class": get_window_class(hwnd),
                "rect": (left, top, right, bottom),
            }
        )
        return True

    user32.EnumChildWindows(parent_hwnd, WNDENUMPROC(callback), 0)
    return children


def focus_and_maximize_window(hwnd: int):
    _ensure_windows()
    user32 = ctypes.windll.user32
    user32.ShowWindow(hwnd, SW_MAXIMIZE)
    time.sleep(0.2)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.25)


def focus_window(hwnd: int) -> bool:
    """Dua cua so ve foreground ma khong ep maximize neu khong can."""
    _ensure_windows()
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd):
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.18)
    user32.SetForegroundWindow(hwnd)
    time.sleep(0.15)
    return get_foreground_window() == hwnd


def get_active_monitor_bounds(hwnd: int = 0) -> tuple[int, int, int, int]:
    """Tra ve (left, top, width, height) cua monitor chua cua so target (hoac primary monitor)."""
    _ensure_windows()
    user32 = ctypes.windll.user32

    class MONITORINFO(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
        ]

    try:
        target = hwnd or get_foreground_window() or 0
        # MONITOR_DEFAULTTOPRIMARY = 1
        hmon = user32.MonitorFromWindow(target, 1)
        if hmon:
            mi = MONITORINFO()
            mi.cbSize = ctypes.sizeof(MONITORINFO)
            if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
                r = mi.rcMonitor
                w = max(1, r.right - r.left)
                h = max(1, r.bottom - r.top)
                return r.left, r.top, w, h
    except Exception:
        pass
    w = max(1, user32.GetSystemMetrics(0))
    h = max(1, user32.GetSystemMetrics(1))
    return 0, 0, w, h


def get_foreground_window() -> int:
    _ensure_windows()
    return int(ctypes.windll.user32.GetForegroundWindow() or 0)


def get_last_active_popup(hwnd: int) -> int:
    _ensure_windows()
    return int(ctypes.windll.user32.GetLastActivePopup(hwnd) or 0)


def is_window_visible(hwnd: int) -> bool:
    _ensure_windows()
    return bool(ctypes.windll.user32.IsWindowVisible(hwnd))


def ensure_window_ready_for_drawing(hwnd: int) -> tuple[bool, str]:
    """
    Pre-Draw Guard: kiem tra cua so Paint dang focus va KHONG bi hop thoai modal nao chan phia tren.
    """
    _ensure_windows()
    user32 = ctypes.windll.user32
    if not user32.IsWindow(hwnd):
        return False, "Cửa sổ Paint đã bị đóng."

    popup = get_last_active_popup(hwnd)
    if popup and popup != hwnd and is_window_visible(popup):
        popup_title = get_window_text(popup)
        return False, f"Paint đang bị hộp thoại modal chặn ({popup_title or 'Popup'}), hủy thao tác vẽ để tránh đơ."

    if get_foreground_window() != hwnd:
        user32.SetForegroundWindow(hwnd)
        time.sleep(0.12)

    fg = get_foreground_window()
    if fg != hwnd:
        fg_title = get_window_text(fg)
        return False, f"Cửa sổ Paint không giữ focus (đang ở: {fg_title or fg})."

    return True, "OK"


def capture_rect_rgb(left: int, top: int, width: int, height: int) -> bytes:
    """Chup man hinh mot vung chu nhat bang Win32 GDI, tra ve buffer RGB (3 bytes/pixel, top-down)."""
    _ensure_windows()
    if width <= 0 or height <= 0:
        raise ValueError("Kich thuoc vung chup khong hop le.")

    user32 = ctypes.windll.user32
    gdi32 = ctypes.windll.gdi32

    screen_dc = user32.GetDC(0)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)
    bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
    old_obj = gdi32.SelectObject(mem_dc, bitmap)

    try:
        gdi32.BitBlt(mem_dc, 0, 0, width, height, screen_dc, left, top, SRCCOPY)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = width
        bmi.bmiHeader.biHeight = -height  # Am = top-down scanlines
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 24
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        stride = ((width * 3 + 3) // 4) * 4
        raw = ctypes.create_string_buffer(stride * height)
        lines = gdi32.GetDIBits(
            mem_dc, bitmap, 0, height, raw, ctypes.byref(bmi), DIB_RGB_COLORS
        )
        if lines == 0:
            raise OSError("GetDIBits khong doc duoc pixel.")

        # Chuyen BGR co padding stride -> RGB lien tuc
        buf = raw.raw
        rgb_chunks = []
        row_bytes = width * 3
        for y in range(height):
            start = y * stride
            row = buf[start : start + row_bytes]
            # Dao B,G,R -> R,G,B
            rgb_row = bytearray(row_bytes)
            rgb_row[0::3] = row[2::3]
            rgb_row[1::3] = row[1::3]
            rgb_row[2::3] = row[0::3]
            rgb_chunks.append(bytes(rgb_row))
        return b"".join(rgb_chunks)
    finally:
        gdi32.SelectObject(mem_dc, old_obj)
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(0, screen_dc)
