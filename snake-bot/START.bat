@echo off
rem ============================================================
rem  snake-bot: единая точка входа для Windows
rem  Двойной клик = меню. Или с аргументом:
rem    START.bat check | install | config | selftest | steer | debug | run
rem ============================================================
setlocal EnableExtensions EnableDelayedExpansion
chcp 65001 >nul
title snake-bot

rem ── папка проекта (работает при запуске из любого места) ──
set "BOT_DIR=%~dp0"
if "%BOT_DIR:~-1%"=="\" set "BOT_DIR=%BOT_DIR:~0,-1%"
cd /d "%BOT_DIR%"
set "ARG=%~1"

rem ── поиск Python: проверяем каждого кандидата пробой версии ──
rem (отсекает заглушку Microsoft Store, которая прячется под python.exe)
set "PYEXE="
set "PROBE=import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"
py -3 -c "%PROBE%" >nul 2>nul && set "PYEXE=py -3"
if not defined PYEXE python -c "%PROBE%" >nul 2>nul && set "PYEXE=python"
if not defined PYEXE python3 -c "%PROBE%" >nul 2>nul && set "PYEXE=python3"
if not defined PYEXE (
    echo [ПРОБЛЕМА] Python 3.9+ не найден.
    echo Установите Python с сайта python.org — при установке отметьте
    echo галочку "Add Python to PATH" — и запустите START.bat заново.
    pause
    exit /b 1
)

rem ── прямой режим: START.bat ^<команда^> ──
if /i "%ARG%"=="check"    goto :check
if /i "%ARG%"=="install"  goto :install
if /i "%ARG%"=="config"   goto :config
if /i "%ARG%"=="selftest" goto :selftest
if /i "%ARG%"=="steer"    goto :steer
if /i "%ARG%"=="debug"    goto :debug
if /i "%ARG%"=="run"      goto :run

:menu
cls
echo ============================================================
echo   snake-bot — макрос для Roblox-игры «Snake» (аналог slither.io)
echo ------------------------------------------------------------
echo   Папка проекта: %BOT_DIR%
echo   Python:        %PYEXE%
echo ============================================================
echo.
echo   Что сделать?
echo.
echo   [1] Проверить установку                 (check)
echo   [2] Установить зависимости              (install)
echo   [3] Создать или пересоздать настройки   (config)
echo   [4] Самопроверка без Roblox, ~40 сек    (selftest)
echo   [5] Проверка руления в игре              (steer)
echo   [6] Запустить бота с окном отладки      (debug)
echo   [7] Запустить бота                       (run)
echo   [0] Выход
echo.
set "CHOICE="
set /p CHOICE="Выберите пункт и нажмите Enter: "
if not defined CHOICE goto :menu
if "%CHOICE%"=="1" goto :check
if "%CHOICE%"=="2" goto :install
if "%CHOICE%"=="3" goto :config
if "%CHOICE%"=="4" goto :selftest
if "%CHOICE%"=="5" goto :steer
if "%CHOICE%"=="6" goto :debug
if "%CHOICE%"=="7" goto :run
if "%CHOICE%"=="0" endlocal & exit /b 0
goto :menu

:check
cls
echo --- Проверка установки ------------------------------------
%PYEXE% check_env.py
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (echo Установка в порядке.) else (echo Есть проблемы — смотрите подсказки выше.)
if defined ARG (pause & exit /b %RC%)
pause
goto :menu

:install
cls
echo --- Установка зависимостей ---------------------------------
echo Команда: pip install -r requirements.txt
echo.
%PYEXE% -m pip install -r requirements.txt
if not errorlevel 1 goto :install_ok
echo.
echo Первая попытка не удалась, обновляю pip и пробую снова...
%PYEXE% -m pip install --upgrade pip
%PYEXE% -m pip install -r requirements.txt
if errorlevel 1 (
    echo.
    echo [ПРОБЛЕМА] Не удалось установить пакеты.
    echo Проверьте интернет и повторите, или выполните вручную:
    echo    %PYEXE% -m pip install -r requirements.txt
    set "RC=1"
    goto :install_end
)
:install_ok
set "RC=0"
echo.
echo Пакеты установлены. Запускаю проверку...
%PYEXE% check_env.py
:install_end
if defined ARG (pause & exit /b %RC%)
pause
goto :menu

:config
cls
echo --- Файл настроек -------------------------------------------
if exist snake_bot_config.json (
    echo snake_bot_config.json уже существует.
    echo [ВНИМАНИЕ] Пересоздание затрёт ваши текущие настройки.
    set "OVER="
    set /p OVER="Пересоздать с настройками по умолчанию? [y/N]: "
    if /i not "!OVER!"=="y" (
        echo Оставляю текущий файл.
        if defined ARG (pause & exit /b 0)
        pause
        goto :menu
    )
)
%PYEXE% snake_bot.py --init-config
set "RC=%ERRORLEVEL%"
if defined ARG (pause & exit /b %RC%)
pause
goto :menu

:selftest
cls
echo --- Самопроверка без Roblox ---------------------------------
echo Прогон бота по синтетической арене: 800 кадров, примерно 40 сек.
echo.
%PYEXE% snake_bot.py --selftest
set "RC=%ERRORLEVEL%"
echo.
if "%RC%"=="0" (echo Самопроверка ПРОЙДЕНА.) else (echo Самопроверка НЕ ПРОЙДЕНА — детали выше.)
if defined ARG (pause & exit /b %RC%)
pause
goto :menu

:steer
cls
echo --- Проверка руления в игре ---------------------------------
echo Откройте игру в Roblox: змейка поедет вправо-вниз-влево-вверх.
echo Если червячок повторяет — ввод работает, можно запускать бота.
echo Выход из проверки: Ctrl+C (или F6 при активном окне игры).
echo.
%PYEXE% snake_bot.py --test-steer
set "RC=%ERRORLEVEL%"
if defined ARG (pause & exit /b %RC%)
pause
goto :menu

:debug
cls
echo --- Запуск бота с окном отладки -----------------------------
echo Откройте игру в Roblox — бот найдёт окно по процессу RobloxPlayerBeta.exe.
echo Бот работает ТОЛЬКО в окне игры: переключитесь из него — ввод остановится.
echo Горячие клавиши: F8 пауза/старт, F7 окно отладки, F6 выход.
echo.
%PYEXE% snake_bot.py --debug
set "RC=%ERRORLEVEL%"
if defined ARG (pause & exit /b %RC%)
pause
goto :menu

:run
cls
echo --- Запуск бота ---------------------------------------------
echo Откройте игру в Roblox — бот найдёт окно по процессу RobloxPlayerBeta.exe.
echo Бот работает ТОЛЬКО в окне игры: переключитесь из него — ввод остановится.
echo Горячие клавиши: F8 пауза/старт, F7 окно отладки, F6 выход.
echo.
%PYEXE% snake_bot.py
set "RC=%ERRORLEVEL%"
if defined ARG (pause & exit /b %RC%)
pause
goto :menu
