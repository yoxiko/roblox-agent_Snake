"""«Шлюз» ввода: бот разрешает отправку нажатий только в окно Roblox.

Зачем: SendInput отправляет события в АКТИВНОЕ окно, куда бы ни был направлен
курсор. Если пользователь переключился на браузер, а бот продолжал зажимать
ЛКМ «буста», клики уходили в браузер. Шлюз перед КАЖДЫМ нажатием проверяет,
что активное окно — это окно игры (тот же процесс), и молча отбрасывает ввод
в противном случае. Отпускания шлюз не блокирует — иначе кнопка осталась бы
зажатой в чужом окне навсегда.

Класс живёт отдельно от WinInput (обёртки WinAPI), чтобы его можно было
тестировать без Windows: WinInput должен лишь уметь сообщить hwnd активного
окна и hwnd окна игры.
"""

from __future__ import annotations

from typing import Optional


class InputGate:
    """Пропускает нажатия только пока активное окно — окно игры."""

    def __init__(self) -> None:
        self.game_hwnd: Optional[int] = None   # hwnd окна Roblox (0/None — не найдено)
        self.dropped = 0                        # сколько нажатий отброшено (для статистики)

    def bind(self, game_hwnd: Optional[int]) -> None:
        """Привязать шлюз к конкретному окну игры (поиск окна даёт hwnd)."""
        self.game_hwnd = game_hwnd if game_hwnd else None

    def allows_press(self, active_hwnd: int) -> bool:
        """Можно ли отправить НАЖАТИЕ: активное окно должно быть окном игры."""
        if not self.game_hwnd or not active_hwnd:
            self.dropped += 1
            return False
        ok = int(active_hwnd) == int(self.game_hwnd)
        if not ok:
            self.dropped += 1
        return ok

    def allows_release(self, active_hwnd: int) -> bool:
        """Отпускание разрешено всегда: незажатая кнопка безопасна в любом окне."""
        return True
