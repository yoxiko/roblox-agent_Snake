"""Захват кадра окна игры (mss) и маска интерфейса (ui_exclusions).

Рамка окна обновляется КАЖДЫЙ кадр (быстрая проверка hwnd через WinAPI,
без перечисления окон): пользователь может двигать/растягивать окно и
перетаскивать его между мониторами — бот подстраивается мгновенно.
Полный поиск окна (по заголовку + процессу) выполняется раз в секунду
и сразу при «пропаже» окна.
"""

from __future__ import annotations

from typing import Optional, Tuple

import numpy as np

from .config import Config


def ui_mask_from(cfg: Config, size: int, left: int, top: int,
                 ax: int, ay: int, aw: int, ah: int) -> Optional[np.ndarray]:
    """Маска интерфейса в кадре: ui_exclusions из долей окна в пиксели кадра."""
    if not cfg.ui_exclusions:
        return None
    mask = np.zeros((size, size), np.uint8)
    for x0, y0, x1, y1 in cfg.ui_exclusions:
        fx0 = int(max(0.0, ax + x0 * aw - left))
        fy0 = int(max(0.0, ay + y0 * ah - top))
        fx1 = int(min(float(size), ax + x1 * aw - left))
        fy1 = int(min(float(size), ay + y1 * ah - top))
        if fx1 > fx0 and fy1 > fy0:
            mask[fy0:fy1, fx0:fx1] = 255
    return mask if mask.any() else None


def capture_side(cfg: Config, aw: int, ah: int) -> int:
    """Сторона квадрата захвата: фикс из конфига или АВТО — 80% меньшей стороны
    окна (не больше 1400). Червь всегда в центре, поэтому квадрата вокруг центра
    достаточно, а маленькие окна не ломают математику кадра."""
    cap = cfg.capture_size
    if cap <= 0:
        cap = min(1400, int(0.8 * min(aw, ah)))
    size = int(min(cap, aw, ah))
    return size - (size % 2)


class Screen:  # pragma: no cover - выполняется только в Windows
    def __init__(self, cfg: Config, inp) -> None:
        if not _mss_available():
            raise RuntimeError("Не найден модуль mss. Установите зависимости: pip install -r requirements.txt")
        import mss
        self.cfg = cfg
        self.inp = inp
        self.sct = mss.mss()
        self.hwnd = None
        self.area: Optional[Tuple[int, int, int, int]] = None
        self.using_window = False
        self.last_search = 0.0

    def locate(self, force: bool = False) -> Tuple[int, int, int, int]:
        """Область кадра. Быстрый путь — каждый вызов: окно живо? рамка актуальна?
        Медленный путь (раз в секунду или при пропаже) — полный поиск по заголовку
        и процессу. strict_window без найденного окна возвращает пустой прямоугольник:
        бот не должен снимать «весь рабочий стол» и кликать мимо Roblox."""
        import time
        now = time.time()
        if self.hwnd is not None and self.inp.window_alive(self.hwnd):
            rect = self.inp.client_rect(self.hwnd)
            if rect is not None:
                self.area = rect
                self.using_window = True
                self.last_search = now
                return self.area
        # Окно умерло/свернуто либо ещё не искали: полный поиск.
        if force or now - self.last_search > 1.0:
            self.last_search = now
            self.hwnd = self.inp.find_window(self.cfg.window_title, self.cfg.window_process)
            self.area = self.inp.client_rect(self.hwnd) if self.hwnd else None
            self.using_window = self.area is not None
            if not self.using_window:
                if self.cfg.strict_window:
                    # Строгий режим: без окна игры ничего не снимаем — бот не должен
                    # работать «по всему экрану» и кликать за пределами Roblox.
                    self.area = (0, 0, 0, 0)
                    return self.area
                monitor = self.sct.monitors[1]
                self.area = (monitor["left"], monitor["top"], monitor["width"], monitor["height"])
        return self.area

    def ui_mask(self, size: int, left: int, top: int,
                ax: int, ay: int, aw: int, ah: int) -> Optional[np.ndarray]:
        return ui_mask_from(self.cfg, size, left, top, ax, ay, aw, ah)

    def grab(self):
        """Возвращает (кадр BGR, область окна, маску интерфейса или None)."""
        ax, ay, aw, ah = self.locate()
        if aw <= 0 or ah <= 0:
            raise RuntimeError("Окно игры не найдено (strict_window): нечего снимать.")
        size = capture_side(self.cfg, aw, ah)
        left = int(ax + aw / 2.0 + self.cfg.center_offset_x - size / 2.0)
        top = int(ay + ah / 2.0 + self.cfg.center_offset_y - size / 2.0)
        shot = self.sct.grab({"left": left, "top": top, "width": size, "height": size})
        frame = np.asarray(shot)[:, :, :3].copy()   # BGRA -> BGR
        return frame, self.area, self.ui_mask(size, left, top, ax, ay, aw, ah)

    def close(self):
        self.sct.close()


def _mss_available() -> bool:
    try:
        import mss  # noqa: F401
        return True
    except Exception:
        return False
