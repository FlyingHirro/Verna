@echo off
setlocal
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "VERNA_PY=%~dp0..\.venv\Scripts\python.exe"
if defined VERNA_PYTHON set "VERNA_PY=%VERNA_PYTHON%"
"%VERNA_PY%" "%~dp0..\App\verna_cli.py" %*
exit /b %ERRORLEVEL%
