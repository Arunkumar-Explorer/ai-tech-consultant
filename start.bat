@echo off
cd /d "%~dp0"
python -c "import fastapi,uvicorn,httpx,pydantic; assert pydantic.VERSION.startswith('2.')" >nul 2>&1
if not errorlevel 1 goto ready
if not exist .venv\Scripts\python.exe python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt || exit /b 1
.venv\Scripts\python.exe main.py
exit /b
:ready
python main.py
