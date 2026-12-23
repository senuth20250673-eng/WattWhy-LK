@echo off
rem Starts everything WattWhy needs. Close a window to stop that part.
cd /d "%~dp0"
if not defined WATTWHY_PG_HOME set "WATTWHY_PG_HOME=D:\PostgreSQL"
set "PG_BIN=%WATTWHY_PG_HOME%\18\Library\bin"

rem Only 127.0.0.1 counts: Tailscale also listens on 5432 when it shares the database.
netstat -an | findstr /r /c:"127\.0\.0\.1:5432 .*LISTENING" >nul || start "WattWhy PostgreSQL" /min "%PG_BIN%\postgres.exe" -D "%WATTWHY_PG_HOME%\data"
netstat -an | findstr /r /c:":1883 .*LISTENING" >nul || start "WattWhy Mosquitto" /min "%ProgramFiles%\Mosquitto\mosquitto.exe" -c wattwhy.conf -v
timeout /t 3 /nobreak >nul
start "WattWhy receiver" /min cmd /k python Receiver.py
start "WattWhy dashboard" /min cmd /k python dashboard.py
timeout /t 2 /nobreak >nul
start "" http://localhost:8050
