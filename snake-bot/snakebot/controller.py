"""Плавное управление: курсор двигается к цели, WASD — с гистерезисом, буст — удержанием.

Почему три драйвера мыши (mouse_driver в конфиге):
  * "hybrid" (по умолчанию) — замкнутый контур: каждый кадр читаем реальную
    позицию курсора и двигаем его к цели ОТНОСИТЕЛЬНОЙ дельтой SendInput.
    Дельты видны игре в любом режиме мыши: Roblox с заблокированным курсором
    (MouseBehavior = LockCenter) читает только дельты — телепорты SetCursorPos
    для неё невидимы, из-за чего червячок не следовал за ботом. Позиция
    корректируется каждый кадр, поэтому игра может перецентрировать курсор
    сколько угодно — бот сразу пересчитает дельту.
  * "absolute" — старый способ: скользящие телепорты SetCursorPos по дуге.
    Работает только в играх, читающих позицию курсора (мышь не заблокирована).
  * "relative" — как гибрид, но позиция курсора не читается (внутренний счётчик):
    для случаев, когда игра подменяет GetCursorPos.
"""

from __future__ import annotations

import math
import time
from typing import List, Optional, Set, Tuple

from .config import Config

MOUSE_BUTTON_NAMES = ("lmb", "rmb", "mmb", "x1", "x2")


def keys_for_heading(heading: float, cfg: Config) -> List[str]:
    """Переводит угол курса (радианы, экранная система: y вниз) в набор клавиш WASD."""
    degrees = math.degrees(heading)  # -90 — вверх, 0 — вправо, 90 — вниз, 180 — влево
    sector = int(round((degrees + 90.0) / 45.0)) % 8
    u, d, l, r = cfg.key_up, cfg.key_down, cfg.key_left, cfg.key_right
    table = [[u], [u, r], [r], [d, r], [d], [d, l], [l], [u, l]]
    return table[sector]


def _wrap(a: float) -> float:
    return (a + math.pi) % (2 * math.pi) - math.pi


class SmoothController:
    """Превращает решение «мозга» в движения мыши и удерживаемые клавиши."""

    def __init__(self, cfg: Config, inp) -> None:
        self.cfg = cfg
        self.inp = inp
        self._held: Set[str] = set()
        self._boost_on = False
        self._boost_off_since: Optional[float] = None   # когда «мозг» впервые попросил отпустить буст
        self._cursor_angle: Optional[float] = None    # текущий угол курсора на окружности
        self._est_x = 0.0                              # внутренняя оценка позиции курсора (relative-режим)
        self._est_y = 0.0
        self._keys_sector: Optional[int] = None       # текущий сектор WASD

    # ── мышь ──
    def _cursor_target(self, heading: float, area: Tuple[int, int, int, int]) -> Tuple[float, float]:
        """Точка на окружности вокруг центра окна: куда бот держит курсор.

        Червь всегда в центре окна, поэтому цель считается от его центра и
        жёстко зажимается в рамку окна: курсор физически не может уехать
        на второй монитор или за край экрана."""
        cfg = self.cfg
        ax, ay, aw, ah = area
        center_x = ax + aw / 2.0 + cfg.center_offset_x
        center_y = ay + ah / 2.0 + cfg.center_offset_y
        radius = min(cfg.steer_radius, aw / 2.0 - 10, ah / 2.0 - 10)
        tx = center_x + radius * math.cos(heading)
        ty = center_y + radius * math.sin(heading)
        margin = 4.0
        tx = min(max(tx, ax + margin), ax + aw - margin)
        ty = min(max(ty, ay + margin), ay + ah - margin)
        return tx, ty

    @staticmethod
    def _inside_window(x: float, y: float, area: Tuple[int, int, int, int]) -> bool:
        ax, ay, aw, ah = area
        return ax <= x < ax + aw and ay <= y < ay + ah

    @staticmethod
    def _clamp_into_window(x: float, y: float, area: Tuple[int, int, int, int]) -> Tuple[float, float]:
        """Ближайшая точка внутри рамки окна (курсор уехал — возвращаем без прыжка к цели)."""
        ax, ay, aw, ah = area
        return (min(max(x, ax + 1.0), ax + aw - 2.0),
                min(max(y, ay + 1.0), ay + ah - 2.0))

    def _move_cursor_smooth(self, heading: float, area: Tuple[int, int, int, int], dt: float) -> None:
        cfg = self.cfg
        driver = cfg.mouse_driver
        tx, ty = self._cursor_target(heading, area)

        if driver == "absolute":
            # Старый способ: скользим по дуге телепортами SetCursorPos (внутри окна).
            self._move_cursor_absolute(heading, area, dt)
            return

        if self._cursor_angle is None:
            # Первый кадр (или после паузы): БЕЗ телепорта. Если курсор выехал
            # за рамку окна (другой монитор) — возвращаем ближайшей точкой внутри,
            # иначе просто запоминаем, где он, и дальше ведём дельтами.
            self._cursor_angle = heading
            if driver == "hybrid":
                cur_x, cur_y = self.inp.cursor_pos()
                if not self._inside_window(cur_x, cur_y, area):
                    cur_x, cur_y = self._clamp_into_window(cur_x, cur_y, area)
                    self.inp.set_cursor(int(cur_x), int(cur_y))
                self._est_x, self._est_y = cur_x, cur_y
            else:
                self._est_x, self._est_y = self._clamp_into_window(self._est_x, self._est_y, area)
            return

        # Замкнутый контур (hybrid / relative): дельта = ВСЯ дистанция до цели,
        # но не больше cursor_max_delta: гигантская дельта (курсор успел уехать
        # на другой монитор) крутила червя до «откидывания».
        if driver == "hybrid":
            cur_x, cur_y = self.inp.cursor_pos()
            if not self._inside_window(cur_x, cur_y, area):
                cur_x, cur_y = self._clamp_into_window(cur_x, cur_y, area)
                self.inp.set_cursor(int(cur_x), int(cur_y))
        else:
            cur_x, cur_y = self._clamp_into_window(self._est_x, self._est_y, area)
            self._est_x, self._est_y = cur_x, cur_y
        dx, dy = tx - cur_x, ty - cur_y
        dist = math.hypot(dx, dy)
        max_delta = max(20.0, min(cfg.cursor_max_delta, 0.35 * min(area[2], area[3])))
        if dist > max_delta:
            dx, dy = dx * max_delta / dist, dy * max_delta / dist
        if abs(dx) >= 1.0 or abs(dy) >= 1.0:
            self.inp.move_mouse_rel(dx, dy)
            self._est_x, self._est_y = cur_x + dx, cur_y + dy

    def _move_cursor_absolute(self, heading: float, area: Tuple[int, int, int, int], dt: float) -> None:
        """Старый драйвер: дуга мелкими телепортами SetCursorPos (мышь не заблокирована)."""
        cfg = self.cfg
        ax, ay, aw, ah = area
        center_x = ax + aw / 2.0 + cfg.center_offset_x
        center_y = ay + ah / 2.0 + cfg.center_offset_y
        radius = min(cfg.steer_radius, aw / 2.0 - 10, ah / 2.0 - 10)

        if self._cursor_angle is None:
            # Первый кадр (или после паузы): ставим курсор прямо на курс.
            self._cursor_angle = heading
            self.inp.set_cursor(center_x + radius * math.cos(heading),
                                center_y + radius * math.sin(heading))
            return

        # Угол курсора догоняет курс не быстрее turn_rate_deg °/сек.
        max_turn = math.radians(cfg.turn_rate_deg) * max(dt, 1e-3)
        diff = _wrap(heading - self._cursor_angle)
        if diff > max_turn:
            diff = max_turn
        elif diff < -max_turn:
            diff = -max_turn

        # Дробим движение на мелкие шаги по дуге: непрерывность вместо телепорта.
        step = math.radians(max(0.5, cfg.cursor_step_deg))
        moved = 0.0
        sign = 1.0 if diff > 0 else -1.0
        while abs(diff) - abs(moved) > step:
            moved += sign * step
            angle = self._cursor_angle + moved
            self.inp.set_cursor(center_x + radius * math.cos(angle),
                                center_y + radius * math.sin(angle))
        self._cursor_angle = _wrap(self._cursor_angle + diff)
        self.inp.set_cursor(center_x + radius * math.cos(self._cursor_angle),
                            center_y + radius * math.sin(self._cursor_angle))

    # ── клавиши ──
    def _apply_keys_smooth(self, heading: float) -> None:
        cfg = self.cfg
        sector = int(round((math.degrees(heading) + 90.0) / 45.0)) % 8
        if self._keys_sector is not None and self._keys_sector != sector:
            # Гистерезис: держим текущий сектор, пока курс не вышел из его половины.
            cur_center = math.radians(self._keys_sector * 45.0 - 90.0)
            if abs(_wrap(heading - cur_center)) < math.pi / 4 - math.radians(cfg.keys_hysteresis_deg):
                sector = self._keys_sector
        if self._keys_sector == sector and self._held:
            return
        want = set(keys_for_heading(math.radians(sector * 45.0 - 90.0), cfg))
        for name in self._held - want:
            self.inp.key_up(name)
        for name in want - self._held:
            self.inp.key_down(name)
        self._held = want
        self._keys_sector = sector

    def apply(self, heading: float, boost: bool, area: Tuple[int, int, int, int], dt: float = 0.05) -> None:
        if self.cfg.steer_mode == "mouse":
            self._move_cursor_smooth(heading, area, dt)
        else:
            self._apply_keys_smooth(heading)
        self.set_boost(boost, time.time())

    def set_boost(self, on: bool, now: Optional[float] = None) -> None:
        """Включает/отпускает буст с антидребезгом: «мозг» решает каждый кадр и
        может щёлкать решением туда-сюда; игра на частые переключения не реагирует.
        Отпускание задерживается на boost_hysteresis_sec после последнего «да»."""
        if on:
            self._boost_off_since = None
        elif self._boost_on and self._boost_off_since is None:
            self._boost_off_since = now if now is not None else time.time()
        if not on and self._boost_on and self._boost_off_since is not None:
            if (now if now is not None else time.time()) - self._boost_off_since < self.cfg.boost_hysteresis_sec:
                return   # держим буст ещё немного — вдруг «мозг» передумает
        if on == self._boost_on:
            return
        for key in self.cfg.boost_keys:
            if key in MOUSE_BUTTON_NAMES:
                self.inp.mouse_button(key, on)
            else:
                (self.inp.key_down if on else self.inp.key_up)(key)
        self._boost_on = on

    def release_all(self) -> None:
        for name in list(self._held):
            self.inp.key_up(name)
        self._held.clear()
        self._keys_sector = None
        self.set_boost(False, time.time())
        self._boost_off_since = None

    def reset(self) -> None:
        """Пауза/продолжить: сбрасываем запомненный угол курсора, чтобы не рвануло."""
        self._cursor_angle = None
        self._keys_sector = None
        self._boost_off_since = None
