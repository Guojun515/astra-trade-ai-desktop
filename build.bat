@echo off
setlocal EnableExtensions
cd /d "%~dp0"

rem AstraTrade AI packaging helper.
rem Usage:
rem   build.bat            interactive menu
rem   build.bat exe        build executable only (PyInstaller onedir)
rem   build.bat setup      build installer only (auto-builds exe if missing)
rem   build.bat both       build executable and installer
rem   build.bat dev        build development executable using repository data
rem   build.bat check      check packaging environment
rem   build.bat help       show usage

set "ROOT=%CD%"
set "SPEC=packaging\astra_trade.spec"
set "ISS=packaging\astra_trade.iss"
set "DIST=%ROOT%\dist\AstraTrade"
set "EXE=%DIST%\AstraTrade.exe"
set "DEV_SPEC=packaging\astra_trade_dev.spec"
set "DEV_DIST=%ROOT%\dist\AstraTrade-dev"
set "DEV_EXE=%DEV_DIST%\AstraTrade-dev.exe"
set "PF86=%ProgramFiles(x86)%"
if not defined PF86 set "PF86=%ProgramFiles%"
set "INTERACTIVE=0"
set "PY="
set "PY_LABEL="
set "ISCC="

set "MODE=%~1"
if /i "%MODE%"=="" goto :menu
if /i "%MODE%"=="exe" goto :run_exe
if /i "%MODE%"=="setup" goto :run_setup
if /i "%MODE%"=="both" goto :run_both
if /i "%MODE%"=="dev" goto :run_dev
if /i "%MODE%"=="check" goto :run_check
if /i "%MODE%"=="help" goto :usage
goto :usage

rem ---------------------------------------------------------------------------
rem Interactive menu
rem ---------------------------------------------------------------------------
:menu
cls
echo ============================================================
echo   AstraTrade AI packaging tool
echo ============================================================
echo   1. Build executable only (PyInstaller onedir)
echo   2. Build installer only (Inno Setup, builds exe if missing)
echo   3. Build executable and installer
echo   4. Build development executable (uses repository data)
echo   5. Check packaging environment
echo   0. Exit
echo.
set "CHOICE="
set /p "CHOICE=Select [0-5]: "
if "%CHOICE%"=="1" goto :menu_exe
if "%CHOICE%"=="2" goto :menu_setup
if "%CHOICE%"=="3" goto :menu_both
if "%CHOICE%"=="4" goto :menu_dev
if "%CHOICE%"=="5" goto :menu_check
if "%CHOICE%"=="0" exit /b 0
echo [WARN] Invalid choice.
pause
goto :menu

:menu_exe
set "INTERACTIVE=1"
call :build_exe
if errorlevel 1 goto :fail
call :ask_zip
if errorlevel 1 goto :fail
goto :done

:menu_setup
set "INTERACTIVE=1"
call :build_setup
if errorlevel 1 goto :fail
goto :done

:menu_both
set "INTERACTIVE=1"
call :build_exe
if errorlevel 1 goto :fail
call :ask_zip
if errorlevel 1 goto :fail
call :build_setup
if errorlevel 1 goto :fail
goto :done

:menu_dev
set "INTERACTIVE=1"
call :build_dev
if errorlevel 1 goto :fail
goto :done

:menu_check
set "INTERACTIVE=1"
call :check_env
if errorlevel 1 goto :fail
goto :done

rem ---------------------------------------------------------------------------
rem Command line modes
rem ---------------------------------------------------------------------------
:run_exe
call :build_exe
if errorlevel 1 goto :fail
call :ask_zip
if errorlevel 1 goto :fail
goto :done

:run_setup
call :build_setup
if errorlevel 1 goto :fail
goto :done

:run_both
call :build_exe
if errorlevel 1 goto :fail
call :ask_zip
if errorlevel 1 goto :fail
call :build_setup
if errorlevel 1 goto :fail
goto :done

:run_dev
call :build_dev
if errorlevel 1 goto :fail
goto :done

:run_check
call :check_env
if errorlevel 1 goto :fail
goto :done

rem ---------------------------------------------------------------------------
rem Subroutines
rem ---------------------------------------------------------------------------
:resolve_python
if defined PY exit /b 0
if exist ".venv\Scripts\python.exe" (
    set "PY=.venv\Scripts\python.exe"
    set "PY_LABEL=.venv\Scripts\python.exe"
    exit /b 0
)
where uv >nul 2>nul
if not errorlevel 1 (
    set "PY=uv run python"
    set "PY_LABEL=uv run python"
    exit /b 0
)
echo [ERROR] Python environment not found.
echo         Run: uv sync --extra ui
exit /b 1

:require_pyside
%PY% -c "import PySide6" >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PySide6 is missing.
    echo         Run: uv sync --extra ui
    exit /b 1
)
exit /b 0

:require_pyinstaller
%PY% -m PyInstaller --version >nul 2>nul
if errorlevel 1 (
    echo [ERROR] PyInstaller is missing.
    echo         Run: uv sync
    exit /b 1
)
exit /b 0

:find_iscc
set "ISCC="
if exist "%PF86%\Inno Setup 6\ISCC.exe" set "ISCC=%PF86%\Inno Setup 6\ISCC.exe"
if defined ISCC exit /b 0
if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if defined ISCC exit /b 0
for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do set "ISCC=%%I"
exit /b 0

:check_env
call :resolve_python
if errorlevel 1 exit /b 1
echo [INFO] Root    : %ROOT%
echo [INFO] Python  : %PY_LABEL%
%PY% -c "import sys; print('[INFO] Version :', sys.version.split()[0])"
call :require_pyinstaller
if errorlevel 1 (
    echo [MISS] PyInstaller
) else (
    echo [ OK ] PyInstaller
)
call :require_pyside
if errorlevel 1 (
    echo [MISS] PySide6
) else (
    echo [ OK ] PySide6
)
call :find_iscc
if defined ISCC (
    echo [ OK ] Inno Setup: %ISCC%
) else (
    echo [MISS] Inno Setup - installer only, exe build is unaffected
)
if exist "%EXE%" (
    echo [ OK ] Executable: %EXE%
) else (
    echo [MISS] Executable not found, run: build.bat exe
)
if exist "%DEV_EXE%" (
    echo [ OK ] Dev executable: %DEV_EXE%
) else (
    echo [MISS] Dev executable not found, run: build.bat dev
)
exit /b 0

:check_versions
for /f "delims=" %%V in ('%PY% -c "import astra_trade; print(astra_trade.__version__)" 2^>nul') do set "APPVER=%%V"
for /f "tokens=3" %%V in ('findstr /b /c:"#define AppVersion" "%ISS%" 2^>nul') do set "ISSVER=%%~V"
if defined APPVER if defined ISSVER if not "%APPVER%"=="%ISSVER%" (
    echo [ERROR] Version mismatch: code=%APPVER% installer=%ISSVER%
    echo         Sync src\astra_trade\__init__.py and packaging\astra_trade.iss
    exit /b 1
)
exit /b 0

:build_exe
call :resolve_python
if errorlevel 1 exit /b 1
call :require_pyside
if errorlevel 1 exit /b 1
call :require_pyinstaller
if errorlevel 1 exit /b 1
echo.
echo [1/2] Building executable with PyInstaller...
%PY% -m PyInstaller "%SPEC%" --clean --noconfirm
if errorlevel 1 (
    echo [ERROR] PyInstaller build failed.
    exit /b 1
)
if not exist "%EXE%" (
    echo [ERROR] Missing output: %EXE%
    exit /b 1
)
echo [DONE] Executable: %EXE%
exit /b 0

:build_setup
call :resolve_python
if errorlevel 1 exit /b 1
if not exist "%EXE%" (
    echo [INFO] Executable not found, building it first...
    call :build_exe
    if errorlevel 1 exit /b 1
)
call :check_versions
if errorlevel 1 exit /b 1
call :find_iscc
if not defined ISCC (
    echo [ERROR] ISCC.exe not found. Install Inno Setup 6:
    echo         winget install --id JRSoftware.InnoSetup -e
    exit /b 1
)
echo.
echo [2/2] Building installer with Inno Setup...
"%ISCC%" "%ISS%"
if errorlevel 1 (
    echo [ERROR] Installer build failed.
    exit /b 1
)
for %%F in ("%ROOT%\dist\AstraTrade-Setup-*-x64.exe") do echo [DONE] Installer: %%~F
exit /b 0

:build_dev
call :resolve_python
if errorlevel 1 exit /b 1
call :require_pyside
if errorlevel 1 exit /b 1
call :require_pyinstaller
if errorlevel 1 exit /b 1
echo.
echo [DEV] Building development executable (repository data)...
%PY% -m PyInstaller "%DEV_SPEC%" --clean --noconfirm
if errorlevel 1 (
    echo [ERROR] PyInstaller dev build failed.
    exit /b 1
)
if not exist "%DEV_EXE%" (
    echo [ERROR] Missing output: %DEV_EXE%
    exit /b 1
)
echo [DONE] Dev executable: %DEV_EXE%
echo [NOTE] Data root: %ROOT%  ^(uses data\ and logs\^)
echo [NOTE] Stop the development backend before running it.
exit /b 0

:ask_zip
rem Offer to compress the onedir output into a portable zip for green distribution.
rem Only meaningful when the exe build succeeded; never blocks a setup-only build.
if not exist "%EXE%" exit /b 0
echo.
set "ZIP_CHOICE="
if "%INTERACTIVE%"=="1" (
    set /p "ZIP_CHOICE=Zip portable folder dist\AstraTrade into a .zip for distribution? [Y/N]: "
) else (
    echo [INFO] Non-interactive mode, building portable zip automatically.
    set "ZIP_CHOICE=Y"
)
if /i "%ZIP_CHOICE%"=="Y" goto :do_zip
if /i "%ZIP_CHOICE%"=="YES" goto :do_zip
echo [INFO] Skipped portable zip.
exit /b 0

:do_zip
call :resolve_python
if errorlevel 1 exit /b 1
set "APPVER="
for /f "delims=" %%V in ('%PY% -c "import astra_trade; print(astra_trade.__version__)" 2^>nul') do set "APPVER=%%V"
if not defined APPVER set "APPVER=unknown"
set "ZIPFILE=%ROOT%\dist\AstraTrade-%APPVER%-portable-x64.zip"
echo [INFO] Compressing %DIST% ...
powershell -NoProfile -ExecutionPolicy Bypass -Command "Compress-Archive -Path '%DIST%\*' -DestinationPath '%ZIPFILE%' -Force"
if errorlevel 1 (
    echo [ERROR] Portable zip failed.
    exit /b 1
)
echo [DONE] Portable zip: %ZIPFILE%
exit /b 0

rem ---------------------------------------------------------------------------
rem Finish
rem ---------------------------------------------------------------------------
:usage
echo Usage:
echo   build.bat            interactive menu
echo   build.bat exe        build executable only
echo   build.bat setup      build installer only, builds exe if missing
echo   build.bat both       build executable and installer
echo   build.bat dev        build development executable (repository data)
echo   build.bat check      check packaging environment
echo   build.bat help       show this help
echo.
echo Output:
echo   dist\AstraTrade\AstraTrade.exe
echo   dist\AstraTrade-^<version^>-portable-x64.zip  ^(optional, after exe build^)
echo   dist\AstraTrade-dev\AstraTrade-dev.exe
echo   dist\AstraTrade-Setup-^<version^>-x64.exe
exit /b 0

:done
echo.
echo Packaging finished.
if "%INTERACTIVE%"=="1" pause
exit /b 0

:fail
echo.
echo Packaging failed. Fix the errors above and retry.
if "%INTERACTIVE%"=="1" pause
exit /b 1
