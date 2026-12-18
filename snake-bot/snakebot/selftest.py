"""Синтетическая арена для самопроверки: мир в цветах реальной игры + прогон бота.

Проверяет и «зрение», и «мозг», и плавность управления без Roblox: рисует тёмно-синий
пол, светящиеся шары с ореолом, двухцветных змеек и прогоняет бота по миру.
Критерии: ни одного столкновения и достаточно съеденных шаров.
"""

from __future__ import annotations

import copy
import math
import os
import time
from typing import List, Tuple

import cv2
import numpy as np

from .config import Config
from .vision import Vision, FrameInfo
from .brain import Brain, Decision
from .brain_lua import make_brain
from .overlay import draw_overlay, VisionOverlayConfig

# Цвета сняты со скриншота реальной игры (BGR). Палитра чужих змеек — без красных
# оттенков: красное у стены/края зарезервировано под детектор стены («Arena Edge»).
FOOD_PALETTE = [(86, 255, 0), (89, 4, 255), (82, 255, 255), (255, 255, 255), (200, 120, 255), (60, 200, 255)]
SNAKE_PALETTE = [(215, 40, 180), (220, 60, 120), (40, 100, 255), (255, 180, 40), (40, 180, 70)]
PLAYER_DARK = (100, 0, 0)      # тёмно-синие сегменты тела: слишком тусклые, чтобы бот их видел
PLAYER_LIGHT = (240, 213, 0)   # ярко-голубые сегменты и голова
BG_COLOR = (42, 16, 10)        # тёмно-синий фон арены с сотами
OUTSIDE_COLOR = (10, 0, 20)    # за стеной: почти чёрная пустота
WALL_CORE = (40, 20, 210)      # ядро стены: ярко-красная полоса (RGB 210,20,40)
WALL_GLOW = (34, 8, 110)       # туман перед стеной: тускло-красный (RGB 110,8,34)
WORLD_SIZE = 1600
ARENA_RADIUS = 720             # круглая арена: стена по окружности этого радиуса


def _crop_torus(img: np.ndarray, cx: int, cy: int, size: int) -> np.ndarray:
    iy = (np.arange(cy - size // 2, cy - size // 2 + size)) % img.shape[0]
    ix = (np.arange(cx - size // 2, cx - size // 2 + size)) % img.shape[1]
    return img[np.ix_(iy, ix)].copy()


def _draw_wall(world: np.ndarray, truth: np.ndarray) -> None:
    """Стена «Arena Edge»: яркое красное кольцо и тусклый красный туман перед ним.

    Рисуется как в реальной игре: туман (WALL_GLOW) шире ядра и тусклый — ниже
    порогов generic-опасности и еды; ядро (WALL_CORE) яркое. Без детектора стены
    бот такой туман не видит и врезается — это и проверяется.
    """
    h, w = world.shape[:2]
    yy, xx = np.ogrid[:h, :w]
    dist = np.sqrt((xx - w / 2.0) ** 2 + (yy - h / 2.0) ** 2)
    glow = (dist >= ARENA_RADIUS - 55) & (dist < ARENA_RADIUS)
    core = (dist >= ARENA_RADIUS) & (dist < ARENA_RADIUS + 14)
    world[glow] = WALL_GLOW
    world[core] = WALL_CORE
    world[dist >= ARENA_RADIUS + 14] = OUTSIDE_COLOR
    truth[dist >= ARENA_RADIUS - 10] = 255   # в стену тоже нельзя


def make_world(seed: int, n_orbs: int = 2600, n_snakes: int = 16) -> Tuple[np.ndarray, np.ndarray, dict]:
    """Арена в цветах реальной игры: тёмно-синий пол, светящиеся шары, чужие змейки."""
    rng = np.random.default_rng(seed)
    world = np.full((WORLD_SIZE, WORLD_SIZE, 3), OUTSIDE_COLOR, np.uint8)
    yy, xx = np.ogrid[:WORLD_SIZE, :WORLD_SIZE]
    inside = ((xx - WORLD_SIZE / 2) ** 2 + (yy - WORLD_SIZE / 2) ** 2) < (ARENA_RADIUS - 55) ** 2
    world[inside] = BG_COLOR
    for _ in range(4000):  # серый узор на полу — шум, который бот не должен принимать за еду
        x, y = (int(v) for v in rng.integers(0, WORLD_SIZE, 2))
        if not inside[y, x]:
            continue
        cv2.circle(world, (x, y), 2, (45, 45, 45), -1)
    for _ in range(2500):  # тусклые звёздочки фона: яркие, но мелкие и серые — не еда
        x, y = (int(v) for v in rng.integers(0, WORLD_SIZE, 2))
        if not inside[y, x]:
            continue
        world[y, x] = (185 + int(rng.integers(0, 30)), 175, 160)

    truth = np.zeros((WORLD_SIZE, WORLD_SIZE), np.uint8)
    for _ in range(n_snakes):
        x, y = rng.uniform(100, WORLD_SIZE - 100, 2)
        if not inside[int(y), int(x)]:
            continue
        angle = rng.uniform(0, 2 * math.pi)
        points = []
        for _ in range(60):
            points.append([int(x), int(y)])
            angle += rng.normal(0, 0.45)
            x += 12 * math.cos(angle)
            y += 12 * math.sin(angle)
            if not (0 <= x < WORLD_SIZE and 0 <= y < WORLD_SIZE) or not inside[int(y) % WORLD_SIZE, int(x) % WORLD_SIZE]:
                break
        pts = np.array(points, np.int32).reshape(-1, 1, 2)
        color = SNAKE_PALETTE[int(rng.integers(0, len(SNAKE_PALETTE)))]
        cv2.polylines(world, [pts], False, color, 16, lineType=cv2.LINE_AA)
        cv2.polylines(truth, [pts], False, 255, 16)

    # Шары еды с ореолом, как в игре: яркое ядро и затухающие кольца вокруг.
    orb_x = rng.uniform(60, WORLD_SIZE - 60, n_orbs)
    orb_y = rng.uniform(60, WORLD_SIZE - 60, n_orbs)
    keep = ((orb_x - WORLD_SIZE / 2) ** 2 + (orb_y - WORLD_SIZE / 2) ** 2) < (ARENA_RADIUS - 90) ** 2
    orb_x, orb_y = orb_x[keep], orb_y[keep]
    orb_r = rng.integers(4, 7, len(orb_x))
    bg = np.array(BG_COLOR, np.float32)
    for i in range(len(orb_x)):
        x, y, r = int(orb_x[i]), int(orb_y[i]), int(orb_r[i])
        color = np.array(FOOD_PALETTE[int(rng.integers(0, len(FOOD_PALETTE)))], np.float32)
        for k, weight in ((1.7, 0.45), (1.35, 0.72)):
            ring = (color * weight + bg * (1.0 - weight)).astype(np.uint8)
            cv2.circle(world, (x, y), max(2, int(round(r * k))), (int(ring[0]), int(ring[1]), int(ring[2])), -1)
        cv2.circle(world, (x, y), r, (int(color[0]), int(color[1]), int(color[2])), -1)
    _draw_wall(world, truth)
    return world, truth, {"x": orb_x, "y": orb_y, "r": orb_r, "alive": np.ones(len(orb_x), bool)}


def run_selftest(cfg: Config, ticks: int = 800, seed: int = 7, shot_path: str = "", speed: float = 4.0,
                 n_snakes: int = 16, verbose: bool = True, brain_factory=None) -> bool:
    """Прогоняет бота в синтетическом мире. Успех: ни одного столкновения и достаточно съедено."""
    # Мир симуляции нарисован сразу в «обработанных» пикселях, поэтому кадр не уменьшаем,
    # а радиусы, заданные в полных пикселях экрана, переводим в обработанные.
    sim_cfg = copy.deepcopy(cfg)
    from .screen import capture_side   # авто-размер кадра, как в реальном цикле
    cap = capture_side(cfg, WORLD_SIZE, WORLD_SIZE)
    view = int(round(cap * cfg.process_scale))
    sim_cfg.process_scale = 1.0
    sim_cfg.player_exclusion_radius = int(round(cfg.player_exclusion_radius * cfg.process_scale))
    VisionOverlayConfig.radius = sim_cfg.player_exclusion_radius
    world, truth, orbs = make_world(seed, n_snakes=n_snakes)
    vision = Vision(sim_cfg)
    if brain_factory is None:
        brain, engine = make_brain(sim_cfg, (view, view))
    else:
        brain, engine = brain_factory(sim_cfg, (view, view))

    # Стартуем там, где в радиусе 60 px нет чужих тел.
    px = py = WORLD_SIZE // 2
    for radius in range(0, 600, 20):
        candidates = [(WORLD_SIZE // 2 + radius, WORLD_SIZE // 2), (WORLD_SIZE // 2, WORLD_SIZE // 2 + radius),
                      (WORLD_SIZE // 2 - radius, WORLD_SIZE // 2), (WORLD_SIZE // 2, WORLD_SIZE // 2 - radius)]
        free = [c for c in candidates if not truth[c[1] - 60:c[1] + 60, c[0] - 60:c[0] + 60].any()]
        if free:
            px, py = free[0]
            break

    trail: List[Tuple[float, float]] = []
    eaten = collisions = near_ticks = danger_frames = 0
    wall_hits = wall_close = 0
    turn_sum = 0.0           # сумма |поворотов| за кадр — метрика плавности
    max_turn_seen = 0.0
    min_distance = float("inf")
    distance_sum = 0.0
    head_kernel = np.ones((9, 9), np.uint8)
    started = time.time()
    shot_saved = False
    dt = 1.0 / max(1.0, cfg.target_fps)

    for tick in range(ticks):
        frame = _crop_torus(world, int(px), int(py), view)
        truth_view = _crop_torus(truth, int(px), int(py), view)

        # Хвост игрока: чередование тусклых и ярких сегментов, как у змейки на скриншоте.
        # Голова всегда ярко-голубая — по её цвету бот узнаёт своё тело.
        tail_points = max(2, int((20 + 2 * eaten) / speed))
        trail.append((px, py))
        del trail[:-tail_points]
        if len(trail) >= 2:
            rel = np.array([[(x - px + WORLD_SIZE / 2) % WORLD_SIZE - WORLD_SIZE / 2,
                             (y - py + WORLD_SIZE / 2) % WORLD_SIZE - WORLD_SIZE / 2] for x, y in trail])
            pts = (rel + view // 2).astype(np.int32).reshape(-1, 1, 2)
            cv2.polylines(frame, [pts], False, PLAYER_DARK, 16, lineType=cv2.LINE_AA)
            for j in range(0, len(trail), 2):
                pj = (int(rel[j][0] + view // 2), int(rel[j][1] + view // 2))
                cv2.circle(frame, pj, 8, PLAYER_LIGHT, -1, lineType=cv2.LINE_AA)
            cv2.circle(frame, (view // 2, view // 2), 9, PLAYER_LIGHT, -1, lineType=cv2.LINE_AA)

        info = vision.analyze(frame)
        decision = brain.decide(info, dt=dt, now=tick * dt)
        if shot_path and tick == ticks // 2:
            status = f"selftest tick {tick} food={len(info.foods)} boost={int(decision.boost)}"
            overlay = draw_overlay(info, decision, status)
            os.makedirs(shot_path, exist_ok=True)
            cv2.imwrite(os.path.join(shot_path, "selftest_overlay.png"), overlay)
            cv2.imwrite(os.path.join(shot_path, "selftest_frame.png"), frame)
            shot_saved = True

        # Метрика плавности: насколько круто бот поворачивает за кадр.
        if tick > 0:
            turn = abs((decision.heading - prev_heading + math.pi) % (2 * math.pi) - math.pi)
            turn_sum += turn
            max_turn_seen = max(max_turn_seen, math.degrees(turn))
        prev_heading = decision.heading

        heading = decision.heading
        px = (px + speed * math.cos(heading)) % WORLD_SIZE
        py = (py + speed * math.sin(heading)) % WORLD_SIZE

        # Еда: голова в центре кадра, съедаем всё в радиусе 8 px.
        dx = (orbs["x"] - px + WORLD_SIZE / 2) % WORLD_SIZE - WORLD_SIZE / 2
        dy = (orbs["y"] - py + WORLD_SIZE / 2) % WORLD_SIZE - WORLD_SIZE / 2
        bite = orbs["alive"] & (dx * dx + dy * dy < 64.0)
        for idx in np.nonzero(bite)[0]:
            # Стираем шар вместе с ореолом, иначе остаётся призрачное кольцо.
            ghost = int(orbs["r"][idx] * 1.7) + 2
            cv2.circle(world, (int(orbs["x"][idx]), int(orbs["y"][idx])), ghost, BG_COLOR, -1)
            cv2.circle(world, (int(orbs["x"][idx]), int(orbs["y"][idx])), 1, (70, 45, 28), -1)
        eaten += int(bite.sum())
        orbs["alive"] &= ~bite

        # Столкновение: центр кадра попал в чужое тело (с запасом на радиус головы).
        if cv2.dilate(truth_view, head_kernel)[view // 2, view // 2]:
            collisions += 1
        # Стена: расстояние до центра арены против радиуса стены.
        dist_center = math.hypot(px - WORLD_SIZE / 2, py - WORLD_SIZE / 2)
        if dist_center >= ARENA_RADIUS - 10:
            wall_hits += 1
        elif dist_center >= ARENA_RADIUS - 55:
            wall_close += 1
        if truth_view.any():
            danger_frames += 1
            distance = float(cv2.distanceTransform((truth_view == 0).astype(np.uint8), cv2.DIST_L2, 5)[view // 2, view // 2])
            min_distance = min(min_distance, distance)
            distance_sum += distance
            near_ticks += int(distance < 15.0)

    seconds = time.time() - started
    fps = ticks / max(1e-6, seconds)
    # Критерий: ни одного столкновения (ни с телом, ни со стеной) и достаточно еды.
    min_food = max(1, int(round(0.05 * ticks)))
    safe = collisions == 0 and wall_hits == 0
    fed = eaten >= min_food
    # Плавность: лимит скорости поворота соблюдается (макс. поворот за кадр не выше
    # лимита), а средний поворот не выше 3/4 лимита — бот не крутится волчком.
    turn_limit = math.degrees(math.radians(cfg.turn_rate_deg) * dt)
    mean_turn = math.degrees(turn_sum / max(1, ticks - 1))
    smooth = mean_turn <= 0.75 * turn_limit and max_turn_seen <= turn_limit + 0.5
    passed = safe and fed and smooth
    mean_distance = distance_sum / max(1, danger_frames)
    if verbose:
        print("── Самопроверка на синтетической арене ──")
        print(f"Движок мозга: {engine}   Кадров: {ticks}   Скорость обработки: {fps:.1f} кадров/с")
        print(f"Съедено шариков: {eaten}   Столкновений с чужими змейками: {collisions}")
        print(f"Стена арены: касаний {wall_hits}, кадров вплотную к стене (ближе 55 px): {wall_close}")
        print(f"Повороты: средний {mean_turn:.1f}°/кадр, максимальный {max_turn_seen:.1f}°/кадр "
              f"(лимит {turn_limit:.1f}°)")
        print(f"Минимальное расстояние до чужого тела: {min_distance:.1f} px, среднее по кадрам с змейками в кадре: "
              f"{mean_distance:.1f} px (таких кадров: {danger_frames}), кадров ближе 15 px: {near_ticks}")
        if shot_path:
            print("Отладочная картинка: " + ("сохранена" if shot_saved else "НЕ сохранена"))
        print(f"Проверка безопасности (столкновений 0, касаний стены 0): {'да' if safe else 'НЕТ'}")
        print(f"Проверка сбора еды (съедено не меньше {min_food}): {'да' if fed else 'НЕТ'}")
        print(f"Проверка плавности (средний ≤ {0.75 * turn_limit:.1f}°, максимальный ≤ {turn_limit:.1f}°/кадр): "
              f"{'да' if smooth else 'НЕТ'}")
        print("Результат: " + ("ПРОЙДЕНО" if passed else "НЕ ПРОЙДЕНО"))
    else:
        print(f"съедено {eaten:3d}, столкновений {collisions}, касаний стены {wall_hits}, "
              f"мин. дистанция {min_distance:5.1f} px, поворот {mean_turn:4.1f}°/кадр, "
              f"{fps:4.1f} к/с -> {'ПРОЙДЕНО' if passed else 'НЕ ПРОЙДЕНО'}")
    return passed
