@echo off
rem Download Android platform-tools and keep only the adb files needed here.
rem Network required once. Behind a proxy: set HTTPS_PROXY=http://127.0.0.1:7897 first.
chcp 65001 >nul
setlocal
cd /d "%~dp0"

if exist "%~dp0adb\adb.exe" (
  echo [ok] adb already present: "%~dp0adb\adb.exe"
  goto :done
)

if not exist "%~dp0adb" mkdir "%~dp0adb"
set "URL=https://dl.google.com/android/repository/platform-tools-latest-windows.zip"

echo Downloading platform-tools (about 5 MB) ...
where curl >nul 2>nul
if not errorlevel 1 (
  curl -L --retry 2 --connect-timeout 20 -o "%~dp0platform-tools.zip" "%URL%"
) else (
  powershell -NoProfile -Command "Invoke-WebRequest -UseBasicParsing -Uri '%URL%' -OutFile '%~dp0platform-tools.zip'"
)
if not exist "%~dp0platform-tools.zip" goto :fail

where tar >nul 2>nul
if not errorlevel 1 (
  tar -xf "%~dp0platform-tools.zip" -C "%~dp0"
) else (
  powershell -NoProfile -Command "Expand-Archive -Force '%~dp0platform-tools.zip' '%~dp0'"
)
if not exist "%~dp0platform-tools\adb.exe" goto :fail

copy /y "%~dp0platform-tools\adb.exe" "%~dp0adb\" >nul
copy /y "%~dp0platform-tools\AdbWinApi.dll" "%~dp0adb\" >nul
copy /y "%~dp0platform-tools\AdbWinUsbApi.dll" "%~dp0adb\" >nul
copy /y "%~dp0platform-tools\NOTICE.txt" "%~dp0adb\" >nul
rd /s /q "%~dp0platform-tools"
del "%~dp0platform-tools.zip"
echo [ok] adb ready: .\adb\adb.exe
goto :done

:fail
echo [!] download or extract failed.
echo     Manual: open %URL% in a browser, unzip it, then copy these 4 files
echo     into .\adb\ :  adb.exe  AdbWinApi.dll  AdbWinUsbApi.dll  NOTICE.txt
echo     Behind a proxy run this first:  set HTTPS_PROXY=http://127.0.0.1:7897
:done
pause
