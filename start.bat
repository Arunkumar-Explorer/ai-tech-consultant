@echo off
set HF_HUB_OFFLINE=1
echo Launching AI Tech Consultant Platform (Ports 8001, 8002, 8003, 3000)...
for %%P in (8001 8002 8003 3000) do (
  for /f "tokens=5" %%a in ('netstat -aon ^| findstr :%%P ^| findstr LISTENING') do taskkill /F /PID %%a >nul 2>&1
)
start /B "" cmd /c "cd /d %~dp0task1-knowledge-brain && set PYTHONPATH=. && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001 > ..\task1.log 2>&1"
start /B "" cmd /c "cd /d %~dp0task2-inbox-agent && npx tsx src/server.ts > ..\task2.log 2>&1"
start /B "" cmd /c "cd /d %~dp0task3-meeting-to-scope && set PYTHONPATH=. && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8003 > ..\task3.log 2>&1"
start /B "" cmd /c "cd /d %~dp0frontend && ..\.venv\Scripts\python.exe -m http.server 3000 --bind 127.0.0.1 > ..\frontend.log 2>&1"
timeout /t 4 /nobreak >nul
start http://127.0.0.1:3000
echo Running! Logs saved to task1.log, task2.log, task3.log, frontend.log.
