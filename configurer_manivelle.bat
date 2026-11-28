@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import hid" >nul 2>&1
if errorlevel 1 python -m pip install hidapi
start "" pythonw configurer_manivelle.py
