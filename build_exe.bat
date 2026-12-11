@echo off
chcp 65001 >nul
rem 生成 Windows 目录版，程序与运行库均位于 dist\电表调试工具
cd /d "%~dp0"
uv run --locked pyinstaller --noconfirm --onedir --windowed --name 电表调试工具 --add-data "dlt645_tester/profiles;dlt645_tester/profiles" --distpath dist --workpath build launcher.py
if errorlevel 1 pause
