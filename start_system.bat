@echo off
setlocal

:: 1. Posicionarse en el directorio del script
cd /d "%~dp0"

title SP_System - Monitor de Almacenamiento SharePoint (Calidad - TI)
color 0A

echo.
echo ============================================================================
echo   PUCP - INSTITUTO PARA LA CALIDAD
echo   SP_System: Monitor Reactivo de Almacenamiento SharePoint (EDA)
echo ============================================================================
echo.

:: 2. Verificar existencia del entorno virtual
if not exist ".venv\Scripts\activate.bat" goto :err_no_venv

:: 3. Activar entorno virtual
echo [*] Activando entorno virtual Python (.venv)...
call .venv\Scripts\activate.bat
if errorlevel 1 goto :err_activate

:: 4. Verificar ejecutable de Python
python --version >nul 2>&1
if errorlevel 1 goto :err_no_python

:: 5. Verificar directorio data y base de datos SQLite
if not exist "data" mkdir data

if exist "data\sp_system.sqlite3" (
    echo [+] Base de datos SQLite verificada: data\sp_system.sqlite3
) else (
    echo [*] Base de datos no existe aun; sera inicializada en el primer arranque.
)

:: 6. Mostrar panel informativo y credenciales
echo.
echo ----------------------------------------------------------------------------
echo   INFORMACION DE ACCESO AL SISTEMA:
echo   - URL de Acceso:          http://127.0.0.1:5000/login
echo.
echo   - Credenciales Calidad - TI:
echo     * Usuario:              mnavarroi@calidadpucp.pe
echo     * Contrasena:           admin123
echo     * Dashboard destino:    http://127.0.0.1:5000/dashboard/calidad-ti
echo.
echo   - Credenciales Marketing:
echo     * Usuario:              marketing@calidadpucp.pe
echo     * Contrasena:           marketing123
echo     * Dashboard destino:    http://127.0.0.1:5000/dashboard/marketing
echo.
echo   - Politica de Seguridad:  100%% Solo Lectura (GET) en Microsoft Graph
echo   - Arquitectura:           Event-Driven (SSE + Delta Sync + Webhooks)
echo ----------------------------------------------------------------------------
echo.
echo [*] Iniciando servidor SP_System...
echo     (El navegador se abrira limpiamente en el puerto disponible)
echo     (Para detener el servidor, presione Ctrl + C en esta ventana)
echo.

:: 7. Iniciar servidor principal de Flask
python run.py
if errorlevel 1 goto :err_runtime
goto :eof

:err_no_venv
color 0C
echo.
echo [ERROR] No se encontro el entorno virtual en .venv.
echo Por favor ejecute primero: install_dependencies.bat
echo.
pause
exit /b 1

:err_activate
color 0C
echo.
echo [ERROR] Fallo al activar el entorno virtual en .venv\Scripts\activate.bat.
echo.
pause
exit /b 1

:err_no_python
color 0C
echo.
echo [ERROR] No se pudo encontrar el interprete de Python en el entorno virtual.
echo.
pause
exit /b 1

:err_runtime
color 0C
echo.
echo [ERROR] El servidor SP_System se detuvo de forma inesperada.
echo.
pause
exit /b 1
