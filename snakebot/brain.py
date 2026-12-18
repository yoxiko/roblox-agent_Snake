from __future__ import annotations

import math
from dataclasses import dataclass, field as dc_field
from typing import List, Tuple

import numpy as np

from .config import Config


@dataclass
class Decision:
    heading: float
    target: float
    target_smooth: float = 0.0
    boost: bool = False
    food_gain: float = 0.0
    danger: float = 0.0
    food_visible: int = 0


def wrap_angle(a):
    return (a + np.pi) % (2 * np.pi) - np.pi


@dataclass
class BrainState:
    heading: float = -math.pi / 2
    target_smooth: float = -math.pi / 2
    wander_sign: float = 1.0
    last_food_time: float = 0.0


class Brain:

    def __init__(self, cfg: Config, size: Tuple[int, int]) -> None:
        self.cfg = cfg
        self.state = BrainState()
        self._build_rays(size)

    def _build_rays(self, size: Tuple[int, int]) -> None:
        cfg = self.cfg
        width, height = size
        self.width, self.height = width, height
        self.cx, self.cy = width // 2, height // 2
        self.angles = np.deg2rad(np.arange(0.0, 360.0, 5.0))
        radii = np.arange(6.0, cfg.lookahead + 1.0, 3.0, dtype=np.float32)
        lane = cfg.danger_margin + 6.0
        offsets = np.array([-lane, 0.0, lane], np.float32)
        cos, sin = np.cos(self.angles)[:, None, None], np.sin(self.angles)[:, None, None]
        rr, oo = radii[None, :, None], offsets[None, None, :]
        xs = self.cx + rr * cos - oo * sin
        ys = self.cy + rr * sin + oo * cos
        self.pad = cfg.lookahead + int(lane) + 4
        self.ray_ix = np.clip(np.round(xs).astype(np.int32) + self.pad, 0, width + 2 * self.pad - 1)
        self.ray_iy = np.clip(np.round(ys).astype(np.int32) + self.pad, 0, height + 2 * self.pad - 1)
        self.radii = radii
        weights = np.clip(1.0 - radii / cfg.lookahead, 0.0, 1.0) ** 1.5 + 0.15
        self.ray_weights = weights[None, :, None]
        self.ray_norm = float(weights.sum() * len(offsets))
        self.n_critical = int(np.searchsorted(radii, cfg.critical_radius))
        self.n_flee = int(np.searchsorted(radii, cfg.flee_radius))
        self.sector = math.radians(cfg.food_sector_deg) / 2.0

    def _path_blocked(self, field: np.ndarray, fx: float, fy: float) -> bool:
        height, width = field.shape
        cx, cy = width // 2, height // 2
        t = np.linspace(0.08, 0.92, 10)
        xs = np.clip(np.round(cx + t * fx).astype(int), 0, width - 1)
        ys = np.clip(np.round(cy + t * fy).astype(int), 0, height - 1)
        return bool(field[ys, xs].max() > 0.3)

    def decide(self, info, dt: float = 0.05, now: float = 0.0) -> Decision:
        cfg = self.cfg
        st = self.state
        padded = np.pad(info.field, self.pad)
        samples = padded[self.ray_iy, self.ray_ix]
        cost = (samples * self.ray_weights).sum(axis=(1, 2)) / self.ray_norm

        near = samples[:, : max(1, self.n_critical), :] >= 0.5
        hard_amount = near.sum(axis=(1, 2)) / max(1, near.shape[1] * near.shape[2])

        blocked = samples >= 0.3
        first_hit = np.where(blocked.any(axis=1), blocked.argmax(axis=1), len(self.radii) - 1)
        free = self.radii[first_hit].min(axis=1) if first_hit.ndim > 1 else self.radii[first_hit]
        clearance = float(cfg.clearance_weight) * np.clip(
            1.0 - free / max(1.0, float(cfg.clearance_distance)), 0.0, 1.0) ** 2

        gain = np.zeros_like(self.angles)
        if info.foods:
            st.last_food_time = now
            for fx, fy, area in info.foods:
                dist = math.hypot(fx, fy)
                if dist < 4.0 or dist > cfg.food_range:
                    continue
                if self._path_blocked(info.field, fx, fy):
                    continue
                delta = wrap_angle(math.atan2(fy, fx) - self.angles)
                in_sector = np.abs(delta) <= self.sector
                if not in_sector.any():
                    continue
                gain[in_sector] += (area ** 0.75) / (dist + 40.0) * np.cos(delta[in_sector]) ** 2

        score = (gain
                 - cfg.danger_weight * cost
                 - cfg.hard_weight * hard_amount
                 - clearance
                 + cfg.momentum * np.cos(wrap_angle(self.angles - st.heading)))
        target = float(self.angles[int(np.argmax(score))])

        if now - st.last_food_time > cfg.wander_after_sec:
            near = np.abs(wrap_angle(self.angles - st.heading)) <= math.pi / 2
            w_idx = int(np.argmax(np.where(near, score, -1e30)))
            st.wander_sign = 1.0 if wrap_angle(float(self.angles[w_idx]) - st.heading) >= 0 else -1.0
            target = st.heading + math.radians(cfg.wander_turn_deg) * st.wander_sign
            if hard_amount[w_idx] > 0.5:
                target = float(self.angles[w_idx])

        alpha = 1.0 - cfg.mouse_easing
        st.target_smooth = float(st.target_smooth + wrap_angle(target - st.target_smooth) * alpha)

        max_turn = math.radians(cfg.turn_rate_deg) * max(dt, 1e-3)
        diff = float(np.clip(wrap_angle(st.target_smooth - st.heading), -max_turn, max_turn))
        st.heading = float(wrap_angle(st.heading + diff))

        boost = False
        if cfg.boost_to_escape:
            rear = np.abs(wrap_angle(self.angles - st.heading - math.pi)) <= math.pi / 2
            rear_hit = bool((samples[rear, : max(1, self.n_flee), :] >= 0.5).any())
            ahead = np.abs(wrap_angle(self.angles - st.heading)) <= math.pi / 6
            ahead_hit = bool((hard_amount[ahead] >= 0.5).any())
            boost = rear_hit and not ahead_hit

        ahead = float(hard_amount[int(np.argmax(score))])
        return Decision(heading=st.heading, target=target, target_smooth=st.target_smooth,
                       boost=boost, food_gain=float(gain.max()),
                       danger=ahead, food_visible=len(info.foods))
