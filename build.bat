@echo off
setlocal
cd /d "%~dp0"

echo === DeskWallpaper build (no admin required) ===

REM ============================================================
REM Python Configuration
REM ============================================================

REM Preferred Python version.
REM Example: 312, 311, 310
REM Leave empty for automatic detection.
set "PYTHON_VERSION="

REM ============================================================
REM Locate Python
REM ============================================================

set "PY="

REM 1. Try configured Python version first
if defined PYTHON_VERSION (

    if exist "%LocalAppData%\Programs\Python\Python%PYTHON_VERSION%\python.exe" (
        set "PY=%LocalAppData%\Programs\Python\Python%PYTHON_VERSION%\python.exe"
        goto :python_found
    )

    if exist "%ProgramFiles%\Python%PYTHON_VERSION%\python.exe" (
        set "PY=%ProgramFiles%\Python%PYTHON_VERSION%\python.exe"
        goto :python_found
    )

    if exist "%ProgramFiles(x86)%\Python%PYTHON_VERSION%\python.exe" (
        set "PY=%ProgramFiles(x86)%\Python%PYTHON_VERSION%\python.exe"
        goto :python_found
    )
)

REM 2. Try Python from PATH
for /f "delims=" %%P in ('where python 2^>nul') do (
    set "PY=%%P"
    goto :python_found
)

REM 3. Try Windows Python Launcher
where py >nul 2>&1
if not errorlevel 1 (
    set "PY=py"
    goto :python_found
)

REM 4. Search common installations
for %%V in (314 313 312 311 310 39) do (

    if exist "%LocalAppData%\Programs\Python\Python%%V\python.exe" (
        set "PY=%LocalAppData%\Programs\Python\Python%%V\python.exe"
        goto :python_found
    )

    if exist "%ProgramFiles%\Python%%V\python.exe" (
        set "PY=%ProgramFiles%\Python%%V\python.exe"
        goto :python_found
    )

    if exist "%ProgramFiles(x86)%\Python%%V\python.exe" (
        set "PY=%ProgramFiles(x86)%\Python%%V\python.exe"
        goto :python_found
    )
)

echo.
echo ========================================
echo ERROR: Python could not be found.
echo ========================================
echo.
echo Checked:
echo - Configured version: Python%PYTHON_VERSION%
echo - PATH
echo - Python Launcher (py)
echo - Standard Python installation folders
echo.
echo Install Python for your user account first.
pause
exit /b 1

:python_found

echo.
echo ========================================
echo Python Found
echo ========================================
echo Path:
echo %PY%
for /f "delims=" %%V in ('"%PY%" --version 2^>nul') do echo Version: %%V
echo ========================================
echo.

"%PY%" -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo Python's tkinter is missing. Re-run the Python installer and tick "tcl/tk and IDLE".
    pause
    exit /b 1
)

echo Closing a running DeskWallpaper so the exe can be replaced...
taskkill /IM DeskWallpaper.exe /F >nul 2>nul

echo Installing PyInstaller + tray + theme support for the current user...
"%PY%" -m pip install --user --upgrade pyinstaller pystray pillow sv-ttk
if errorlevel 1 (
    echo pip install failed. Check your network / proxy settings.
    pause
    exit /b 1
)

if not exist "app" mkdir "app"

echo Creating icon (same as the tray icon)...
"%PY%" "%~dp0dev\appicon.py" "%~dp0dev\DeskWallpaper.ico"
if errorlevel 1 (
    echo Icon creation failed.
    pause
    exit /b 1
)

echo Building exe...
"%PY%" -m PyInstaller --noconfirm --clean --onedir --contents-directory lib --noconsole --name DeskWallpaper --icon "%~dp0dev\DeskWallpaper.ico" --hidden-import pystray._win32 --collect-data sv_ttk ^
    --distpath "%~dp0dev\dist" --workpath "%~dp0dev\build" --specpath "%~dp0dev\build" ^
    --paths "%~dp0dev" "%~dp0dev\main.py"
if errorlevel 1 (
    echo Build failed.
    pause
    exit /b 1
)

echo Moving the build into app...
robocopy "%~dp0dev\dist\DeskWallpaper" "%~dp0app" /E /NFL /NDL /NJH /NJS /NP >nul
if errorlevel 8 (
    echo Copy failed.
    pause
    exit /b 1
)
if exist "dev\dist" rmdir /s /q "dev\dist"

echo Cleaning up build files...
if exist "dev\build" rmdir /s /q "dev\build"
if exist "dev\DeskWallpaper.ico" del /q "dev\DeskWallpaper.ico"
if exist "dev\__pycache__" rmdir /s /q "dev\__pycache__"

echo.
echo Done. Your files are in: %~dp0app
echo   DeskWallpaper.exe
echo   DeskWallpaper_Config.json   (the app edits this for you; no need to touch it)
echo.
echo Errors, if any, are written to DeskWallpaper.log beside the exe.
pause
