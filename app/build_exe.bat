@echo off
rem Builds the EXE into app\dist (only when the code has changed). To deploy: python ..\deploy.py
python "%~dp0..\deploy.py" --build-only --no-pause %*
pause
