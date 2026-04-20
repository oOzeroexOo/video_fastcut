@echo off
setlocal
cd /d "%~dp0"

set "PYTHON_EXE="
if exist "%~dp0.venv\Scripts\python.exe" set "PYTHON_EXE=%~dp0.venv\Scripts\python.exe"
if not defined PYTHON_EXE if exist "%~dp0.venv_paddleocr_vl\Scripts\python.exe" set "PYTHON_EXE=%~dp0.venv_paddleocr_vl\Scripts\python.exe"
if not defined PYTHON_EXE (
    where py >nul 2>nul
    if not errorlevel 1 set "PYTHON_EXE=py"
)
if not defined PYTHON_EXE (
    where python >nul 2>nul
    if not errorlevel 1 set "PYTHON_EXE=python"
)
if not defined PYTHON_EXE (
    echo [ERROR] Python was not found.
    echo Install Python 3 or prepare .venv\Scripts\python.exe in this folder.
    pause
    exit /b 1
)

%PYTHON_EXE% "%~dp0video_localization_gui_v1_1_dev.py"
if errorlevel 1 (
    echo.
    echo [ERROR] Launch failed. Check whether openpyxl is installed.
    pause
)

endlocal
