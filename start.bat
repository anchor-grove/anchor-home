@echo off
cd /d C:\py\Tidal_Echo-main

start "relay" cmd /k C:\py\da_home\venv\Scripts\python.exe run_local.py
timeout /t 2 >nul

start "brain" cmd /k C:\py\da_home\venv\Scripts\python.exe my_brain.py
timeout /t 2 >nul

start "proactive" cmd /k C:\py\da_home\venv\Scripts\python.exe proactive.py
timeout /t 2 >nul

start http://127.0.0.1:8090
