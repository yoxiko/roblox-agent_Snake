from __future__ import annotations

import math
import os
from typing import Tuple

import numpy as np

from .config import Config
from .brain import Brain, Decision


def _lupa_available() -> bool:
    try:
        import lupa
        from lupa import LuaRuntime
        return True
    except Exception:
        return False


HAS_LUPA = _lupa_available()


class LuaBrain(Brain):

    LUA_FIELDS = (
        "lookahead", "danger_margin", "critical_radius", "flee_radius",
        "food_sector_deg", "food_range", "momentum", "danger_weight", "hard_weight",
        "clearance_distance", "clearance_weight", "boost_to_escape", "boost_for_food",
        "wander_after_sec", "wander_turn_deg", "mouse_easing", "turn_rate_deg",
    )

    def __init__(self, cfg: Config, size: Tuple[int, int]) -> None:
        super().__init__(cfg, size)
        if not HAS_LUPA:
            raise RuntimeError("lupa не установлена: pip install lupa")
        from lupa import LuaRuntime
        lua_path = os.path.join(os.path.dirname(__file__), "brain.lua")
        with open(lua_path, "r", encoding="utf-8") as f:
            code = f.read()
        self.rt = LuaRuntime(unpack_returned_tuples=True)
        self.brain_mod = self.rt.execute(code)
        self._cfg_tbl = self.rt.table_from({name: getattr(self.cfg, name) for name in self.LUA_FIELDS})
        self._rays = self.brain_mod.init_rays(self._pack_rays())
        self._state = self.rt.table_from({
            "heading": -math.pi / 2,
            "target_smooth": -math.pi / 2,
            "wander_sign": 1.0,
            "last_food_time": 0.0,
        })

    def _pack_rays(self):
        rt = self.rt
        n_a, n_r, n_l = len(self.angles), len(self.radii), 3
        ix = np.ascontiguousarray(self.ray_ix.reshape(-1), dtype=np.uint16)
        iy = np.ascontiguousarray(self.ray_iy.reshape(-1), dtype=np.uint16)
        wp = self.width + 2 * self.pad
        assert ix.max() < wp and iy.max() < wp, "индекс луча не влезает в u16"
        d = self.rt.table_from({
            "n_angles": n_a,
            "n_radii": n_r,
            "ix": ix.tobytes(),
            "iy": iy.tobytes(),
            "angles": self.rt.table_from([float(v) for v in self.angles]),
            "weights": self.rt.table_from([float(v) for v in self.ray_weights[0, :, 0]]),
            "radii": self.rt.table_from([float(v) for v in self.radii]),
            "ray_norm": float(self.ray_norm),
            "n_critical": int(self.n_critical),
            "n_flee": int(self.n_flee),
            "sector": float(self.sector),
            "pad": int(self.pad),
            "cx": int(self.cx),
            "cy": int(self.cy),
            "width": int(self.width),
            "height": int(self.height),
            "width_padded": int(wp),
        })
        return d

    def decide(self, info, dt: float = 0.05, now: float = 0.0) -> Decision:
        padded = np.pad(info.field, self.pad)
        field_bytes = np.ascontiguousarray((padded * 255.0).round().clip(0, 255), dtype=np.uint8).tobytes()
        foods = self.rt.table()
        for i, (fx, fyy, area) in enumerate(info.foods, start=1):
            foods[i] = self.rt.table_from([float(fx), float(fyy), float(area)])
        res = self.brain_mod.step(self._rays, self._cfg_tbl, self._state, {
            "field": field_bytes,
            "foods": foods,
            "dt": float(dt),
            "time": float(now),
        })
        st = self.state
        st.heading = float(res["heading"])
        st.target_smooth = float(res["target_smooth"])
        return Decision(heading=st.heading,
                        target=float(res["target"]),
                        target_smooth=st.target_smooth,
                        boost=bool(res["boost"]),
                        food_gain=float(res["food_gain"]),
                        danger=float(res["danger"]),
                        food_visible=int(res["food_visible"]))


def make_brain(cfg: Config, size: Tuple[int, int]):
    if cfg.brain_engine == "lua" and HAS_LUPA:
        return LuaBrain(cfg, size), "lua"
    if cfg.brain_engine == "lua" and not HAS_LUPA:
        print("[i] lupa не установлена — мозг работает на Python (brain.py). "
              "Для Lua-движка: pip install lupa")
    return Brain(cfg, size), "python"
