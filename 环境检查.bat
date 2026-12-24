@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

set "PYEXE="
if defined SHFONTPACK_PYTHON set "PYEXE=%SHFONTPACK_PYTHON%"
if not defined PYEXE if exist "%~dp0python.txt" (
  for /f "usebackq delims=" %%i in ("%~dp0python.txt") do if not defined PYEXE set "PYEXE=%%i"
)
if not defined PYEXE (
  python -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PYEXE=python"
)
if not defined PYEXE (
  py -3 -c "import sys" >nul 2>nul
  if not errorlevel 1 set "PYEXE=py -3"
)
if not defined PYEXE (
  echo [!] 没找到 Python。请安装 Python 3.9+： https://www.python.org/downloads/
  echo     安装时勾选 "Add python.exe to PATH"，装完再试。
  pause
  exit /b 1
)

%PYEXE% "%~dp0shfontpack.py" --check
echo.
pause
