@echo off
rem Main laptop: drag the .db file from the USB stick onto this file.
if "%~1"=="" (
  echo Drag the wattwhy-readings file onto this file.
) else (
  cd /d "%~dp0"
  python usb_backup.py import "%~1"
)
pause
