@echo off
cd /d "%~dp0"
python run.py --app --lan
if errorlevel 1 (
    echo.
    echo No se pudo iniciar ControlWallet en modo Wi-Fi. Verifica que Python 3 este instalado.
    pause
)
