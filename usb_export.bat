@echo off
rem Collector laptop: double-click to make the file to copy to the USB stick.
cd /d "%~dp0"
python usb_backup.py export
if exist usb_backup start "" usb_backup
pause
