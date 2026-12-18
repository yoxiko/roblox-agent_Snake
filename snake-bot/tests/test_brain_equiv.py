"""Проверка эквивалентности Lua- и Python-«мозга» на случайных кадрах.

Генерирует случайные поля опасности и наборы еды, прогоняет оба движка
с одинаковым состоянием и сравнивает решения. Допуск — до 0.5° на курсе:
крошечные расхождения возможны из-за округления float32/float64.
"""

from __future__ import annotations

import math
import os
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from snakebot.config import Config
from snakebot.brain import Brain
from snakebot.brain_lua import LuaBrain


class FakeInfo:
    def __init__(self, field, foods):
        self.field = field
        self.foods = foods


def main() -> int:
    cfg = Config()
    size = (400, 400)
    rng = np.random.default_rng(42)
    py = Brain(cfg, size)
    lua = LuaBrain(cfg, size)

    worst = 0.0
    n_boost_mismatch = 0
    for frame_i in range(40):
        # Синтетическое поле: несколько «зон опасности» вокруг случайных точек.
        field = np.zeros(size, np.float32)
        for _ in range(rng.integers(1, 6)):
            x, y = rng.integers(0, size[0], 2)
            r = rng.uniform(20, 90)
            yy, xx = np.ogrid[:size[0], :size[1]]
            field += np.clip(1.0 - np.sqrt((xx - x) ** 2 + (yy - y) ** 2) / r, 0, 1).astype(np.float32)
        field = np.clip(field, 0, 1)
        foods = [(float(rng.uniform(-180, 180)), float(rng.uniform(-180, 180)),
                  float(rng.uniform(10, 400))) for _ in range(int(rng.integers(0, 12)))]
        info = FakeInfo(field, foods)

        d_py = py.decide(info, dt=0.05, now=frame_i * 0.05)
        d_lua = lua.decide(info, dt=0.05, now=frame_i * 0.05)

        diff = math.degrees(abs((d_py.heading - d_lua.heading + math.pi) % (2 * math.pi) - math.pi))
        worst = max(worst, diff)
        if d_py.boost != d_lua.boost:
            n_boost_mismatch += 1
        # Синхронизируем состояния, чтобы расхождения не накапливались:
        lua.state.heading = d_py.heading
        lua.state.target_smooth = d_py.target_smooth

    print(f"кадров: 40, максимальное расхождение курса: {worst:.3f}°, "
          f"несовпадений буста: {n_boost_mismatch}")
    ok = worst < 0.5 and n_boost_mismatch == 0
    print("Результат: " + ("ПРОЙДЕНО" if ok else "НЕ ПРОЙДЕНО"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
