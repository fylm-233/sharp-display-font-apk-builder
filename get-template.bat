@echo off
rem Pull an official SHARP font-package APK from YOUR phone and use it as the
rem packing template. Requires: phone connected, USB debugging on, unlocked,
rem and this PC authorized. Run get-adb.bat first if you have no adb yet.
chcp 65001 >nul
setlocal enabledelayedexpansion
cd /d "%~dp0"

if exist "%~dp0template.apk" (
  echo [ok] template.apk already exists.
  goto :cfg
)

set "ADB=adb"
if exist "%~dp0adb\adb.exe" set "ADB=%~dp0adb\adb.exe"

"%ADB%" start-server >nul 2>&1
set "REMOTE="
for %%p in (jp.co.sharp.android.dlfont.TA_POPsuzuki jp.co.sharp.android.dlfont.TA_squareD jp.co.sharp.android.dlfont.AR_POP4B) do (
  if not defined REMOTE (
    for /f "usebackq delims=" %%i in (`"%ADB%" shell pm path %%p 2^>nul`) do (
      set "LINE=%%i"
      set "REMOTE=!LINE:package:=!"
    )
  )
)

if not defined REMOTE (
  echo [x] no official font package found on the connected phone.
  echo     - plug in the phone, unlock it, enable USB debugging
  echo     - tap ALLOW on the phone if asked
  echo     - check:  "%ADB%" devices     should show  device  not  unauthorized
  echo     - or pull one manually with:  adb pull and the path from  adb shell pm path
  pause
  exit /b 1
)

echo [i] pulling !REMOTE!
"%ADB%" pull "!REMOTE!" "%~dp0template.apk"
if not exist "%~dp0template.apk" (
  echo [x] adb pull failed.
  pause
  exit /b 1
)
echo [ok] template.apk saved.

:cfg
if not exist "%~dp0config.json" (
  copy /y "%~dp0config.example.json" "%~dp0config.json" >nul
  echo [ok] created config.json - key and template configured.
)
echo Done. Now drag a .ttf onto this folder's bat file.
pause
