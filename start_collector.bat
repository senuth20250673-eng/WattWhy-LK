@echo off
rem For the second laptop: receives the ESP32 readings and sends them to the
rem main laptop. It needs no PostgreSQL. Close a window to stop that part.
cd /d "%~dp0"
netstat -an | findstr /r /c:":1883 .*LISTENING" >nul || start "WattWhy Mosquitto" /min "%ProgramFiles%\Mosquitto\mosquitto.exe" -c wattwhy.conf -v
timeout /t 3 /nobreak >nul
start "WattWhy receiver" /min cmd /k python Receiver.py
