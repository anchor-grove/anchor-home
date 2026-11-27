@echo off
cd /d C:\py\Tidal_Echo-main

start /min "relay" cmd /k C:\py\da_home\venv\Scripts\python.exe run_local.py
timeout /t 3 >nul

start /min "brain" cmd /k C:\py\da_home\venv\Scripts\python.exe my_brain.py
timeout /t 2 >nul

start /min "proactive" cmd /k C:\py\da_home\venv\Scripts\python.exe proactive.py
timeout /t 2 >nul

start /min "read" cmd /k C:\py\da_home\venv\Scripts\python.exe serve_read.py
timeout /t 2 >nul

start /min "coread" cmd /k "cd /d C:\py\coread-main && npm start"
timeout /t 3 >nul

start http://127.0.0.1:8090
