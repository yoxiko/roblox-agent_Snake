from __future__ import annotations

import argparse
import os
import sys
from typing import Optional, Sequence

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from snakebot.config import Config, DEFAULT_CONFIG_FILE
from snakebot.selftest import run_selftest


def main(argv: Optional[Sequence[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description="Макрос-бот для Roblox-игры «Snake» (аналог slither.io).")
    parser.add_argument("--config", default=DEFAULT_CONFIG_FILE, help="путь к файлу настроек JSON")
    parser.add_argument("--init-config", action="store_true", help="создать файл настроек и выйти")
    parser.add_argument("--selftest", action="store_true", help="проверка логики на синтетической арене (без Roblox)")
    parser.add_argument("--selftest-ticks", type=int, default=800, help="число кадров в самопроверке")
    parser.add_argument("--selftest-seed", type=int, default=7, help="сид генератора синтетической арены")
    parser.add_argument("--selftest-shot", default="", help="папка, куда сохранить отладочную картинку самопроверки")
    parser.add_argument("--selftest-speed", type=float, default=4.0, help="скорость змейки в самопроверке, px за кадр")
    parser.add_argument("--selftest-snakes", type=int, default=16, help="число чужих змеек в самопроверке")
    parser.add_argument("--selftest-engine", default="", choices=["", "lua", "python"],
                        help="каким движком считать самопроверку (по умолчанию — из конфига)")
    parser.add_argument("--debug", action="store_true", help="сразу открыть окно отладки")
    parser.add_argument("--shot", default="", metavar="DIR", help="снять один кадр и сохранить маски в папку DIR")
    parser.add_argument("--test-steer", action="store_true",
                        help="проверка руления без «мозга»: змейка едет вправо-вниз-влево-вверх")
    args = parser.parse_args(argv)

    cfg = Config.load(args.config)
    if args.init_config:
        cfg.save(args.config)
        print(f"Настройки сохранены в {os.path.abspath(args.config)}")
        return 0
    errors = cfg.validate()
    if errors:
        for line in errors:
            print("[!]", line)
        return 2

    if args.selftest:
        engine = args.selftest_engine or cfg.brain_engine
        if engine != cfg.brain_engine:
            cfg.brain_engine = engine
            print(f"Самопроверка движком: {engine}")
        ok = run_selftest(cfg, args.selftest_ticks, args.selftest_seed, args.selftest_shot,
                          args.selftest_speed, args.selftest_snakes)
        return 0 if ok else 1

    if os.name != "nt":
        print("Реальная игра поддерживается только в Windows. Здесь доступен режим --selftest.")
        return 2

    from snakebot.main_loop import main_loop, save_shot, test_steer
    from snakebot.overlay import VisionOverlayConfig
    VisionOverlayConfig.radius = int(cfg.player_exclusion_radius * cfg.process_scale)
    if args.shot:
        return save_shot(cfg, args.shot)
    if args.test_steer:
        return test_steer(cfg)
    return main_loop(cfg, args.config, args.debug or cfg.debug)


if __name__ == "__main__":
    raise SystemExit(main())
