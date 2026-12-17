@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not defined BILI_PYTHON set "BILI_PYTHON=python"
"%BILI_PYTHON%" -B bili_special_follow.py --yesterday --no-save --strict-push
exit /b %ERRORLEVEL%
