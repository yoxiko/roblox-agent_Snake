"""Отладочная картинка (что видит бот) и калибровка цветов кликами по ней."""

from __future__ import annotations

import math
import os
from typing import Optional

import cv2
import numpy as np

from .config import Config
from .vision import FrameInfo, range_from_hsv, hsv_covered
from .brain import Decision

DISPLAY_SCALE = 2  # во сколько раз увеличивается окно отладки
DEBUG_WIN = "SnakeBot - what the bot sees (F7/ESC closes, click to calibrate)"


class VisionOverlayConfig:
    """Радиус круга «своя змейка» для отладочной картинки (ставится из Config)."""
    radius = 35


def draw_overlay(info: FrameInfo, decision: Optional[Decision], status: str) -> np.ndarray:
    img = info.small.copy()

    if info.ui is not None:
        # Интерфейс затемняется: видно, какие зоны бот игнорирует.
        ui_pixels = info.ui > 0
        img[ui_pixels] = (img[ui_pixels] * 0.3).astype(np.uint8)
    own_pixels = info.own
    img[own_pixels] = (img[own_pixels] * 0.6 + np.array([255, 160, 0], np.float32) * 0.4).astype(np.uint8)
    if info.wall is not None and info.wall.any():
        # Стена арены: фиолетовый оттенок поверх красного свечения.
        wall_pixels = info.wall > 0
        img[wall_pixels] = (img[wall_pixels] * 0.55 + np.array([180, 60, 255], np.float32) * 0.45).astype(np.uint8)
    field_tint = info.field > 0.02
    img[field_tint] = (img[field_tint] * 0.75 + np.array([0, 0, 160], np.float32) * 0.25).astype(np.uint8)
    danger_pixels = info.danger > 0
    img[danger_pixels] = (img[danger_pixels] * 0.35 + np.array([0, 0, 255], np.float32) * 0.65).astype(np.uint8)
    # Движущиеся существа (детектор «большое и подвижное») подкрашиваются жёлтым:
    # видно, какие красные пятна — живые червяки, а не статичные тела.
    moving = getattr(info, "moving", None)
    if moving is not None:
        moving_pixels = moving > 0
        img[moving_pixels] = (img[moving_pixels] * 0.55 + np.array([60, 235, 255], np.float32) * 0.45).astype(np.uint8)

    for fx, fy, area in info.foods:
        cv2.circle(img, (int(info.center[0] + fx), int(info.center[1] + fy)), 5, (0, 255, 0), 1)

    cx, cy = info.center
    exclusion = int(VisionOverlayConfig.radius)
    cv2.circle(img, (cx, cy), exclusion, (255, 255, 255), 1)
    # Найденная голова (якорь автозрения): жёлтый крест — куда бот «смотрит» как на себя.
    hx, hy = getattr(info, "head", (float(cx), float(cy)))
    cv2.drawMarker(img, (int(hx), int(hy)), (0, 255, 255), cv2.MARKER_CROSS, 14, 1)
    if decision is not None:
        for angle, color, thickness in ((decision.target, (255, 255, 0), 1), (decision.heading, (0, 255, 255), 2)):
            end = (int(cx + 70 * math.cos(angle)), int(cy + 70 * math.sin(angle)))
            cv2.arrowedLine(img, (cx, cy), end, color, thickness, tipLength=0.3)
    cv2.circle(img, (cx, cy), 3, (255, 255, 255), -1)

    # Подписи латиницей: шрифт OpenCV не умеет кириллицу.
    cv2.putText(img, status, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(img, status, (6, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
    return cv2.resize(img, None, fx=DISPLAY_SCALE, fy=DISPLAY_SCALE, interpolation=cv2.INTER_NEAREST)


class Calibrator:
    """Клики по окну отладки добавляют HSV-диапазон еды / опасности / фона в конфиг."""

    LABELS = {cv2.EVENT_LBUTTONDOWN: ("food_hsv", "еда"),
              cv2.EVENT_RBUTTONDOWN: ("danger_hsv", "опасность"),
              cv2.EVENT_MBUTTONDOWN: ("background_hsv", "фон")}

    def __init__(self, cfg: Config, cfg_path: str) -> None:
        self.cfg = cfg
        self.cfg_path = cfg_path
        self.info: Optional[FrameInfo] = None

    def on_mouse(self, event: int, x: int, y: int, _flags: int, _param) -> Optional[str]:
        if event not in self.LABELS or self.info is None:
            return None
        height, width = self.info.hsv.shape[:2]
        sx = min(width - 1, max(0, int(x / DISPLAY_SCALE)))
        sy = min(height - 1, max(0, int(y / DISPLAY_SCALE)))
        h, s, v = (int(c) for c in self.info.hsv[sy, sx])
        key, label = self.LABELS[event]
        if hsv_covered(h, s, v, getattr(self.cfg, key)):
            return f"[калибровка] {label}: цвет H={h} S={s} V={v} уже покрыт диапазонами"
        new_ranges = range_from_hsv(h, s, v)
        getattr(self.cfg, key).extend(new_ranges)
        try:
            self.cfg.save(self.cfg_path)
            where = os.path.abspath(self.cfg_path)
        except Exception as exc:
            return f"[калибровка] не удалось сохранить конфиг: {exc}"
        return (f"[калибровка] {label}: H={h} S={s} V={v} -> +{len(new_ranges)} диапазон(а). "
                f"Сохранено в {where}")
