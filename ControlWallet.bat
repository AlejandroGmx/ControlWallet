@echo off
cd /d "%~dp0"
python run.py --app
if errorlevel 1 (
    echo.
    echo No se pudo iniciar ControlWallet. Verifica que Python 3 este instalado.
    pause
)
