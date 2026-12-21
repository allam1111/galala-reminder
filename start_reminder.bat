@echo off
cd /d "d:\my web\Reminder"
start "" "http://127.0.0.1:8000"
".venv\Scripts\uvicorn.exe" app.main:app --host 127.0.0.1 --port 8000
