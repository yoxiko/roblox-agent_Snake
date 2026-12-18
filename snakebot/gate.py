from __future__ import annotations

from typing import Optional


class InputGate:

    def __init__(self) -> None:
        self.game_hwnd: Optional[int] = None
        self.dropped = 0

    def bind(self, game_hwnd: Optional[int]) -> None:
        self.game_hwnd = game_hwnd if game_hwnd else None

    def allows_press(self, active_hwnd: int) -> bool:
        if not self.game_hwnd or not active_hwnd:
            self.dropped += 1
            return False
        ok = int(active_hwnd) == int(self.game_hwnd)
        if not ok:
            self.dropped += 1
        return ok

    def allows_release(self, active_hwnd: int) -> bool:
        return True
