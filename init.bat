@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

set "ROOT=%CD%"
rem Default: core + desktop UI + AI/chat extras + factor analytics + dev tools.
set "WITH_UI=1"
set "WITH_AI=1"
set "WITH_CHAT=1"
set "WITH_FACTORS=1"
set "WITH_DEV=1"
set "MODE_SET=0"

rem Avoid inheriting a global pip target, which would install into the project root.
set "PIP_TARGET="

rem Support common uv installation locations.
set "PATH=%USERPROFILE%\.local\bin;%USERPROFILE%\.cargo\bin;%PATH%"

:parse_args
if "%~1"=="" goto args_done
set "ARG=%~1"
if /I "%ARG%"=="--minimal" (
    set "MODE_SET=1"
    set "WITH_UI=0"
    set "WITH_AI=0"
    set "WITH_CHAT=0"
    set "WITH_FACTORS=0"
    goto next_arg
)
if /I "%ARG%"=="--ui" (
    if "!MODE_SET!"=="0" (
        set "WITH_UI=0"
        set "WITH_AI=0"
        set "WITH_CHAT=0"
        set "WITH_FACTORS=0"
    )
    set "MODE_SET=1"
    set "WITH_UI=1"
    goto next_arg
)
if /I "%ARG%"=="--ai" (
    if "!MODE_SET!"=="0" (
        set "WITH_UI=0"
        set "WITH_AI=0"
        set "WITH_CHAT=0"
        set "WITH_FACTORS=0"
    )
    set "MODE_SET=1"
    set "WITH_AI=1"
    set "WITH_CHAT=1"
    set "WITH_FACTORS=1"
    goto next_arg
)
if /I "%ARG%"=="--all" (
    set "MODE_SET=1"
    set "WITH_UI=1"
    set "WITH_AI=1"
    set "WITH_CHAT=1"
    set "WITH_FACTORS=1"
    goto next_arg
)
if /I "%ARG%"=="--no-dev" (
    set "WITH_DEV=0"
    goto next_arg
)
if /I "%ARG%"=="--help" goto usage
if /I "%ARG%"=="-h" goto usage
echo Unknown argument: %ARG%
call :print_usage
exit /b 2

:next_arg
shift
goto parse_args

:args_done
echo ============================================================
echo  AstraTrade AI - environment setup
echo  Project: %ROOT%
echo  Extras:  UI=%WITH_UI%  AI=%WITH_AI%  CHAT=%WITH_CHAT%  FACTORS=%WITH_FACTORS%  DEV=%WITH_DEV%
echo ============================================================
echo.

where uv >nul 2>nul
if not errorlevel 1 goto use_uv
goto use_pip

rem ------------------------------------------------------------------
rem Preferred: uv sync (respects uv.lock)
rem ------------------------------------------------------------------
:use_uv
echo [1/4] Syncing dependencies with uv...
set "UV_EXTRAS="
if "%WITH_UI%"=="1" set "UV_EXTRAS=%UV_EXTRAS% --extra ui"
if "%WITH_AI%"=="1" set "UV_EXTRAS=%UV_EXTRAS% --extra ai"
if "%WITH_CHAT%"=="1" set "UV_EXTRAS=%UV_EXTRAS% --extra chat"
if "%WITH_FACTORS%"=="1" set "UV_EXTRAS=%UV_EXTRAS% --extra factors"
set "UV_DEV="
if "%WITH_DEV%"=="0" set "UV_DEV=--no-dev"

uv sync --python 3.11 %UV_EXTRAS% %UV_DEV%
if errorlevel 1 goto fail

set "VPY=%ROOT%\.venv\Scripts\python.exe"
if not exist "%VPY%" (
    echo Virtual environment Python not found: %VPY%
    goto fail
)
goto env_ready

rem ------------------------------------------------------------------
rem Fallback: venv + pip
rem ------------------------------------------------------------------
:use_pip
echo [1/4] uv not found, falling back to venv + pip...
set "PY_CMD="
py -3.11 -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)" >nul 2>nul
if not errorlevel 1 set "PY_CMD=py -3.11"
if not defined PY_CMD (
    python -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=python"
)
if not defined PY_CMD (
    python3.11 -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)" >nul 2>nul
    if not errorlevel 1 set "PY_CMD=python3.11"
)
if not defined PY_CMD goto no_python

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment .venv...
    %PY_CMD% -m venv .venv
    if errorlevel 1 goto fail
)
set "VPY=%ROOT%\.venv\Scripts\python.exe"

rem uv-created venvs may not contain pip; ensure it exists.
"%VPY%" -m pip --version >nul 2>nul
if errorlevel 1 (
    echo Installing pip into .venv...
    "%VPY%" -m ensurepip --upgrade
    if errorlevel 1 goto fail
)

echo [2/4] Upgrading pip/setuptools/wheel...
"%VPY%" -m pip install --upgrade pip setuptools wheel
if errorlevel 1 goto fail

set "PROJECT_EXTRAS="
if "%WITH_UI%"=="1" call :append_extra ui
if "%WITH_AI%"=="1" call :append_extra ai
if "%WITH_CHAT%"=="1" call :append_extra chat
if "%WITH_FACTORS%"=="1" call :append_extra factors
set "PROJECT_SPEC=."
if defined PROJECT_EXTRAS set "PROJECT_SPEC=.[!PROJECT_EXTRAS!]"

echo [3/4] Installing project dependencies: %PROJECT_SPEC%
"%VPY%" -m pip install -e "%PROJECT_SPEC%"
if errorlevel 1 goto fail

if "%WITH_DEV%"=="1" (
    echo Installing dev tools...
    "%VPY%" -m pip install pytest pytest-asyncio ruff mypy pyinstaller
    if errorlevel 1 goto fail
)
goto env_ready

rem ------------------------------------------------------------------
rem Common initialization: .env, directories, migrations, version check
rem ------------------------------------------------------------------
:env_ready
if not exist ".env" (
    if exist ".env.example" (
        copy /Y ".env.example" ".env" >nul
        echo [4/4] Created .env from .env.example.
    ) else (
        echo WARNING: .env.example not found; skipped .env creation.
    )
) else (
    echo [4/4] .env already exists; keeping current configuration.
)

if not exist "data" mkdir "data"
if not exist "logs" mkdir "logs"

echo Running database migrations...
"%VPY%" -c "from astra_trade.backend.infra.db.migrate import upgrade; upgrade()"
if errorlevel 1 goto fail

echo Verifying installation...
"%VPY%" -m astra_trade --version
if errorlevel 1 goto fail

echo.
echo ============================================================
echo  Setup completed
echo ============================================================
echo.
echo Start commands (run from the project root):
echo   Launcher + UI:
echo     .venv\Scripts\python.exe -m astra_trade
echo   Backend only:
echo     .venv\Scripts\python.exe -m astra_trade.backend.main
echo   Tests:
echo     .venv\Scripts\python.exe -m pytest -q
echo.
echo Review .env before trading. Keep the account trading switch disabled in exchange page
echo until paper-trading acceptance is complete.
echo ============================================================
exit /b 0

:no_python
echo.
echo Python 3.11 was not found.
echo Install Python 3.11.x or uv: https://docs.astral.sh/uv/
echo This project requires Python ^3.11 (3.12 is not supported).
exit /b 1

:fail
echo.
echo Setup failed. Check the error output above.
exit /b 1

:usage
call :print_usage
exit /b 0

:append_extra
if defined PROJECT_EXTRAS (
    set "PROJECT_EXTRAS=!PROJECT_EXTRAS!,%~1"
) else (
    set "PROJECT_EXTRAS=%~1"
)
exit /b 0

:print_usage
echo Usage: init.bat [options]
echo.
echo Options:
echo   --minimal   Install core dependencies only (no UI / AI / chat / factors)
echo   --ui        Install desktop UI extras only (PySide6, pyqtgraph)
echo   --ai        Install AI extras (ai + chat/report + factors)
echo   --all       Install UI + AI + chat + factors extras (default)
echo   --no-dev    Skip pytest/ruff/mypy/pyinstaller
echo   --help      Show this help
echo.
echo Default: core + UI + AI/chat/factors + dev tools, then run database migrations.
exit /b 0
