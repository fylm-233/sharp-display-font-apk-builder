@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if "%~1"=="" (
  echo 把 .ttf 字体文件拖到这个 bat 上即可。
  echo 打包完成后会问你要不要用 adb 安装到手机。
  pause
  exit /b 1
)

rem ---- find a usable Python ----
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
  echo [!] 没找到 Python。
  echo     请安装 Python 3.9+： https://www.python.org/downloads/
  echo     安装时务必勾选 "Add python.exe to PATH"，装完重新双击本 bat。
  pause
  exit /b 1
)

rem ---- check dependencies, offer to pip install ----
%PYEXE% -c "import fontTools, cryptography" >nul 2>nul
if errorlevel 1 (
  echo [!] 当前 Python 缺少依赖：fonttools / cryptography
  echo     将运行:  %PYEXE% -m pip install -r "%~dp0requirements.txt"
  choice /c YN /m "现在自动安装依赖吗"
  if errorlevel 2 (
    echo 请手动运行:  %PYEXE% -m pip install -r "%~dp0requirements.txt"
    pause
    exit /b 1
  )
  %PYEXE% -m pip install -r "%~dp0requirements.txt"
  if errorlevel 1 (
    echo [!] 依赖安装失败。可试试国内镜像:
    echo     %PYEXE% -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple -r "%~dp0requirements.txt"
    pause
    exit /b 1
  )
)

%PYEXE% "%~dp0shfontpack.py" "%~1" %2 %3 %4 %5 %6 %7 %8 %9
echo.
pause
