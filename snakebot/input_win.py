from __future__ import annotations

import ctypes
import os
import re
from typing import Dict, List, Optional, Tuple

SCAN_CODES: Dict[str, int] = {
    "1": 0x02, "2": 0x03, "3": 0x04, "4": 0x05, "5": 0x06, "6": 0x07, "7": 0x08, "8": 0x09, "9": 0x0A, "0": 0x0B,
    "q": 0x10, "w": 0x11, "e": 0x12, "r": 0x13, "t": 0x14, "y": 0x15, "u": 0x16, "i": 0x17, "o": 0x18, "p": 0x19,
    "a": 0x1E, "s": 0x1F, "d": 0x20, "f": 0x21, "g": 0x22, "h": 0x23, "j": 0x24, "k": 0x25, "l": 0x26,
    "z": 0x2C, "x": 0x2D, "c": 0x2E, "v": 0x2F, "b": 0x30, "n": 0x31, "m": 0x32,
    "shift": 0x2A, "lshift": 0x2A, "rshift": 0x36, "ctrl": 0x1D, "lctrl": 0x1D, "rctrl": 0x1D,
    "alt": 0x38, "space": 0x39, "enter": 0x1C, "tab": 0x0F, "capslock": 0x3A,
    "up": 0x48, "left": 0x4B, "down": 0x50, "right": 0x4D,
}
EXTENDED_KEYS = {"rctrl", "up", "left", "down", "right"}
MOUSE_BUTTONS: Dict[str, Tuple[int, int, Optional[int]]] = {
    "lmb": (0x0002, 0x0004, None),
    "rmb": (0x0008, 0x0010, None),
    "mmb": (0x0020, 0x0040, None),
    "x1": (0x0080, 0x0100, 1),
    "x2": (0x0080, 0x0100, 2),
}
VK_NAMES: Dict[str, int] = {
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1, "ctrl": 0x11, "alt": 0x12, "space": 0x20,
    "enter": 0x0D, "tab": 0x09, "capslock": 0x14, "up": 0x26, "down": 0x28, "left": 0x25, "right": 0x27,
    "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22,
    "lmb": 0x01, "rmb": 0x02, "mmb": 0x04, "x1": 0x05, "x2": 0x06,
}


def scan_of(name: str) -> Tuple[int, bool]:
    key = name.strip().lower()
    if key not in SCAN_CODES:
        raise ValueError(f"Неизвестная клавиша: {name!r} (доступны: {', '.join(sorted(SCAN_CODES))})")
    return SCAN_CODES[key], key in EXTENDED_KEYS


def vk_of(name: str) -> int:
    key = name.strip().lower()
    if re.fullmatch(r"f\d{1,2}", key):
        number = int(key[1:])
        if 1 <= number <= 24:
            return 0x70 + number - 1
    if key in VK_NAMES:
        return VK_NAMES[key]
    if len(key) == 1 and key.isalpha():
        return ord(key.upper())
    if len(key) == 1 and key.isdigit():
        return 0x30 + int(key)
    raise ValueError(f"Неизвестная горячая клавиша: {name!r}")


if os.name == "nt":
    from ctypes import wintypes

    from .gate import InputGate

    ULONG_PTR = ctypes.c_size_t

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = (("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                    ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR))

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = (("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                    ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR))

    class _HARDWAREINPUT(ctypes.Structure):
        _fields_ = (("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD))

    class _INPUT_UNION(ctypes.Union):
        _fields_ = (("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT), ("hi", _HARDWAREINPUT))

    class _INPUT(ctypes.Structure):
        _fields_ = (("_type", wintypes.DWORD), ("u", _INPUT_UNION))


class WinInput:

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1
    KEYEVENTF_EXTENDEDKEY = 0x0001
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_SCANCODE = 0x0008
    MOUSEEVENTF_MOVE = 0x0001

    def __init__(self) -> None:
        if os.name != "nt":
            raise RuntimeError("Эмуляция ввода работает только в Windows. "
                               "В Linux/macOS доступен только режим --selftest.")
        self.u32 = ctypes.WinDLL("user32", use_last_error=True)
        try:
            self.u32.SetProcessDPIAware()
        except Exception:
            pass
        self.u32.SendInput.argtypes = [ctypes.c_uint, ctypes.POINTER(_INPUT), ctypes.c_int]
        self.u32.SendInput.restype = ctypes.c_uint
        self.u32.GetAsyncKeyState.argtypes = [ctypes.c_int]
        self.u32.GetAsyncKeyState.restype = ctypes.c_short
        self.u32.SetCursorPos.argtypes = [ctypes.c_int, ctypes.c_int]
        self.u32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        self.u32.GetForegroundWindow.restype = ctypes.c_void_p
        self.u32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        self.u32.GetWindowTextW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
        self.u32.GetWindowTextW.restype = ctypes.c_int
        self.u32.GetWindowTextLengthW.argtypes = [ctypes.c_void_p]
        self.u32.IsWindowVisible.argtypes = [ctypes.c_void_p]
        self.u32.IsIconic.argtypes = [ctypes.c_void_p]
        self.u32.GetClientRect.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.RECT)]
        self.u32.ClientToScreen.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.POINT)]
        self.u32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD)]
        self.u32.GetWindowThreadProcessId.restype = wintypes.DWORD
        self.u32.IsWindow.argtypes = [ctypes.c_void_p]
        self.u32.IsWindow.restype = wintypes.BOOL
        self.k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.k32.OpenProcess.restype = ctypes.c_void_p
        self.k32.CloseHandle.argtypes = [ctypes.c_void_p]
        self.k32.CloseHandle.restype = wintypes.BOOL
        self.k32.QueryFullProcessImageNameW.argtypes = [ctypes.c_void_p, wintypes.DWORD,
                                                        wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.k32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        self.gate = InputGate()

    def _send(self, item: "_INPUT", is_press: bool = True) -> None:
        if is_press:
            active = self.u32.GetForegroundWindow()
            if not self.gate.allows_press(active):
                return
        if self.u32.SendInput(1, ctypes.byref(item), ctypes.sizeof(_INPUT)) != 1:
            raise OSError(f"SendInput не сработал (код {ctypes.get_last_error()})")

    def set_cursor(self, x: int, y: int) -> None:
        if not self.gate.allows_press(self.u32.GetForegroundWindow()):
            return
        self.u32.SetCursorPos(int(round(x)), int(round(y)))

    def cursor_pos(self) -> Tuple[int, int]:
        point = wintypes.POINT()
        if not self.u32.GetCursorPos(ctypes.byref(point)):
            return 0, 0
        return point.x, point.y

    def move_mouse_rel(self, dx: float, dy: float) -> None:
        item = _INPUT()
        item._type = self.INPUT_MOUSE
        item.u.mi = _MOUSEINPUT(int(round(dx)), int(round(dy)), 0, self.MOUSEEVENTF_MOVE, 0, 0)
        self._send(item)

    def key_down(self, name: str) -> None:
        scan, extended = scan_of(name)
        flags = self.KEYEVENTF_SCANCODE | (self.KEYEVENTF_EXTENDEDKEY if extended else 0)
        item = _INPUT()
        item._type = self.INPUT_KEYBOARD
        item.u.ki = _KEYBDINPUT(0, scan, flags, 0, 0)
        self._send(item)

    def key_up(self, name: str) -> None:
        scan, extended = scan_of(name)
        flags = self.KEYEVENTF_SCANCODE | self.KEYEVENTF_KEYUP | (self.KEYEVENTF_EXTENDEDKEY if extended else 0)
        item = _INPUT()
        item._type = self.INPUT_KEYBOARD
        item.u.ki = _KEYBDINPUT(0, scan, flags, 0, 0)
        self._send(item, is_press=False)

    def mouse_button(self, name: str, down: bool) -> None:
        flag_down, flag_up, xbutton = MOUSE_BUTTONS[name]
        item = _INPUT()
        item._type = self.INPUT_MOUSE
        item.u.mi = _MOUSEINPUT(0, 0, xbutton or 0, flag_down if down else flag_up, 0, 0)
        self._send(item, is_press=down)

    def key_pressed(self, vk: int) -> bool:
        return bool(self.u32.GetAsyncKeyState(vk) & 0x8000)

    def foreground_title(self) -> str:
        hwnd = self.u32.GetForegroundWindow()
        length = self.u32.GetWindowTextLengthW(hwnd)
        buffer = ctypes.create_unicode_buffer(length + 1)
        self.u32.GetWindowTextW(hwnd, buffer, length + 1)
        return buffer.value

    def focus_window(self, hwnd) -> None:
        try:
            self.key_down("alt")
            self.u32.SetForegroundWindow(hwnd)
            self.key_up("alt")
        except Exception:
            try:
                self.u32.SetForegroundWindow(hwnd)
            except Exception:
                pass

    def process_path(self, hwnd) -> Optional[str]:
        pid = wintypes.DWORD()
        if not self.u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or not pid.value:
            return None
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = self.k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return None
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if self.k32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                return buf.value
            return None
        finally:
            self.k32.CloseHandle(handle)

    def find_window(self, title: str, process: str = "") -> Optional[int]:
        want_proc = process.strip().lower()
        found: List[int] = []
        callback_type = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

        @callback_type
        def callback(hwnd, _lparam):
            if not self.u32.IsWindowVisible(hwnd):
                return True
            length = self.u32.GetWindowTextLengthW(hwnd)
            buffer = ctypes.create_unicode_buffer(length + 1)
            self.u32.GetWindowTextW(hwnd, buffer, length + 1)
            if buffer.value.strip().lower() != title.strip().lower():
                return True
            if want_proc:
                path = self.process_path(hwnd)
                if not path or os.path.basename(path).lower() != want_proc:
                    return True
            found.append(hwnd)
            return False

        self.u32.EnumWindows(callback, 0)
        return found[0] if found else None

    def window_alive(self, hwnd) -> bool:
        return bool(hwnd) and bool(self.u32.IsWindow(hwnd))

    def game_active(self) -> bool:
        if not self.gate.game_hwnd:
            return False
        if not self.window_alive(self.gate.game_hwnd):
            return False
        return int(self.u32.GetForegroundWindow()) == int(self.gate.game_hwnd)

    def bind_game_window(self, hwnd) -> None:
        self.gate.bind(hwnd)

    def client_rect(self, hwnd) -> Optional[Tuple[int, int, int, int]]:
        if self.u32.IsIconic(hwnd):
            return None
        rect = wintypes.RECT()
        if not self.u32.GetClientRect(hwnd, ctypes.byref(rect)):
            return None
        point = wintypes.POINT(0, 0)
        if not self.u32.ClientToScreen(hwnd, ctypes.byref(point)):
            return None
        width, height = rect.right - rect.left, rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return None
        return point.x, point.y, width, height


class Hotkeys:

    def __init__(self, inp: WinInput) -> None:
        self.inp = inp
        self._prev: Dict[int, bool] = {}

    def pressed(self, name: str) -> bool:
        vk = vk_of(name)
        now = self.inp.key_pressed(vk)
        was = self._prev.get(vk, False)
        self._prev[vk] = now
        return now and not was
