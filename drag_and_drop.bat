@echo off
rem shfontpack drag & drop launcher: drop a .ttf .otf .ttc or .otc font file onto this .bat
chcp 65001 >nul
setlocal
cd /d "%~dp0"
if "%~1"=="" (
  echo Drag a .ttf .otf .ttc or .otc font file onto drag_and_drop.bat
  pause
  exit /b 1
)

rem prefer a Python that already has fonttools + cryptography:
rem   1. SHFONTPACK_PYTHON env var
rem   2. python.txt (one line: full path to python.exe; gitignored, per-machine)
rem   3. "python" on PATH, then "py -3"
set "PYEXE="
if defined SHFONTPACK_PYTHON set "PYEXE=%SHFONTPACK_PYTHON%"
if not defined PYEXE if exist "%~dp0python.txt" (
  for /f "usebackq delims=" %%i in ("%~dp0python.txt") do if not defined PYEXE set "PYEXE=%%i"
)
if not defined PYEXE (
  python -c "import fontTools, cryptography" >nul 2>nul
  if not errorlevel 1 set "PYEXE=python"
)
if not defined PYEXE (
  py -3 -c "import fontTools, cryptography" >nul 2>nul
  if not errorlevel 1 set "PYEXE=py -3"
)
if not defined PYEXE (
  echo [!] No Python with fonttools + cryptography was found.
  echo     Run:  python -m pip install -r requirements.txt
  echo     or write the full path of a suitable python.exe into python.txt,
  echo     or set the SHFONTPACK_PYTHON environment variable.
  pause
  exit /b 1
)

%PYEXE% "%~dp0shfontpack.py" "%~1" %2 %3 %4 %5 %6 %7 %8 %9
echo.
pause
