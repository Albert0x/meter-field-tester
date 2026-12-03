@echo off
cd /d "%~dp0"
python -m dlt645_tester
if errorlevel 1 pause
