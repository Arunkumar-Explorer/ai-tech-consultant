@echo off
echo Starting AI Tech Consultant Platform (Tasks 1, 2, 3 + Unified Frontend)...
start "Task 1 - Knowledge Brain (8001)" cmd /k "cd /d %~dp0task1-knowledge-brain && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8001"
start "Task 2 - Inbox Agent (8002)" cmd /k "cd /d %~dp0task2-inbox-agent && npx tsx src/server.ts"
start "Task 3 - Meeting to Scope (8003)" cmd /k "cd /d %~dp0task3-meeting-to-scope && ..\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8003"
start "Frontend Dashboard (3000)" cmd /k "cd /d %~dp0frontend && ..\.venv\Scripts\python.exe -m http.server 3000 --bind 127.0.0.1"
timeout /t 4 /nobreak >nul
start http://127.0.0.1:3000
echo All services launched! Open http://127.0.0.1:3000
