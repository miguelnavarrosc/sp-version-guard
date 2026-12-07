@echo off
setlocal EnableDelayedExpansion
cd /d "%~dp0"

title SP_System - Servidor Local (Laptop)
color 0B

echo.
echo ============================================================================
echo   PUCP - INSTITUTO PARA LA CALIDAD
echo   SP_System: Servidor Local (Tu Laptop como Servidor)
echo ============================================================================
echo.

:: 1. Verificar entorno virtual
if not exist ".venv\Scripts\activate.bat" (
    color 0C
    echo [ERROR] No se encontro el entorno virtual en .venv.
    echo Por favor ejecute primero: install_dependencies.bat
    echo.
    pause
    exit /b 1
)

:: 2. Activar entorno virtual
echo [*] Activando entorno virtual Python (.venv)...
call .venv\Scripts\activate.bat
if errorlevel 1 (
    color 0C
    echo [ERROR] Fallo al activar el entorno virtual.
    pause
    exit /b 1
)

:: 3. Obtener IP local dinámica de la máquina en la red actual
set LOCAL_IP=127.0.0.1
for /f "delims=" %%I in ('python scripts\get_local_ip.py 2^>nul') do set LOCAL_IP=%%I

:: 4. Variables de entorno para el servidor multihilo Waitress
set HOST=0.0.0.0
set PORT=5000
set DEBUG=False
set WAITRESS_THREADS=8
set DISPLAY_IP=%LOCAL_IP%

:: 5. Verificar base de datos SQLite
if not exist "data" mkdir data
if exist "data\sp_system.sqlite3" (
    echo [+] Base de datos SQLite verificada: data\sp_system.sqlite3
) else (
    echo [*] Advertencia: Base de datos no encontrada. Se creara e inicializara.
)

:: 6. Panel informativo claro para el usuario
echo.
echo ----------------------------------------------------------------------------
echo   TU LAPTOP ESTA OPERANDO COMO SERVIDOR LOCAL (Sincronizacion en Tiempo Real)
echo ----------------------------------------------------------------------------
echo   IP Local de tu Laptop:    %LOCAL_IP%
echo.
echo   COMO INGRESAR:
echo   - Desde ESTA LAPTOP:       http://127.0.0.1:5000/login
echo   - Desde OTRO EQUIPO (Red): http://%LOCAL_IP%:5000/login
echo.
echo   CREDENCIALES DE ACCESO:
echo   - Calidad - TI:            mnavarroi@calidadpucp.pe / admin123
echo   - Marketing:               marketing@calidadpucp.pe / marketing123
echo.
echo   --------------------------------------------------------------------------
echo   NOTA PARA CONECTAR OTROS DISPOSITIVOS:
echo   1. El otro equipo debe estar conectado a la MISMA RED WI-FI que tu laptop.
echo   2. Si el otro equipo no puede conectarse, permite el puerto 5000 ejecutando
echo      en PowerShell (como Administrador) este comando:
echo      netsh advfirewall firewall add rule name="SP_System 5000" dir=in action=allow protocol=TCP localport=5000
echo ----------------------------------------------------------------------------
echo.
echo [*] Servidor iniciado. Para detener presione Ctrl + C en esta ventana.
echo.

python run.py
if errorlevel 1 (
    color 0C
    echo.
    echo [ERROR] El servidor local se detuvo de forma inesperada.
    echo.
    pause
    exit /b 1
)
