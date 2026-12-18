"""Настройки бота: значения по умолчанию, загрузка/сохранение JSON, проверка."""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field, fields, asdict
from typing import List

DEFAULT_CONFIG_FILE = "snake_bot_config.json"

# Названия клавиш, разрешённых в конфиге (проверяются в input_win / controller).
KEY_NAMES = [
    "1", "2", "3", "4", "5", "6", "7", "8", "9", "0",
    "q", "w", "e", "r", "t", "y", "u", "i", "o", "p",
    "a", "s", "d", "f", "g", "h", "j", "k", "l",
    "z", "x", "c", "v", "b", "n", "m",
    "shift", "lshift", "rshift", "ctrl", "lctrl", "rctrl", "alt", "space", "enter", "tab", "capslock",
    "up", "left", "down", "right",
]
MOUSE_NAMES = ["lmb", "rmb", "mmb", "x1", "x2"]


def valid_key_name(name: str) -> bool:
    return name in KEY_NAMES or bool(re.fullmatch(r"f\d{1,2}", name.strip().lower()))


@dataclass
class Config:
    # ── Управление ──
    steer_mode: str = "mouse"          # "mouse" — змейка бежит за курсором; "keys" — WASD
    steer_radius: int = 220            # mouse: на каком расстоянии (px) от центра держать курсор
    boost_keys: list = field(default_factory=lambda: ["lmb"])  # чем зажимать буст: lmb, rmb, mmb, x1, x2, shift, space, ctrl, e ...
    key_up: str = "w"
    key_down: str = "s"
    key_left: str = "a"
    key_right: str = "d"

    # ── Плавность движения ──
    # Раньше курсор прыгал на полный угол за один кадр (до 22°), из-за чего змейка
    # дёргалась и «еле двигалась». Теперь курсор движется по дуге с ограниченной
    # угловой скоростью, а цель дополнительно сглаживается EMA.
    mouse_driver: str = "hybrid"       # как двигать мышь: "hybrid" (дельты+позиция), "absolute" (SetCursorPos), "relative" (только дельты)
    turn_rate_deg: float = 240.0      # максимальная скорость поворота, °/сек
    mouse_easing: float = 0.45         # сглаживание цели (0 — без сглаживания, 0.9 — очень плавно)
    cursor_step_deg: float = 4.0       # шаг скользящего курсора, ≤0 — один телепорт за кадр
    keys_hysteresis_deg: float = 18.0  # мертвая зона WASD: не дёргаться между соседними секторами
    boost_hysteresis_sec: float = 0.25  # сколько держать буст после решения «выключить» (антидребезг)
    cursor_max_delta: float = 260.0    # максимальный сдвиг курсора за один кадр, px — защита от рывков
                                       # (раньше курсор улетало на второй монитор дельтой до 1200 px)
    focus_game_on_start: bool = True   # активировать окно Roblox при старте и после паузы (без кликов)

    # ── Захват экрана ──
    window_title: str = "Roblox"       # заголовок окна игры
    window_process: str = "RobloxPlayerBeta.exe"  # процесс окна игры; "" — не проверять (напр., игра в браузере)
    strict_window: bool = True         # работать ТОЛЬКО в окне Roblox: без окна не запускаться,
                                       # ввод — только в это окно и только пока оно активно
    capture_size: int = 0              # сторона квадрата захвата вокруг центра, px; 0 — АВТО
                                       # (80% меньшей стороны окна, не больше 1400)
    process_scale: float = 0.5         # во сколько раз уменьшается кадр перед анализом
    center_offset_x: int = 0
    center_offset_y: int = 0
    player_exclusion_radius: int = 70  # окрестность головы, px (ручной режим vision)
    own_hue_tolerance: int = 6        # допуск тона тела своей змейки (ручной режим vision)
    # Прямоугольники интерфейса в долях окна [x1, y1, x2, y2]: всё внутри игнорируется.
    ui_exclusions: list = field(default_factory=lambda: [
        [0.00, 0.00, 0.13, 0.10],   # кнопки Roblox слева сверху
        [0.26, 0.06, 0.74, 0.18],   # баннер-уведомление («You ate ...! +15 coins»)
        [0.74, 0.02, 1.00, 0.48],   # таблица лидеров справа
        [0.00, 0.78, 0.17, 1.00],   # деньги, килы, длина слева снизу
        [0.33, 0.85, 0.68, 1.00],   # панель способностей снизу
        [0.60, 0.62, 1.00, 1.00],   # миникарта и её красные кольца справа снизу
    ])

    # ── Автозрение: пороги калибруются по каждому кадру ──
    auto_vision: bool = True           # true — всё автоматически (голова в центре, свои цвета,
                                       # порог свечения); false — ручные HSV-диапазоны ниже
    auto_bright_min: int = 140         # нижняя граница порога «светится» (V): меньше — больше шума
    auto_bright_delta: int = 55        # насколько ярче фона должно быть пятно, чтобы считаться объектом

    # ── Цвета, HSV (H 0–179, S 0–255, V 0–255). Каждый диапазон — [[H1,S1,V1], [H2,S2,V2]] ──
    food_hsv: list = field(default_factory=lambda: [
        [[0, 80, 140], [179, 255, 255]],    # цветные светящиеся шары
        [[0, 0, 225], [179, 45, 255]],      # белые шары (яркое ядро)
    ])
    danger_hsv: list = field(default_factory=list)
    background_hsv: list = field(default_factory=list)
    generic_danger: bool = True
    generic_sat_min: int = 70
    generic_val_min: int = 130          # фон арены (V≈40) и тёмные сегменты тел (V≈100) — ниже порога

    # ── Размеры объектов (в уменьшенном кадре, px). Шар с ореолом: пятно 150–400, коробка до 30 ──
    food_min_area: int = 6
    food_max_area: int = 800
    food_max_size: int = 34             # и по большей стороне: длинные пятна — не еда
    danger_min_area: int = 1200         # опасное пятно: площадь ИЛИ...
    danger_min_length: int = 40         # ...длина по большей стороне ИЛИ...
    danger_min_aspect: float = 2.0      # ...вытянутость, если коробка не меньше...
    danger_aspect_min: int = 12         # ...этого размера. Круглые шары сюда не попадают
    danger_margin: int = 14             # запас вокруг чужого тела, px

    # ── Стена арены («Arena Edge»: красная светящаяся полоса с тёмно-красным «туманом»
    #    перед ней). Туман тусклый (V≈40–130) — ниже порогов еды и общей опасности,
    #    поэтому стена ищется отдельным детектором, а не через generic_danger. ──
    wall_enabled: bool = True
    wall_hsv: list = field(default_factory=lambda: [
        [[155, 55, 35], [179, 255, 255]],   # красное свечение и ядро стены...
        [[0, 55, 35], [8, 255, 255]],       # ...включая переход тона через ноль
    ])
    wall_min_area: int = 20000   # пятно стены: не меньше этой площади (реальная — ~97 тыс. px)...
    wall_min_length: int = 150   # ...и этой длины: полоса поперёк кадра; слипшиеся шарики/красные змейки — ≤96/≤3000 px
    wall_fill_ratio: float = 0.0  # заполненность bbox (0 — не проверять): у диагональной стены она всего ~0.31
    wall_margin: int = 30        # запас стены в поле опасности, px (больше, чем у тел: реакция раньше)
    wall_edge_area: int = 4000   # край карты ВСЕГДА красный: большое красное пятно у самой рамки
                                 # кадра — уже стена, даже если полоса ещё не через весь кадр
    moving_min_area: int = 350   # «большое и подвижное» — чужой червяк: минимальная площадь
                                 # движущегося относительно мира пятна (масштабируется с окном)

    # ── «Мозг» ──
    brain_engine: str = "lua"          # "lua" — основной движок (lupa), "python" — эталон
    lookahead: int = 300               # дальность лучей, px (уменьшенный кадр)
    food_range: int = 340              # откуда брать еду в расчёт, px
    food_sector_deg: float = 32.0
    momentum: float = 0.35
    danger_weight: float = 5.0
    hard_weight: float = 50.0
    critical_radius: int = 45
    clearance_distance: int = 140
    clearance_weight: float = 3.0
    flee_radius: int = 130
    boost_to_escape: bool = False      # буст для ухода от погони. По умолчанию ВЫКЛЮЧЕН:
                                       # змейка ведётся одним курсором, без нажатий (включите,
                                       # если в вашей игре буст реально спасает)
    boost_for_food: bool = False
    wander_after_sec: float = 6.0
    wander_turn_deg: float = 6.0

    # ── Цикл ──
    target_fps: float = 20.0
    hotkey_toggle: str = "f8"
    hotkey_debug: str = "f7"
    hotkey_quit: str = "f6"
    start_paused: bool = True
    debug: bool = False
    countdown_sec: int = 3
    config_version: int = 3            # версия схемы настроек; load() мигрирует старые файлы

    # ────────────────────────── загрузка / сохранение / проверка ──────────────────────────
    @classmethod
    def load(cls, path: str) -> "Config":
        cfg = cls()
        if not os.path.exists(path):
            return cfg
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as exc:
            print(f"[!] Не удалось прочитать {path}: {exc}. Используются настройки по умолчанию.")
            return cfg
        version = 1
        if isinstance(data, dict):
            try:
                version = int(data.get("config_version", 1) or 1)
            except Exception:
                version = 1
        names = {f.name for f in fields(cls)}
        present = set(data.keys()) if isinstance(data, dict) else set()
        for key, value in data.items():
            if key not in names:
                print(f"[!] Неизвестный параметр в конфиге пропущен: {key}")
                continue
            setattr(cfg, key, value)
        # Миграции старых конфигов: явные пользовательские значения не трогаем,
        # обновляем только то, что осталось со старыми значениями по умолчанию.
        if version < 2 and "boost_to_escape" not in present:
            cfg.boost_to_escape = False   # v2: руление без нажатий — буст выключен
        if version < 2 and cfg.boost_to_escape:
            cfg.boost_to_escape = False   # v2: даже заданный вручную буст глушим —
                                          # старый конфиг создавался, когда буст был нужен
        if version < 3:
            fresh = cls()                 # v3: автозрение + авто-кадр + актуальные зоны интерфейса
            old_ui = [
                [0.00, 0.00, 0.13, 0.10], [0.78, 0.03, 1.00, 0.45], [0.00, 0.78, 0.17, 1.00],
                [0.33, 0.85, 0.68, 1.00], [0.83, 0.70, 1.00, 1.00],
            ]
            if "auto_vision" not in present:
                cfg.auto_vision = True
            if "capture_size" not in present and cfg.capture_size in (0, 1200):
                cfg.capture_size = 0
            if "ui_exclusions" not in present or [[float(x) for x in r] for r in cfg.ui_exclusions] == old_ui:
                cfg.ui_exclusions = fresh.ui_exclusions
            if "auto_vision" not in present or "capture_size" not in present or "ui_exclusions" not in present:
                print("[i] Конфиг обновлён до v3: автозрение, авто-размер кадра, зоны интерфейса "
                      "(баннер, лидерборд, миникарта).")
        return cfg

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(asdict(self), f, indent=2, ensure_ascii=False)

    def validate(self) -> List[str]:
        """Возвращает список ошибок, из-за которых бот не сможет работать."""
        errors = []
        if self.steer_mode not in ("mouse", "keys"):
            errors.append("steer_mode должен быть 'mouse' или 'keys'")
        if self.mouse_driver not in ("hybrid", "absolute", "relative"):
            errors.append("mouse_driver должен быть 'hybrid', 'absolute' или 'relative'")
        if not (self.window_process == "" or re.fullmatch(r"[\w.\- ]+\.exe", self.window_process.strip())):
            errors.append("window_process должен быть именем exe-файла или пустой строкой")
        if self.brain_engine not in ("lua", "python"):
            errors.append("brain_engine должен быть 'lua' или 'python'")
        if self.process_scale <= 0 or self.process_scale > 1:
            errors.append("process_scale должен быть в пределах (0, 1]")
        if self.capture_size < 0 or (0 < self.capture_size < 100):
            errors.append("capture_size должен быть 0 (авто) или не меньше 100")
        if self.auto_bright_min < 0 or self.auto_bright_min > 255 or self.auto_bright_delta < 0:
            errors.append("auto_bright_min должен быть в [0, 255], auto_bright_delta >= 0")
        if self.cursor_max_delta <= 0:
            errors.append("cursor_max_delta должен быть > 0")
        if self.target_fps <= 0:
            errors.append("target_fps должен быть > 0")
        if not (0.0 <= self.mouse_easing < 1.0):
            errors.append("mouse_easing должен быть в [0, 1)")
        if self.turn_rate_deg <= 0 or self.turn_rate_deg > 1440:
            errors.append("turn_rate_deg должен быть в (0, 1440]")
        for key in (self.key_up, self.key_down, self.key_left, self.key_right):
            if not valid_key_name(key):
                errors.append(f"Неизвестная клавиша: {key!r}")
        for key in self.boost_keys:
            if key not in MOUSE_NAMES and not valid_key_name(key):
                errors.append(f"Неизвестная кнопка буста: {key!r}")
        for key in (self.hotkey_toggle, self.hotkey_debug, self.hotkey_quit):
            if not valid_key_name(key):
                errors.append(f"Неизвестная горячая клавиша: {key!r}")
        for name in ("food_hsv", "danger_hsv", "background_hsv", "wall_hsv"):
            for rng in getattr(self, name):
                if len(rng) != 2 or len(rng[0]) != 3 or len(rng[1]) != 3:
                    errors.append(f"{name}: диапазон должен выглядеть как [[H1,S1,V1],[H2,S2,V2]]")
        if min(self.wall_margin, self.wall_min_area, self.wall_min_length) < 0:
            errors.append("wall_margin / wall_min_area / wall_min_length должны быть >= 0")
        if self.wall_edge_area < 500:
            errors.append("wall_edge_area должен быть >= 500")
        if self.moving_min_area < 50:
            errors.append("moving_min_area должен быть >= 50")
        for rect in self.ui_exclusions:
            if len(rect) != 4 or not all(0.0 <= v <= 1.0 for v in rect) or rect[0] >= rect[2] or rect[1] >= rect[3]:
                errors.append("ui_exclusions: прямоугольник должен быть [x1, y1, x2, y2] в долях окна, x1 < x2, y1 < y2")
        return errors
