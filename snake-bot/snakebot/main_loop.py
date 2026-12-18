"""Рабочий цикл бота для Windows: захват → зрение → мозг → плавное управление."""

from __future__ import annotations

import math
import os
import time
from typing import List

import cv2
import numpy as np

from .config import Config
from .vision import Vision
from .brain_lua import make_brain, HAS_LUPA
from .controller import SmoothController
from .input_win import WinInput, Hotkeys, vk_of
from .screen import Screen
from .overlay import draw_overlay, Calibrator, DEBUG_WIN, VisionOverlayConfig
from .selftest import run_selftest


def countdown(seconds: int) -> None:  # pragma: no cover - только Windows
    for remaining in range(seconds, 0, -1):
        print(f"Старт через {remaining}... (не переключайтесь из окна Roblox)")
        time.sleep(1.0)
    print("Бот работает. F8 — пауза, F7 — отладка, F6 — выход.")


def _focus_game(inp: WinInput, cfg: Config) -> bool:
    """Активирует окно Roblox (Alt-обход запрета кражи фокуса). БЕЗ кликов:
    змейка ведётся одним курсором, лишние нажатия в игре не нужны.

    Без фокуса Roblox не получает движения мыши — червячок «не слушается».
    Возвращает True, если окно найдено и активировано."""
    hwnd = inp.find_window(cfg.window_title, cfg.window_process)
    if not hwnd:
        return False
    inp.focus_window(hwnd)
    return True


def save_shot(cfg: Config, folder: str) -> int:  # pragma: no cover - только Windows
    """Один кадр + маски в файлы: для проверки настроек без окна отладки."""
    inp = WinInput()
    screen = Screen(cfg, inp)
    try:
        frame, area, ui = screen.grab()
    except RuntimeError as exc:
        print(f"[X] {exc}")
        return 2
    finally:
        screen.close()
    info = Vision(cfg).analyze(frame, ui)
    brain, _ = make_brain(cfg, (info.field.shape[1], info.field.shape[0]))
    decision = brain.decide(info, dt=1.0 / cfg.target_fps)
    os.makedirs(folder, exist_ok=True)
    cv2.imwrite(os.path.join(folder, "frame.png"), frame)
    cv2.imwrite(os.path.join(folder, "overlay.png"), draw_overlay(info, decision, "single shot"))
    cv2.imwrite(os.path.join(folder, "food_mask.png"), info.food_mask)
    cv2.imwrite(os.path.join(folder, "danger_mask.png"), info.danger)
    if info.wall is not None:
        cv2.imwrite(os.path.join(folder, "wall_mask.png"), info.wall)
    print(f"Сохранено в папку {os.path.abspath(folder)}: frame.png, overlay.png, food_mask.png, danger_mask.png"
          + (", wall_mask.png" if info.wall is not None else ""))
    wall_px = int((info.wall > 0).sum()) if info.wall is not None else 0
    print(f"Найдено еды: {len(info.foods)}, пикселей опасности: {int((info.danger > 0).sum())}, "
          f"пикселей стены: {wall_px}")
    return 0


def test_steer(cfg: Config) -> int:  # pragma: no cover - только Windows
    """Живая проверка руления без «мозга»: змейка должна поехать по 4 направлениям.

    Проверяет именно связку «контроллер → игра»: если тут червячок слушается,
    а при обычном запуске нет — проблема в мозге/зрении, если и тут нет — в вводе
    (фокус окна, режим мыши). Кликов нет: ведём только курсором. Выход: Ctrl+C или F6."""
    inp = WinInput()
    hotkeys = Hotkeys(inp)
    screen = Screen(cfg, inp)
    controller = SmoothController(cfg, inp)
    area = screen.locate(force=True)
    if not screen.using_window:
        print("[!] Окно Roblox не найдено — проверять руление не в чем. Откройте игру.")
        screen.close()
        return 2
    inp.bind_game_window(screen.hwnd)
    print(f"Окно игры найдено: {area[2]}x{area[3]} px, процесс проверен.")
    if cfg.focus_game_on_start:
        _focus_game(inp, cfg)
    print("Проверка руления: змейка поедет вправо → вниз → влево → вверх (по 4 сек), БЕЗ кликов.")
    print("Если червячок повторяет — управление работает. Не переключайтесь из окна игры. Выход: Ctrl+C или F6.")
    directions = [("вправо", 0.0), ("вниз", math.pi / 2), ("влево", math.pi), ("вверх", -math.pi / 2)]
    dt = 0.05
    try:
        while True:
            for name, heading in directions:
                end = time.time() + 4.0
                print(f"  едем {name}...")
                while time.time() < end:
                    if hotkeys.pressed(cfg.hotkey_quit):
                        print("Выход.")
                        return 0
                    if not inp.game_active():
                        print("  [стоп] окно игры не активно — ввод не отправляется.")
                        time.sleep(0.2)
                        continue
                    controller.apply(heading, False, area, dt=dt)
                    time.sleep(dt)
    except KeyboardInterrupt:
        print("\nПроверка прервана.")
    finally:
        controller.release_all()
        screen.close()
    return 0


def main_loop(cfg: Config, cfg_path: str, start_debug: bool) -> int:  # pragma: no cover - только Windows
    inp = WinInput()
    hotkeys = Hotkeys(inp)
    screen = Screen(cfg, inp)
    controller = SmoothController(cfg, inp)
    vision = Vision(cfg)
    calibrator = Calibrator(cfg, cfg_path)
    brain = None
    engine = "?"

    paused = cfg.start_paused
    debug = start_debug
    last_status = 0.0
    frame_times: List[float] = []
    period = 1.0 / max(1.0, cfg.target_fps)

    area = screen.locate(force=True)
    if not screen.using_window:
        if cfg.strict_window:
            print(f"[X] Окно Roblox (заголовок «{cfg.window_title}», процесс «{cfg.window_process or 'любой'}») "
                  "не найдено. В режиме strict_window бот работает ТОЛЬКО в окне игры.")
            print("    Откройте игру в Roblox и запустите бота снова.")
            screen.close()
            return 2
        print("[!] Окно игры не найдено — используется основной монитор (strict_window выключен).")
    inp.bind_game_window(screen.hwnd)   # шлюз: нажатия и курсор — только в окно Roblox
    if screen.using_window:
        print(f"Окно игры: {area[2]}x{area[3]} px, процесс проверен, ввод — только в него.")
    if cfg.brain_engine == "lua" and not HAS_LUPA:
        print("[i] lupa не установлена — мозг будет работать на Python. pip install lupa — для Lua.")
    if cfg.focus_game_on_start and screen.using_window:
        if _focus_game(inp, cfg):
            print("[i] Окно игры активировано (без кликов) — двигается только курсор.")
        else:
            print("[!] Не удалось активировать окно игры — кликните по Roblox вручную.")
    if paused:
        print("Бот на паузе. Нажмите F8, чтобы начать.")

    lost_focus_at: float = 0.0   # когда впервые заметили потерю фокуса (0 — фокус есть)
    try:
        while True:
            tick_start = time.time()
            if hotkeys.pressed(cfg.hotkey_quit):
                print("Выход.")
                break
            if hotkeys.pressed(cfg.hotkey_debug):
                debug = not debug
                if not debug:
                    cv2.destroyAllWindows()
            if hotkeys.pressed(cfg.hotkey_toggle):
                paused = not paused
                if paused:
                    controller.release_all()
                    print("Пауза.")
                else:
                    countdown(cfg.countdown_sec)
                    if cfg.focus_game_on_start and screen.using_window:
                        # Пользователь мог кликнуть в другое окно во время паузы — фокусим игру.
                        if _focus_game(inp, cfg):
                            print("[i] Фокус возвращён на игру.")
                    controller.reset()   # не рвать курсор после паузы
                    if brain is not None:
                        brain.state.last_food_time = time.time()

            if paused:
                if debug:
                    frame, area, ui = screen.grab()
                    info = vision.analyze(frame, ui)
                    calibrator.info = info
                    cv2.imshow(DEBUG_WIN, draw_overlay(info, None, "PAUSED"))
                    cv2.setWindowTitle(DEBUG_WIN, DEBUG_WIN)
                    cv2.waitKey(1)
                time.sleep(0.05)
                continue

            # Каждая итерация — не активна ли игра? Пока Roblox не в фокусе,
            # ввод НЕ отправляется вовсе (шлюз отбрасывает его в WinInput),
            # кнопки отпускаются один раз, и змейка просто ждёт.
            if screen.using_window and not inp.game_active():
                if not inp.window_alive(screen.hwnd):
                    print("[X] Окно Roblox закрылось — выходим.")
                    break
                if lost_focus_at == 0.0:
                    lost_focus_at = time.time()
                    controller.release_all()
                    print("[стоп] Окно Roblox не активно — ввод приостановлен. "
                          "Верните фокус игре (или F8 — пауза).")
                if debug:
                    frame, area, ui = screen.grab()
                    info = vision.analyze(frame, ui)
                    calibrator.info = info
                    cv2.imshow(DEBUG_WIN, draw_overlay(info, None, "WAITING FOCUS"))
                    cv2.setWindowTitle(DEBUG_WIN, DEBUG_WIN)
                    cv2.waitKey(1)
                time.sleep(0.1)
                continue
            if lost_focus_at != 0.0:
                lost_focus_at = 0.0
                controller.reset()
                print("[пуск] Фокус вернулся — продолжаю.")

            try:
                frame, area, ui = screen.grab()
            except RuntimeError as exc:
                print(f"[X] Окно игры пропало: {exc}")
                break
            dt = min(0.2, max(1e-3, period))
            info = vision.analyze(frame, ui)
            if brain is None:
                brain, engine = make_brain(cfg, (info.field.shape[1], info.field.shape[0]))
                print(f"Мозг работает на {engine}.")
            decision = brain.decide(info, dt=dt, now=time.time())
            controller.apply(decision.heading, decision.boost, area, dt=dt)

            if debug:
                calibrator.info = info
                fps = 1.0 / float(np.mean(frame_times)) if len(frame_times) >= 5 and np.mean(frame_times) > 0 else 0.0
                wall_px = int((info.wall > 0).sum()) if info.wall is not None else 0
                status = (f"fps {fps:4.1f} | food {len(info.foods):3d} | danger {decision.danger:4.2f} | "
                          f"wall {wall_px:6d} | boost {int(decision.boost)} | hdg {math.degrees(decision.heading):6.1f}")
                cv2.imshow(DEBUG_WIN, draw_overlay(info, decision, status))
                key = cv2.waitKey(1) & 0xFF
                if key == 27:
                    debug = False
                    cv2.destroyAllWindows()

            now = time.time()
            if now - last_status >= 1.0:
                last_status = now
                wall_px = int((info.wall > 0).sum()) if info.wall is not None else 0
                mov_px = int((info.moving > 0).sum()) if info.moving is not None else 0
                head_off = math.hypot(info.head[0] - info.center[0], info.head[1] - info.center[1])
                gate_info = f" | ввод откинут: {inp.gate.dropped}" if inp.gate.dropped else ""
                print(f"[{time.strftime('%H:%M:%S')}] еда: {len(info.foods):3d} | опасность по курсу: {decision.danger:.2f} | "
                      f"стена: {wall_px} px | движ: {mov_px} px | курс: {math.degrees(decision.heading):6.1f}° | "
                      f"буст: {'да' if decision.boost else 'нет'} | голова: {head_off:.0f}px{gate_info}")
            elapsed = time.time() - tick_start
            time.sleep(max(0.0, period - elapsed))
            frame_times.append(max(1e-3, time.time() - tick_start))
            del frame_times[:-20]
    except KeyboardInterrupt:
        print("\nПрервано (Ctrl+C).")
    finally:
        controller.release_all()
        screen.close()
        cv2.destroyAllWindows()
    return 0
