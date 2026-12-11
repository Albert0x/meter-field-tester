@echo off
chcp 65001 >nul
rem 打包为单文件 exe，输出到 dist\电表调试工具.exe（需先 uv sync）
cd /d "%~dp0"
uv run pyinstaller --noconfirm --onefile --windowed --name 电表调试工具 --add-data "dlt645_tester/profiles;dlt645_tester/profiles" --distpath dist --workpath build launcher.py
if errorlevel 1 pause
