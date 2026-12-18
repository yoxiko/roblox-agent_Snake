#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_env.py — проверка установки проекта snake-bot (запускается из START.bat).

Проверяет по шагам: версия Python, обязательные пакеты (numpy, opencv, mss),
необязательная lupa (Lua-мозг), работоспособность обоих движков «мозга»,
целостность файлов проекта и создание файла настроек. Каждая строка —
[ OK ] / [ПРОБЛЕМА]. Код возврата: 0 — всё в порядке, 1 — есть проблемы.
"""

from __future__ import annotations

import importlib
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

REQUIRED = [("numpy", "numpy"), ("cv2", "opencv-python"), ("mss", "mss")]
OPTIONAL = [("lupa", "lupa (Lua-движок «мозга»; без неё бот работает на Python)")]
MIN_PY = (3, 9)

project_dir = os.path.dirname(os.path.abspath(__file__))
problems: list = []


def ok(msg: str) -> None:
    print(f"  [ OK ] {msg}")


def fail(msg: str, hint: str = "") -> None:
    print(f"  [ПРОБЛЕМА] {msg}")
    if hint:
        print(f"            подсказка: {hint}")
    problems.append(msg)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    print("Проверка установки snake-bot")
    print("=" * 46)

    # 1. Python
    print("[1/5] Python")
    if sys.version_info >= MIN_PY:
        ok(f"Python {sys.platform}: {sys.version.split()[0]} (нужно >= {MIN_PY[0]}.{MIN_PY[1]})")
    else:
        fail(f"Python {sys.version.split()[0]}, а нужно >= {MIN_PY[0]}.{MIN_PY[1]}",
             "установите Python с python.org и перезапустите START.bat")

    # 2. Обязательные пакеты
    print("[2/5] Обязательные пакеты")
    for module, title in REQUIRED:
        try:
            mod = importlib.import_module(module)
            version = getattr(mod, "__version__", None)
            ok(f"{title} установлен" + (f" (версия {version})" if version else ""))
        except Exception as exc:
            fail(f"не найден пакет {title}: {exc}",
                 "запустите START.bat и выберите «Установить зависимости», "
                 "или вручную: pip install -r requirements.txt")

    # 3. Необязательная lupa
    print("[3/5] Lua-движок (необязательный)")
    lua_engine = False
    try:
        import lupa
        version = getattr(lupa, "__version__", "?")
        runtime = lupa.LuaRuntime()
        lua_ver = runtime.lua_implementation
        ok(f"lupa {version} установлен, интерпретатор: {lua_ver}")
        lua_engine = True
    except Exception as exc:
        print(f"  [инфо] lupa не установлена: {exc}")
        print("         бот автоматически переключится на Python-мозг (эквивалентный)")

    # 4. Файлы проекта + движки мозга
    print("[4/5] Файлы проекта и «мозг»")
    expected = ["snake_bot.py", "requirements.txt", "README.md", "snakebot", "tests"]
    for name in expected:
        path = os.path.join(project_dir, name)
        if os.path.exists(path):
            ok(f"на месте: {name}")
        else:
            fail(f"не найден {name}", "скачайте проект целиком и не переименовывайте папки")
    try:
        from snakebot.config import Config
        errors = Config().validate()
        if errors:
            fail("настройки по умолчанию не проходят проверку: " + "; ".join(errors))
        else:
            ok("настройки по умолчанию корректны")
        from snakebot.brain import Brain
        from snakebot.brain_lua import HAS_LUPA, LuaBrain
        import numpy as np

        class _FakeInfo:
            def __init__(self):
                self.field = np.zeros((100, 100), np.float32)
                self.foods = [(30.0, -20.0, 120.0)]

        if HAS_LUPA:
            brain = LuaBrain(Config(), (100, 100))
            engine_name = "Lua"
        else:
            brain = Brain(Config(), (100, 100))
            engine_name = "Python (lupa не установлена)"
        decision = brain.decide(_FakeInfo(), dt=0.05, now=0.1)
        ok(f"«мозг» принимает решения, движок: {engine_name} "
           f"(курс старта: {decision.heading:.2f} рад)")
    except Exception as exc:
        fail(f"«мозг» не запустился: {exc}", "перекачайте проект; если не поможет — напишите нам")

    # 5. Файл настроек
    print("[5/5] Файл настроек")
    cfg_path = os.path.join(project_dir, "snake_bot_config.json")
    try:
        from snakebot.config import Config
        if not os.path.exists(cfg_path):
            Config().save(cfg_path)
            ok(f"создан новый {os.path.basename(cfg_path)} с настройками по умолчанию")
        else:
            cfg = Config.load(cfg_path)
            errors = cfg.validate()
            if errors:
                fail(f"в {os.path.basename(cfg_path)} ошибки: " + "; ".join(errors))
            else:
                ok(f"{os.path.basename(cfg_path)} найден и корректен")
    except Exception as exc:
        fail(f"не удалось подготовить файл настроек: {exc}")

    print("=" * 46)
    if problems:
        print(f"Проверка НЕ пройдена: проблем — {len(problems)}.")
        print("План: START.bat → «Установить зависимости», затем «Проверить установку».")
        return 1
    print("Проверка пройдена." + ("" if lua_engine else " (Lua-движок пропущен — это нормально)"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
