@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  python -m venv .venv || goto problem
  .venv\Scripts\python.exe -m pip install -r requirements.txt || goto problem
)
if not exist ".env" (
  .venv\Scripts\python.exe setup_local.py || goto problem
)
.venv\Scripts\python.exe init_db.py || goto problem
echo Open http://127.0.0.1:5055 in your browser. Close this window to stop.
.venv\Scripts\waitress-serve.exe --listen=127.0.0.1:5055 --call app:create_app
:problem
pause
