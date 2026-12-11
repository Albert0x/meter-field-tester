@echo off
cd /d "%~dp0"
where uv >nul 2>nul
if %errorlevel%==0 (uv run python -m dlt645_tester) else (python -m dlt645_tester)
if errorlevel 1 pause
