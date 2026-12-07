@echo off
setlocal
cd /d "%~dp0"

title SP_System - Servidor Produccion (192.168.227.108:5000)
color 0B

echo.
echo ============================================================================
echo   PUCP - INSTITUTO PARA LA CALIDAD
echo   SP_System: Servidor de Produccion (Waitress WSGI Server)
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

:: 3. Variables de entorno de producción
set HOST=0.0.0.0
set PORT=5000
set DEBUG=False
set WAITRESS_THREADS=8
set DISPLAY_IP=192.168.227.108

:: 4. Verificar base de datos
if not exist "data" mkdir data
if exist "data\sp_system.sqlite3" (
    echo [+] Base de datos SQLite verificada: data\sp_system.sqlite3
) else (
    echo [*] Advertencia: Base de datos no encontrada. Se creara e inicializara.
)

:: 5. Panel informativo
echo.
echo ----------------------------------------------------------------------------
echo   CONFIGURACION DE PRODUCCION:
echo   - Host de enlace:         0.0.0.0 (Todas las interfaces de red)
echo   - Puerto:                 5000
echo   - Hilos de atencion:      8 hilos concurrentes
echo   - URL de acceso Intranet: http://192.168.227.108:5000/login
echo   - URL de acceso Local:    http://127.0.0.1:5000/login
echo.
echo   - Credenciales Calidad - TI:
echo     * Usuario:              mnavarroi@calidadpucp.pe
echo     * Contrasena:           admin123
echo     * Dashboard:            http://192.168.227.108:5000/dashboard/calidad-ti
echo.
echo   - Credenciales Marketing:
echo     * Usuario:              marketing@calidadpucp.pe
echo     * Contrasena:           marketing123
echo     * Dashboard:            http://192.168.227.108:5000/dashboard/marketing
echo.
echo   - Modo Operativo:         100%% Solo Lectura (GET) en Microsoft Graph
echo   - Servidor WSGI:          Waitress Production Server
echo ----------------------------------------------------------------------------
echo.
echo [*] Iniciando servidor de produccion...
echo     (Para detener el servicio presione Ctrl + C)
echo.

python prod_server.py
if errorlevel 1 (
    color 0C
    echo.
    echo [ERROR] El servidor de produccion se detuvo de forma inesperada.
    echo.
    pause
    exit /b 1
)
