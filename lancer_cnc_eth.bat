@echo off
chcp 65001 >nul
cd /d "%~dp0"

set TCP_PORT=2323
set BIND_IP=0.0.0.0

echo === Passerelle gSender - XHC MKX (Ethernet) ===

python --version >nul 2>&1
if errorlevel 1 (
    echo Python est introuvable. Installe-le depuis python.org en cochant "Add to PATH".
    pause
    exit /b 1
)

python -c "import hid" >nul 2>&1
if errorlevel 1 (
    echo Installation de hidapi...
    python -m pip install hidapi
)

tasklist /FI "IMAGENAME eq Mach3.exe" | find /I "Mach3.exe" >nul
if not errorlevel 1 (
    echo Mach3 est ouvert : fermeture pour liberer la carte...
    taskkill /IM Mach3.exe /F >nul
    timeout /t 2 >nul
)

echo.
echo Dans gSender, connecte-toi en TCP sur cette machine, port %TCP_PORT%.
echo (adresse IP locale de ce PC, pas un port COM)
echo Arret d'urgence a portee de main.
echo.

python grbl_bridge_eth.py --bind %BIND_IP% --tcp-port %TCP_PORT%

REM --- variantes, decommenter au besoin avec REM ou :: ---
REM python grbl_bridge_eth.py --bind 192.168.1.10 --tcp-port 2323
REM python grbl_bridge_eth.py --mode client --host 192.168.1.50 --tcp-port 2323
REM python grbl_bridge_eth.py --no-gui --tcp-port 2323

echo.
echo La passerelle s'est arretee.
pause
