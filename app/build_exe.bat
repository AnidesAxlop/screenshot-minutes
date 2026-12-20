@echo off
rem Builds the EXE into app\dist (only when the code has changed).
python "%~dp0..\build.py" %*
pause
