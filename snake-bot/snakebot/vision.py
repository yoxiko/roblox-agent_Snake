"""«Зрение»: превращает кадр экрана в список еды, маску своей змейки и поле опасности.

Два режима:
  * auto_vision = true (по умолчанию) — полностью автоматический. Червь всегда
    в центре окна, поэтому всё калибруется по каждому кадру: порог «светится»
    берётся от яркости фона, цвета СВОЕЙ змейки — из кольца вокруг головы
    (якорь — белые «глаза» рядом с центром), а размеры еды/угроз масштабируются
    под размер окна. Ничего не нужно настраивать руками.
  * auto_vision = false — прежний режим с ручными HSV-диапазонами (food_hsv и
    прочие), полезен для калибровки кликами в окне отладки.

Общая логика:
  * еда — маленькие круглые светящиеся пятна;
  * своя змейка — связное пятно своих цветов вокруг головы в центре кадра
    (в auto-режиме), и её хвост больше НЕ попадает в «опасность» — именно это
    было главной причиной «опасность 1.00» и отказов собирать сферы;
  * опасность — крупные / длинные / вытянутые яркие пятна: чужие тела и свечение;
  * интерфейс (ui_exclusions) вырезается до всех проверок цвета;
  * стена арены — отдельный детектор большой красной полосы.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import cv2
import numpy as np

from .config import Config


@dataclass
class FrameInfo:
    small: np.ndarray            # уменьшенный кадр (BGR)
    hsv: np.ndarray              # тот же кадр в HSV
    foods: List[Tuple[float, float, float]]  # (x, y, площадь) относительно центра кадра
    food_mask: np.ndarray        # маска еды (0/255)
    own: np.ndarray              # маска своей змейки (bool)
    danger: np.ndarray           # маска опасности без запаса (0/255)
    field: np.ndarray            # «поле опасности» float32 0..1 с запасом и размытием
    center: Tuple[int, int]      # (cx, cy) в координатах уменьшенного кадра
    ui: Optional[np.ndarray] = None  # маска интерфейса (0/255), если кадр снят с экрана
    wall: Optional[np.ndarray] = None  # маска стены арены (bool), None — если детектор выключен
    head: Tuple[float, float] = (0.0, 0.0)  # якорь головы (глаза) в координатах кадра
    moving: Optional[np.ndarray] = None  # «большое и подвижное» — живые существа, 0/255


def mask_ranges(hsv: np.ndarray, ranges: Sequence) -> np.ndarray:
    """Маска пикселей, попадающих хотя бы в один HSV-диапазон."""
    mask = np.zeros(hsv.shape[:2], np.uint8)
    for low, high in ranges:
        mask |= cv2.inRange(hsv, np.array(low, np.uint8), np.array(high, np.uint8))
    return mask


def range_from_hsv(h: int, s: int, v: int, tol_h: int = 10, tol_s: int = 45, tol_v: int = 50) -> list:
    """Строит HSV-диапазон вокруг взятого образца (с учётом перехода тона через 0)."""
    low_s, high_s = max(0, s - tol_s), min(255, s + tol_s)
    low_v, high_v = max(0, v - tol_v), min(255, v + tol_v)
    low_h, high_h = h - tol_h, h + tol_h
    out = []
    if low_h < 0:
        out.append([[0, low_s, low_v], [high_h, high_s, high_v]])
        out.append([[180 + low_h, low_s, low_v], [179, high_s, high_v]])
    elif high_h > 179:
        out.append([[low_h, low_s, low_v], [179, high_s, high_v]])
        out.append([[0, low_s, low_v], [high_h - 180, high_s, high_v]])
    else:
        out.append([[low_h, low_s, low_v], [high_h, high_s, high_v]])
    return out


def hsv_covered(h: int, s: int, v: int, ranges: Sequence) -> bool:
    for low, high in ranges:
        low_ok = low[0] <= h <= high[0]
        if low_ok and low[1] <= s <= high[1] and low[2] <= v <= high[2]:
            return True
    return False


def _hue_diff(h_channel: np.ndarray, hue0: int) -> np.ndarray:
    """Круговая разница тона (0..90): 179 и 1 — это почти один цвет."""
    d = np.abs(h_channel.astype(np.int32) - int(hue0))
    return np.minimum(d, 180 - d)


def _dominant_color(pixels: np.ndarray) -> Tuple[int, int, int]:
    """Доминирующий цвет кучки пикселей: квантование H/S/V и самая полная корзина.

    В отличие от медианы, не «размазывается» между телом и фоном, если в диск
    вокруг головы попали и те, и другие. Индекс составляется по степеням 256,
    чтобы квантованные S и V не переполняли разряды тона."""
    hb = (pixels[:, 0].astype(np.int32) // 6) * 6 + 3      # 0..177
    sb = (pixels[:, 1].astype(np.int32) // 32) * 32 + 16   # 16..240
    vb = (pixels[:, 2].astype(np.int32) // 32) * 32 + 16   # 16..240
    idx = (hb * 256 + sb) * 256 + vb
    best = int(np.argmax(np.bincount(idx)))
    return (best // (256 * 256), best // 256 % 256, best % 256)


def find_own_snake(hsv: np.ndarray, bright: np.ndarray, head_core: np.ndarray,
                   cfg: Config) -> np.ndarray:
    """[Ручной режим] Своя змейка — связное пятно цвета головы, содержащее ядро в центре кадра.

    Она не еда и не препятствие, поэтому убираем её целиком, пока пятна не измерены:
    иначе хвост «склеивается» с шариками и путает классификацию. Цвет головы берём из ядра,
    чтобы чужая змейка, коснувшись хвоста, не «прилипла» к своей и не исчезла.
    """
    height, width = hsv.shape[:2]
    own_mask = np.zeros((height, width), bool)
    core_pixels = hsv[head_core]
    bright_core = core_pixels[core_pixels[..., 2] >= cfg.generic_val_min]
    if len(bright_core) >= 4:
        hue0 = int(np.argmax(np.bincount(bright_core[:, 0].astype(np.int32), minlength=180)))
        sat_med = int(np.median(bright_core[:, 1]))
        val_med = int(np.median(bright_core[:, 2]))
        own_color = ((_hue_diff(hsv[..., 0], hue0) <= cfg.own_hue_tolerance)
                     & (hsv[..., 1] >= max(0, sat_med - 80))
                     & (hsv[..., 2] >= max(0, val_med - 110)))
        count, labels = cv2.connectedComponents(((bright > 0) & own_color).astype(np.uint8), connectivity=8)
        own_lut = np.zeros(count, dtype=bool)
        own_lut[np.unique(labels[head_core])] = True
        own_lut[0] = False
        # Небольшой запас: сглаженные края тела чуть темнее и не проходят проверку цвета.
        own_mask = cv2.dilate(own_lut[labels].astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
    own_mask |= head_core
    return own_mask


class Vision:
    """Превращает кадр экрана в список еды и карту опасности."""

    def __init__(self, cfg: Config) -> None:
        self.cfg = cfg
        self._prev_gray: Optional[np.ndarray] = None   # прошлый кадр для детектора движения

    # ─────────────────────────────── вход ───────────────────────────────
    def analyze(self, frame: np.ndarray, ui_mask: Optional[np.ndarray] = None) -> FrameInfo:
        cfg = self.cfg
        if cfg.process_scale != 1:
            small = cv2.resize(frame, None, fx=cfg.process_scale, fy=cfg.process_scale,
                               interpolation=cv2.INTER_AREA)
        else:
            small = frame
        hsv = cv2.cvtColor(small, cv2.COLOR_BGR2HSV)
        if ui_mask is not None:
            # Интерфейс — не еда и не опасность: перекрашиваем его в чёрный до всех проверок цвета.
            if hsv.shape[:2] != ui_mask.shape[:2]:
                ui_mask = cv2.resize(ui_mask, (hsv.shape[1], hsv.shape[0]), interpolation=cv2.INTER_NEAREST)
            hsv = hsv.copy()
            hsv[ui_mask > 0] = 0  # перекраска в чёрный (H,S,V)=(0,0,0)
        if cfg.auto_vision:
            return self._analyze_auto(hsv, small, ui_mask)
        return self._analyze_manual(hsv, small, ui_mask)

    # ─────────────────────── AUTO: всё калибруется само ───────────────────────
    def _analyze_auto(self, hsv: np.ndarray, small: np.ndarray, ui_mask: Optional[np.ndarray]) -> FrameInfo:
        cfg = self.cfg
        height, width = hsv.shape[:2]
        cx, cy = width // 2, height // 2
        k = (height / 600.0) ** 2      # масштаб площадей (600 px — базовый кадр старых настроек)
        ls = height / 600.0            # линейный масштаб (длины/расстояния)
        sat, val = hsv[..., 1], hsv[..., 2]

        # 0. Порог «светится» — от яркости фона: тёмные соты и тусклое свечение мимо,
        #    а шары, глаза, чужие тела и их ореолы — всегда ярче фона на десятки единиц.
        #    Серую мелочь (искры фона, шум видео) отсекаем условием на насыщенность:
        #    настоящее свечение — цветное (S >= 90) или совсем белое (V >= 220).
        bg_v = int(np.median(val))
        thr = max(int(cfg.auto_bright_min), bg_v + int(cfg.auto_bright_delta))
        bright = ((val >= thr) & ((sat >= 90) | (val >= 220))).astype(np.uint8) * 255

        # 1. Своя змейка: голова всегда около центра окна. Её цвета и маска — из кадра.
        own_mask, head = self._find_own_auto(hsv, bright, cx, cy, ls)

        # 2. Стена арены (красная полоса) — отдельный детектор, пороги масштабируются.
        foreign = np.where(own_mask, 0, 255).astype(np.uint8)
        wall_mask = self._classify_wall(hsv, foreign, k, ls) if cfg.wall_enabled else None

        # 3. Еда: маленькие круглые пятна не на своём теле и не в стене.
        food_source = (bright & ~own_mask).astype(np.uint8) * 255
        if wall_mask is not None:
            food_source = food_source & cv2.bitwise_not(wall_mask)
        food_mask, foods = self._classify_food_auto(food_source, sat, cx, cy, k, ls)
        if wall_mask is not None:
            # Пятно на границе стены могло уцелеть: добиваем по полосе вокруг стены.
            band = cv2.dilate(wall_mask, np.ones((7, 7), np.uint8)) > 0
            food_mask[band] = 0
            foods = [(fx, fy, area) for fx, fy, area in foods
                     if not band[min(height - 1, max(0, int(round(cy + fy)))),
                                 min(width - 1, max(0, int(round(cx + fx))))]]

        # 4. Опасность: всё яркое, кроме своего тела и еды; у чужого имени/полос нет шансов
        #    стать «едой» — короткие текстовые пятна отсеиваются формой ещё на шаге 3.
        danger_source = (bright & ~own_mask).astype(np.uint8) * 255
        danger_source[food_mask > 0] = 0
        danger_final = self._classify_danger_auto(danger_source, cx, cy, k, ls, food_mask)
        if wall_mask is not None:
            danger_final = cv2.bitwise_or(danger_final, wall_mask)

        # 5. «Большое и подвижное» — всегда чужой червяк: то, что поехало относительно
        #    мира (после компенсации панорамы камеры), опасно даже если тусклое.
        moving_big = self._moving_objects(small, ui_mask, own_mask, k)
        if moving_big is not None:
            danger_final = cv2.bitwise_or(danger_final, moving_big)
            food_mask[moving_big > 0] = 0
            foods = [(fx, fy, area) for fx, fy, area in foods
                     if not moving_big[min(height - 1, max(0, int(round(cy + fy)))),
                                       min(width - 1, max(0, int(round(cx + fx))))]]

        field = self._build_field(danger_final, wall_mask, ls)
        return FrameInfo(small=small, hsv=hsv, foods=foods, food_mask=food_mask, own=own_mask,
                         danger=danger_final, field=field, center=(cx, cy), ui=ui_mask,
                         wall=wall_mask, head=head, moving=moving_big)

    def _moving_objects(self, small: np.ndarray, ui_mask: Optional[np.ndarray],
                        own_mask: np.ndarray, k: float) -> Optional[np.ndarray]:
        """Маска «большого и подвижного»: кто двигался ОТНОСИТЕЛЬНО мира.

        Камера следует за червём (он всегда в центре), поэтому весь кадр «едет»
        каждый такт. Сначала оцениваем сдвиг камеры фазовой корреляцией и
        выравниваем предыдущий кадр; после выравнивания фон и шары совпадают,
        а живые существа — нет. Крупные движущиеся пятна = чужие червяки.
        """
        gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
        height, width = gray.shape
        if ui_mask is not None:
            gray = gray.copy()
            gray[ui_mask > 0] = 0
        prev = self._prev_gray
        self._prev_gray = gray
        if prev is None or prev.shape != gray.shape:
            return None
        try:
            (dx, dy), _resp = cv2.phaseCorrelate(prev.astype(np.float32), gray.astype(np.float32))
        except cv2.error:
            return None
        if not (math.isfinite(dx) and math.isfinite(dy)):
            return None
        dx_i, dy_i = int(round(dx)), int(round(dy))
        if dx_i == 0 and dy_i == 0:
            aligned = prev
        else:
            # phaseCorrelate возвращает фактическое смещение содержимого cur
            # относительно prev; выравниваем prev тем же сдвигом (проверено на тесте).
            m = np.float32([[1.0, 0.0, dx_i], [0.0, 1.0, dy_i]])
            aligned = cv2.warpAffine(prev, m, (width, height), flags=cv2.INTER_LINEAR, borderValue=0)
        diff = cv2.absdiff(gray, aligned)
        moved = (diff >= 20).astype(np.uint8) * 255
        # Кайма кадра после варпа недействительна (там подставлена заливка границ) —
        # без этого панорама камеры рисует «движение» полосой вдоль рамки.
        band = max(abs(dx_i), abs(dy_i)) + 2
        moved[:band, :] = 0
        moved[height - band:, :] = 0
        moved[:, :band] = 0
        moved[:, width - band:] = 0
        moved = cv2.morphologyEx(moved, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
        # Своё тело и голова: змейка всегда в центре кадра, её движение — не угроза.
        # Дилатация гасит «призрачный след»: даже после выравнивания панорамы тело
        # сместилось вперёд относительно мира, и старые позиции остаются на дифе.
        if own_mask is not None:
            own_wide = cv2.dilate(own_mask.astype(np.uint8), np.ones((13, 13), np.uint8)) > 0
            moved[own_wide] = 0
        yy, xx = np.ogrid[:height, :width]
        moved[((xx - width // 2) ** 2 + (yy - height // 2) ** 2) <= (0.10 * height) ** 2] = 0
        if ui_mask is not None:
            moved[ui_mask > 0] = 0
        if int((moved > 0).sum()) > 0.35 * height * width:
            return None   # смена сцены (смерть/респаун/меню): «поехал» весь кадр — не угроза
        moving_big = np.zeros_like(moved)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(moved, connectivity=8)
        min_area = self.cfg.moving_min_area * k
        for i in range(1, count):
            if int(stats[i, cv2.CC_STAT_AREA]) >= min_area:
                moving_big[labels == i] = 255
        return moving_big if moving_big.any() else None

    def _find_own_auto(self, hsv: np.ndarray, bright: np.ndarray,
                       cx: int, cy: int, ls: float) -> Tuple[np.ndarray, Tuple[float, float]]:
        """Своя змейка целиком из кадра, без ручных цветов.

        Якорь головы — белые «глаза» рядом с центром (у каждого червя они есть);
        цвета тела — из кольца вокруг якоря; маска — связные пятна этих цветов,
        доросшие до головы. Хвост, детали фона и чужие червяки под эти цвета
        не попадают, поэтому свой хвост больше не числится «опасностью».
        """
        height, width = hsv.shape[:2]
        yy, xx = np.ogrid[:height, :width]
        s, v = hsv[..., 1], hsv[..., 2]
        eye_white = (s <= 70) & (v >= 235)          # белые глаза (и близкое к белому)

        # 1. Якорь головы: компактные белые пятна возле центра.
        head_x, head_y = float(cx), float(cy)
        r_eye = 0.08 * height
        near_center = ((xx - cx) ** 2 + (yy - cy) ** 2) <= r_eye * r_eye
        eye_mask = ((near_center & eye_white).astype(np.uint8)) * 255
        count, _labels, stats, cents = cv2.connectedComponentsWithStats(eye_mask, connectivity=8)
        picks = []
        eye_min, eye_max = 3.0, 150.0 * ls * ls
        for i in range(1, count):
            area = float(stats[i, cv2.CC_STAT_AREA])
            longest = max(int(stats[i, cv2.CC_STAT_WIDTH]), int(stats[i, cv2.CC_STAT_HEIGHT]))
            if eye_min <= area <= eye_max and longest <= 0.035 * height:
                picks.append((area, float(cents[i][0]), float(cents[i][1])))
        if picks:
            picks.sort(key=lambda p: -p[0])
            top = picks[:2]   # у головы два глаза; один виден — берём его
            head_x = float(np.mean([p[1] for p in top]))
            head_y = float(np.mean([p[2] for p in top]))

        # 2. Цвета своего тела: малый диск вокруг якоря (голова всегда лежит на теле,
        #    и в нём минимум фона). Без белого (глаза/шары), без серо-чёрных границ
        #    сот (мало насыщенности и яркости) и без пикселей, неотличимых от фона.
        d2 = (xx - head_x) ** 2 + (yy - head_y) ** 2
        disk_r = 0.03 * height
        bg_h = int(np.median(hsv[..., 0]))
        bg_s = int(np.median(s))
        bg_v = int(np.median(v))
        strong = (s >= 60) | (v >= 120)          # не чёрные границы сот
        differs = ((_hue_diff(hsv[..., 0], bg_h) > 10)
                   | (np.abs(s.astype(np.int32) - bg_s) > 25)
                   | (np.abs(v.astype(np.int32) - bg_v) > 25))
        samples = hsv[(d2 <= disk_r * disk_r) & ~eye_white & strong & differs]
        own_mask = np.zeros((height, width), bool)
        if len(samples) >= 10:
            med_v = float(np.median(samples[:, 2]))
            clusters = []
            for lo, hi in ((-1, med_v), (med_v, 256)):   # тёмное тело и яркие полосы
                part = samples[(samples[:, 2] > lo) & (samples[:, 2] <= hi)]
                if len(part) >= 5:
                    clusters.append(_dominant_color(part))
            match = np.zeros((height, width), bool)
            for h0, s0, v0 in clusters:
                if _hue_diff(np.array([[h0]], np.uint8), bg_h)[0, 0] <= 8 \
                        and abs(s0 - bg_s) <= 25 and abs(v0 - bg_v) <= 25:
                    continue   # цвет неотличим от фона — это не тело
                match |= ((_hue_diff(hsv[..., 0], h0) <= 14)
                          & (np.abs(s.astype(np.int32) - s0) <= 75)
                          & (np.abs(v.astype(np.int32) - v0) <= 65))
            if match.any():
                comp_count, comp_labels = cv2.connectedComponents(match.astype(np.uint8), connectivity=8)
                seed_r = 0.045 * height
                seed = d2 <= seed_r * seed_r
                lut = np.zeros(comp_count, bool)
                lut[np.unique(comp_labels[seed])] = True
                lut[0] = False
                own_mask = lut[comp_labels]
        # Защита от ошибки калибровки: маска не имеет права съесть полкадра.
        if int(own_mask.sum()) > 0.35 * height * width:
            own_mask = np.zeros((height, width), bool)
        # Голова — всегда своя: диск вокруг якоря (даже если цвета не сошлись).
        head_r = max(6.0, 0.04 * height)
        own_mask |= d2 <= head_r * head_r
        own_mask = cv2.dilate(own_mask.astype(np.uint8), np.ones((5, 5), np.uint8)) > 0
        return own_mask, (head_x, head_y)

    def _classify_food_auto(self, source: np.ndarray, sat: np.ndarray, cx: int, cy: int,
                            k: float, ls: float) -> Tuple[np.ndarray, List[Tuple[float, float, float]]]:
        """Круглое и небольшое — еда.

        Форма и насыщенность отделяют шары от мусора:
          * цветное пятно (S >= 120) может быть слегка вытянутым — это цепочка
            из 2-3 шаров, её есть и нужно;
          * серое вытянутое пятно (S <= 60, аспект >= 1.8) — надпись с именем
            чужого червя; она не еда, иначе бот летел «в ужин» к чужому телу.
        """
        cfg = self.cfg
        height, width = source.shape
        food_mask = np.zeros((height, width), np.uint8)
        foods: List[Tuple[float, float, float]] = []
        count, labels, stats, cents = cv2.connectedComponentsWithStats(source, connectivity=8)
        min_area = max(4.0, cfg.food_min_area * k)
        max_area = cfg.food_max_area * k
        max_size = cfg.food_max_size * ls
        for i in range(1, count):
            area = float(stats[i, cv2.CC_STAT_AREA])
            if area < min_area:
                continue
            w = float(stats[i, cv2.CC_STAT_WIDTH])
            h = float(stats[i, cv2.CC_STAT_HEIGHT])
            longest = max(w, h)
            aspect = longest / max(1.0, min(w, h))
            fill = area / max(1.0, w * h)
            s_med = float(np.median(sat[labels == i]))
            if s_med <= 60 and aspect >= 1.8:
                continue   # серое и вытянутое — текст, не шар
            if s_med >= 120:
                ok_shape = aspect <= 3.2 and fill >= 0.40   # цветная цепочка шаров
            else:
                ok_shape = aspect <= 2.2 and fill >= 0.45   # одиночный шар / белое ядро
            if area <= max_area and longest <= max_size and ok_shape:
                food_mask[labels == i] = 255
                foods.append((float(cents[i][0] - cx), float(cents[i][1] - cy), area))
        return food_mask, foods

    def _classify_danger_auto(self, source: np.ndarray, cx: int, cy: int, k: float, ls: float,
                              food_mask: np.ndarray) -> np.ndarray:
        """Чужие тела: большое пятно, длинное, вытянутое или касающееся зоны у головы."""
        cfg = self.cfg
        height, width = source.shape
        yy, xx = np.ogrid[:height, :width]
        danger = np.zeros((height, width), np.uint8)
        count, labels, stats, _ = cv2.connectedComponentsWithStats(source, connectivity=8)
        near_r = 0.06 * height
        near = ((xx - cx) ** 2 + (yy - cy) ** 2) <= near_r * near_r
        near_ids = set(np.unique(labels[near & (food_mask == 0)]).tolist()) - {0}
        for i in range(1, count):
            area = float(stats[i, cv2.CC_STAT_AREA])
            w = float(stats[i, cv2.CC_STAT_WIDTH])
            h = float(stats[i, cv2.CC_STAT_HEIGHT])
            aspect = max(w, h) / max(1.0, min(w, h))
            # Вытянутое и ДОСТАТОЧНО массивное — тело червя (в т.ч. тонкий кончик
            # хвоста). Мелкие слипания шаров (цепочки) под правило не попадают:
            # это еда, а не угроза.
            elongated = (area >= 500.0 * k and max(w, h) >= cfg.danger_aspect_min * ls
                         and aspect >= cfg.danger_min_aspect)
            if (i in near_ids or area >= cfg.danger_min_area * k
                    or max(w, h) >= cfg.danger_min_length * ls or elongated):
                danger[labels == i] = 255
        # Голова и еда — не опасность; тело, вошедшее в зону головы, остаётся.
        head_r = max(5.0, 0.03 * height)
        danger[((xx - cx) ** 2 + (yy - cy) ** 2) <= head_r * head_r] = 0
        danger[food_mask > 0] = 0
        return danger

    # ─────────────────────────── общие части ───────────────────────────
    def _classify_wall(self, hsv: np.ndarray, foreign: np.ndarray,
                       k: float = 1.0, ls: float = 1.0) -> np.ndarray:
        """Стена арены: длинная сплошная красная полоса (туман + ядро).

        Три признака вместе отличают её от красных шариков еды и миникарты:
          1) большая площадь (wall_min_area) И длина (wall_min_length);
          2) заполненность bounding box (wall_fill_ratio);
          3) морфологическое закрытие 11×11 склеивает мелкие разрывы свечения.
        Пороги умножаются на масштаб кадра, поэтому детектор работает при любом окне.
        Край карты в этой игре ВСЕГДА красный, поэтому красное пятно, дошедшее до самой
        рамки кадра (червь у центра — край близко), считается стеной уже от
        wall_edge_area: ждать, пока полоса протянется через весь кадр, нельзя.
        """
        cfg = self.cfg
        wall_raw = mask_ranges(hsv, cfg.wall_hsv) & foreign
        closed = cv2.morphologyEx(wall_raw, cv2.MORPH_CLOSE,
                                  cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
        wall = np.zeros(hsv.shape[:2], np.uint8)
        img_h, img_w = hsv.shape[:2]
        count, labels, stats, _ = cv2.connectedComponentsWithStats(closed, connectivity=8)
        for i in range(1, count):
            area = int(stats[i, cv2.CC_STAT_AREA])
            w = int(stats[i, cv2.CC_STAT_WIDTH])
            h = int(stats[i, cv2.CC_STAT_HEIGHT])
            x = int(stats[i, cv2.CC_STAT_LEFT])
            y = int(stats[i, cv2.CC_STAT_TOP])
            longest = max(w, h)
            fill = area / float(w * h)
            touches_border = x <= 1 or y <= 1 or x + w >= img_w - 1 or y + h >= img_h - 1
            if touches_border and area >= cfg.wall_edge_area * k:
                wall[labels == i] = 255
                continue
            if area < cfg.wall_min_area * k or longest < cfg.wall_min_length * ls:
                continue
            if cfg.wall_fill_ratio <= 0 or fill >= cfg.wall_fill_ratio:
                wall[labels == i] = 255
        return wall

    def _build_field(self, danger_final: np.ndarray,
                     wall_mask: Optional[np.ndarray], ls: float = 1.0) -> np.ndarray:
        """Поле опасности: запас вокруг тел + мягкое размытие; стена — шире и жёстче."""
        cfg = self.cfg
        margin = max(1, int(round(cfg.danger_margin * ls)))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * margin + 1, 2 * margin + 1))
        padded = cv2.dilate(danger_final, kernel)
        field = cv2.GaussianBlur(padded.astype(np.float32) / 255.0, (0, 0), max(1.0, margin / 2.0))
        if wall_mask is not None:
            wall_margin = max(margin, int(round(cfg.wall_margin * ls)))
            wkernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * wall_margin + 1, 2 * wall_margin + 1))
            wpadded = cv2.dilate(wall_mask, wkernel).astype(np.float32) / 255.0
            field = np.maximum(field, wpadded)
        return field

    # ─────────────────────── MANUAL: ручные HSV-диапазоны ───────────────────────
    def _analyze_manual(self, hsv: np.ndarray, small: np.ndarray,
                        ui_mask: Optional[np.ndarray]) -> FrameInfo:
        cfg = self.cfg
        height, width = hsv.shape[:2]
        cx, cy = width // 2, height // 2

        yy, xx = np.ogrid[:height, :width]
        radius = cfg.player_exclusion_radius * cfg.process_scale
        dist2 = (xx - cx) ** 2 + (yy - cy) ** 2
        head_disk = dist2 <= radius * radius
        head_core = dist2 <= (0.35 * radius) ** 2

        # 0. Все яркие пиксели: еда, универсальная опасность, заданные цвета опасности.
        food_raw = mask_ranges(hsv, cfg.food_hsv)
        danger_explicit = mask_ranges(hsv, cfg.danger_hsv)
        generic = np.zeros((height, width), np.uint8)
        if cfg.generic_danger:
            background = mask_ranges(hsv, cfg.background_hsv)
            sat, val = hsv[..., 1], hsv[..., 2]
            generic = ((sat >= cfg.generic_sat_min) & (val >= cfg.generic_val_min) & (background == 0))
            generic = generic.astype(np.uint8) * 255
        bright = cv2.bitwise_or(cv2.bitwise_or(food_raw, generic), danger_explicit)

        own_mask = find_own_snake(hsv, bright, head_core, cfg)
        foreign = np.where(own_mask, 0, 255).astype(np.uint8)

        wall_mask = self._classify_wall(hsv, foreign) if cfg.wall_enabled else None

        food_source = food_raw & foreign
        if wall_mask is not None:
            food_source = food_source & cv2.bitwise_not(wall_mask)
        food_mask, big_food_like, foods = self._classify_food(food_source, cx, cy)
        if wall_mask is not None:
            band = cv2.dilate(wall_mask, np.ones((7, 7), np.uint8)) > 0
            food_mask[band] = 0
            foods = [(fx, fy, area) for fx, fy, area in foods
                     if not band[min(height - 1, max(0, int(round(cy + fy)))),
                                 min(width - 1, max(0, int(round(cx + fx))))]]
        danger_final = self._classify_danger(generic, danger_explicit, big_food_like, foreign,
                                             head_disk, head_core, food_mask)
        if wall_mask is not None:
            danger_final = cv2.bitwise_or(danger_final, wall_mask)

        field = self._build_field(danger_final, wall_mask)
        return FrameInfo(small=small, hsv=hsv, foods=foods, food_mask=food_mask, own=own_mask,
                         danger=danger_final, field=field, center=(cx, cy), ui=ui_mask,
                         wall=wall_mask, head=(float(cx), float(cy)))

    def _classify_food(self, food_raw: np.ndarray, cx: int, cy: int):
        """[Ручной режим] Круглое и небольшое — еда; крупное или длинное — тело/слияние."""
        cfg = self.cfg
        height, width = food_raw.shape
        food_mask = np.zeros((height, width), np.uint8)
        big_food_like = np.zeros((height, width), np.uint8)
        foods: List[Tuple[float, float, float]] = []
        count, labels, stats, cents = cv2.connectedComponentsWithStats(food_raw, connectivity=8)
        for i in range(1, count):
            area = int(stats[i, cv2.CC_STAT_AREA])
            if area < cfg.food_min_area:
                continue
            box = max(int(stats[i, cv2.CC_STAT_WIDTH]), int(stats[i, cv2.CC_STAT_HEIGHT]))
            if area <= cfg.food_max_area and box <= cfg.food_max_size:
                food_mask[labels == i] = 255
                foods.append((float(cents[i][0] - cx), float(cents[i][1] - cy), float(area)))
            else:
                big_food_like[labels == i] = 255
        return food_mask, big_food_like, foods

    def _classify_danger(self, generic, danger_explicit, big_food_like, foreign,
                         head_disk, head_core, food_mask) -> np.ndarray:
        """[Ручной режим] Круглые пятна отбрасываем; тело рядом с головой не теряем."""
        cfg = self.cfg
        danger = cv2.bitwise_or(cv2.bitwise_or(generic, danger_explicit), big_food_like) & foreign
        height, width = danger.shape
        count, labels, stats, _ = cv2.connectedComponentsWithStats(danger, connectivity=8)
        near_head = set(np.unique(labels[head_disk & (food_mask == 0)]).tolist()) - {0}
        danger_final = np.zeros((height, width), np.uint8)
        for i in range(1, count):
            w = int(stats[i, cv2.CC_STAT_WIDTH])
            h = int(stats[i, cv2.CC_STAT_HEIGHT])
            area = int(stats[i, cv2.CC_STAT_AREA])
            aspect = max(w, h) / max(1, min(w, h))
            elongated = max(w, h) >= cfg.danger_aspect_min and aspect >= cfg.danger_min_aspect
            if (i in near_head or area >= cfg.danger_min_area
                    or max(w, h) >= cfg.danger_min_length or elongated):
                danger_final[labels == i] = 255
        danger_final[head_core] = 0
        danger_final[food_mask > 0] = 0
        return danger_final
