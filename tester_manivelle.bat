@echo off
chcp 65001 >nul
cd /d "%~dp0"
python -c "import hid" >nul 2>&1
if errorlevel 1 python -m pip install hidapi
tasklist /FI "IMAGENAME eq Mach3.exe" | find /I "Mach3.exe" >nul
if not errorlevel 1 taskkill /IM Mach3.exe /F >nul
start "" pythonw configurer_manivelle.py --test
