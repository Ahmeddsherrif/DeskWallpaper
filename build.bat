@echo off
setlocal
cd /d "%~dp0"

echo === DeskWallpaper build (no admin required) ===

where python >nul 2>nul
if errorlevel 1 (
    where py >nul 2>nul
    if errorlevel 1 (
        echo Python was not found on PATH. Install Python for your user account first.
        pause
        exit /b 1
    )
    set "PY=py"
) else (
    set "PY=python"
)

%PY% -c "import tkinter" >nul 2>nul
if errorlevel 1 (
    echo Python's tkinter is missing. Re-run the Python installer and tick "tcl/tk and IDLE".
    pause
    exit /b 1
)

echo Closing a running DeskWallpaper so the exe can be replaced...
taskkill /IM DeskWallpaper.exe /F >nul 2>nul

echo Installing PyInstaller + tray + theme support for the current user...
%PY% -m pip install --user --upgrade pyinstaller pystray pillow sv-ttk
if errorlevel 1 (
    echo pip install failed. Check your network / proxy settings.
    pause
    exit /b 1
)

if not exist "app" mkdir "app"

echo Building exe...
%PY% -m PyInstaller --noconfirm --clean --onefile --noconsole --name DeskWallpaper --hidden-import pystray._win32 --collect-data sv_ttk ^
    --distpath "%~dp0app" --workpath "%~dp0dev\build" --specpath "%~dp0dev\build" ^
    --paths "%~dp0dev" "%~dp0dev\main.py"
if errorlevel 1 (
    echo Build failed.
    pause
    exit /b 1
)

echo Cleaning up build files...
if exist "dev\build" rmdir /s /q "dev\build"
if exist "dev\__pycache__" rmdir /s /q "dev\__pycache__"

echo.
echo Done. Your files are in: %~dp0app
echo   DeskWallpaper.exe
echo   DeskWallpaper_Config.json   (the app edits this for you; no need to touch it)
echo.
echo Errors, if any, are written to DeskWallpaper.log beside the exe.
pause
