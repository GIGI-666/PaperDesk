@echo off
chcp 65001 >nul
rem 使用项目自带的虚拟环境启动 PaperDesk
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
    start "" ".venv\Scripts\pythonw.exe" -B -m 程序.litmgr
) else (
    echo 未找到 .venv 虚拟环境，请先运行：python -m venv .venv ^&^& .venv\Scripts\pip install -r requirements.txt
    pause
)
