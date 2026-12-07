@echo off
setlocal enabledelayedexpansion

:: ============================================================================
:: SP_System - Instalador de Dependencias y Entorno Virtual
:: Pontificia Universidad Católica del Perú (PUCP) - Calidad - TI
:: ============================================================================

title SP_System - Instalador de Dependencias
color 0B

echo.
echo ============================================================================
echo   SP_System: Instalador de Entorno Virtual y Dependencias
echo   Pontificia Universidad Catolica del Peru (PUCP) - Calidad - TI
echo ============================================================================
echo.

:: 1. Posicionarse en el directorio raíz del script
cd /d "%~dp0"
echo [*] Directorio de instalacion: %CD%

:: 2. Verificar presencia de Python en el sistema
echo [*] Verificando instalacion de Python en el sistema...
set "PYTHON_CMD="

for /f "delims=" %%I in ('where python 2^>nul') do (
    if not defined PYTHON_CMD (
        "%%I" -c "print(1)" >nul 2>&1
        if !ERRORLEVEL! EQU 0 (
            set "PYTHON_CMD=%%I"
        )
    )
)

if not defined PYTHON_CMD (
    for /f "delims=" %%I in ('where py 2^>nul') do (
        if not defined PYTHON_CMD (
            "%%I" -3 -c "print(1)" >nul 2>&1
            if !ERRORLEVEL! EQU 0 (
                set "PYTHON_CMD=%%I -3"
            )
        )
    )
)

if not defined PYTHON_CMD (
    color 0C
    echo.
    echo [ERROR] No se encontro un interprete de Python 3 funcional en el sistema.
    echo Por favor instale Python 3.10 o superior desde https://www.python.org/
    echo Asegurese de marcar la casilla "Add Python to PATH" durante la instalacion.
    echo.
    pause
    exit /b 1
)

for /f "tokens=*" %%V in ('!PYTHON_CMD! --version 2^>^&1') do set "PY_VER=%%V"
echo [+] Interprete detectado: !PY_VER! (!PYTHON_CMD!)

:: 3. Verificar o crear entorno virtual .venv
if not exist ".venv\Scripts\activate.bat" (
    echo [*] Creando entorno virtual en .venv...
    %PYTHON_CMD% -m venv .venv
    if %ERRORLEVEL% NEQ 0 (
        color 0C
        echo.
        echo [ERROR] Error critico al crear el entorno virtual con %PYTHON_CMD% -m venv .venv.
        echo Verifique que el modulo venv este instalado y posea permisos de escritura.
        echo.
        pause
        exit /b 1
    )
    echo [+] Entorno virtual creado exitosamente.
) else (
    echo [+] Entorno virtual existente detectado en .venv.
)

:: 4. Activar entorno virtual
echo [*] Activando entorno virtual .venv...
call .venv\Scripts\activate.bat
if %ERRORLEVEL% NEQ 0 (
    color 0C
    echo.
    echo [ERROR] No se pudo activar el entorno virtual .venv\Scripts\activate.bat.
    echo.
    pause
    exit /b 1
)

:: 5. Actualizar pip e instalar requerimientos
echo [*] Actualizando pip a la ultima version...
python -m pip install --upgrade pip --quiet

if exist "requirements.txt" (
    echo [*] Instalando dependencias de requirements.txt...
    pip install -r requirements.txt
    if %ERRORLEVEL% NEQ 0 (
        color 0C
        echo.
        echo [ERROR] Ocurrio un error al instalar las dependencias con pip.
        echo Verifique su conexion a Internet y configuracion de proxy institucional.
        echo.
        pause
        exit /b 1
    )
    echo [+] Todas las dependencias se instalaron correctamente.
) else (
    echo [!] Advertencia: No se encontro el archivo requirements.txt.
)

:: 6. Asegurar existencia de directorio data
if not exist "data" (
    echo [*] Creando directorio de datos local 'data'...
    mkdir data
)

echo.
echo ============================================================================
echo   [OK] INSTALACION COMPLETADA EXITOSAMENTE
echo   El entorno esta listo para ejecutar SP_System.
echo   Haga doble clic en "start_system.bat" para iniciar la aplicacion.
echo ============================================================================
echo.
pause
