@echo off
setlocal
cd /d "%~dp0"

echo === DeskWallpaper build (no admin required) ===

REM ============================================================
REM Python Configuration
REM ============================================================

REM Preferred Python version (e.g. 312, 311, 310). Leave empty for automatic detection.
set "PYTHON_VERSION="

REM ============================================================
REM Locate Python (a Python WITHOUT tkinter is skipped, not used)
REM Search order:
REM   1. %LocalAppData%\Programs\Python\PythonXYZ  (per-user install, preferred)
REM   2. Program Files / Program Files (x86)
REM   3. python on PATH (Microsoft Store stubs ignored)
REM   4. py launcher
REM ============================================================

set "PY="
set "NOTK="
set "PYBASES="%LocalAppData%\Programs\Python" "%ProgramFiles%" "%ProgramFiles(x86)%""

REM Configured version first
if defined PYTHON_VERSION for %%B in (%PYBASES%) do if exist "%%~B\Python%PYTHON_VERSION%\python.exe" call :try_python "%%~B\Python%PYTHON_VERSION%\python.exe"
if defined PY goto :python_found

REM Any installed version, per-user location first
for %%B in (%PYBASES%) do for %%V in (314 313 312 311 310 39) do if exist "%%~B\Python%%V\python.exe" call :try_python "%%~B\Python%%V\python.exe"
if defined PY goto :python_found

REM PATH
for /f "delims=" %%P in ('where python 2^>nul') do call :try_path "%%P"
if defined PY goto :python_found

REM Launcher
where py >nul 2>&1
if not errorlevel 1 call :try_python "py"
if defined PY goto :python_found

if defined NOTK goto :no_tkinter

echo.
echo ========================================
echo ERROR: Python could not be found.
echo ========================================
echo.
echo Install Python 3.9 or newer for your user account from python.org.
echo Expected e.g. %%LocalAppData%%\Programs\Python\Python312\python.exe
echo.
pause
exit /b 1

:no_tkinter
echo.
echo ========================================
echo ERROR: Python was found but has no tkinter.
echo ========================================
echo.
echo Found: %NOTK%
echo.
echo Re-run the Python installer, choose Modify, and tick "tcl/tk and IDLE".
echo.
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

if not exist "%~dp0requirements.txt" (
    echo ERROR: requirements.txt not found next to build.bat
    pause
    exit /b 1
)

echo Installing requirements for the current user...
"%PY%" -m pip install --user --upgrade -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo pip install failed. Check your network / proxy settings.
    pause
    exit /b 1
)
goto :after_python

REM ---------- subroutines ----------
:try_path
echo "%~1" | find /i "\WindowsApps\" >nul
if not errorlevel 1 exit /b 1
call :try_python "%~1"
exit /b

:try_python
if defined PY exit /b 0
"%~1" -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3,9) else 1)" >nul 2>nul
if errorlevel 1 set "NOTK=%~1"
if errorlevel 1 exit /b 1
set "PY=%~1"
exit /b 0

:after_python

echo Closing a running DeskWallpaper so the exe can be replaced...
taskkill /IM DeskWallpaper.exe /F >nul 2>nul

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
