@echo off
setlocal
cd /d "%~dp0"

title Modal Comparator - Preview interface

set "BASE_PYTHON="
where py >nul 2>nul
if not errorlevel 1 set "BASE_PYTHON=py -3"

if not defined BASE_PYTHON (
    where python >nul 2>nul
    if not errorlevel 1 set "BASE_PYTHON=python"
)

if not defined BASE_PYTHON (
    echo Python 3 was not found.
    echo Install Python 3 and enable the "Add Python to PATH" option.
    echo.
    pause
    exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating the local Python environment...
    %BASE_PYTHON% -m venv .venv
    if errorlevel 1 goto :error
)

".venv\Scripts\python.exe" src\ensure_dependencies.py
if errorlevel 1 goto :error

rem The Windows Qt pair pinned in requirements-new-gui.txt (WINDOWS-QT-RUNTIME-COMPATIBILITY-01); keep the two equal.
set "QT_PINS=PySide6-Essentials==6.11.2 shiboken6==6.11.2"

call :check_qt 2>nul
if not errorlevel 1 goto :start
echo The preview interface needs %QT_PINS%.
echo Installing them from requirements-new-gui.txt...
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r requirements-new-gui.txt
if errorlevel 1 goto :qt_error
call :check_qt
if errorlevel 1 goto :qt_error

:start
echo Starting the PREVIEW interface. The usual program is RUN_PROGRAM.cmd.
set "PYTHONPATH=%~dp0src"
".venv\Scripts\python.exe" -m new_gui_preview
if errorlevel 1 goto :error

endlocal
exit /b 0

:check_qt
rem Exit 0 only when every pinned package is installed at its pinned version and PySide6.QtWidgets imports.
".venv\Scripts\python.exe" -c "import os, sys, importlib.metadata as md; have = {(d.metadata['Name'] or '').lower().replace('_', '-'): d.version for d in md.distributions()}; pins = [p.split('==') for p in os.environ['QT_PINS'].split()]; wrong = [n + ' ' + have.get(n.lower(), 'is missing') + ', needs ' + v for n, v in pins if have.get(n.lower()) != v]; [print('  ' + w) for w in wrong]; wrong and sys.exit(3); import PySide6.QtWidgets"
exit /b %errorlevel%

:qt_error
echo.
echo The preview interface dependencies could not be installed or verified.
echo It needs %QT_PINS%; the program was not started.
echo Install them with: .venv\Scripts\python.exe -m pip install -r requirements-new-gui.txt
echo Then start RUN_GUI_PREVIEW.cmd again. Press any key to close.
pause >nul
endlocal
exit /b 1

:error
echo.
echo The program could not start or finished with an error.
echo Review the messages above, then press any key.
pause >nul
endlocal
exit /b 1
