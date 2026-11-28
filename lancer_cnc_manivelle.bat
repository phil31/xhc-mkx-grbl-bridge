@echo off
chcp 65001 >nul
cd /d "%~dp0"

set TCP_PORT=2323
set BIND_IP=0.0.0.0

echo === Passerelle gSender - XHC MKX (Ethernet) + manivelle HB04 ===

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
    echo Mach3 est ouvert : fermeture pour liberer la carte et la manivelle...
    taskkill /IM Mach3.exe /F >nul
    timeout /t 2 >nul
)

echo.
echo Dans gSender, connecte-toi en TCP sur cette machine, port %TCP_PORT%.
echo Manivelle : roue active seulement machine a l'arret ; pendant un usinage,
echo seul le bouton d'arret d'urgence est pris en compte.
echo Arret d'urgence CABLE a portee de main.
echo.

rem Passerelle lancee en priorite Haute (evite les saccades quand le PC est charge)
start "" /b /high /wait python grbl_bridge_manivelle.py --bind %BIND_IP% --tcp-port %TCP_PORT%

echo.
echo La passerelle s'est arretee.
pause
