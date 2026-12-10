@echo off
REM One-time: py -m venv venv && venv\Scripts\pip install -r requirements.txt && copy .env.example .env
cd /d "%~dp0"
call venv\Scripts\activate
start "PPI Bot" cmd /k python -m app.bot.main
start "PPI Web" cmd /k uvicorn app.web.main:app --host 127.0.0.1 --port 8000
timeout /t 5 >nul
start http://127.0.0.1:8000
