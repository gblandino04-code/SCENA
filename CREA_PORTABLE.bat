@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0"

title SCENA — Crea Versione Portable Windows

echo.
echo ========================================================================
echo   SCENA — Creazione Versione Portable Windows (.exe + .zip)
echo   Tutti i dati, moduli e impostazioni restano nella cartella SCENA_Data
echo ========================================================================
echo.

set "PY_CMD="
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3.12 --version >nul 2>nul
    if %ERRORLEVEL%==0 set "PY_CMD=py -3.12"
)

if "%PY_CMD%"=="" (
    where python >nul 2>nul
    if %ERRORLEVEL%==0 set "PY_CMD=python"
)

if "%PY_CMD%"=="" (
    echo [ERRORE] Python 3.12 non trovato nel PATH!
    echo Installa Python 3.12 e riprova.
    pause
    exit /b 1
)

echo Uso Python: %PY_CMD%
%PY_CMD% build_exe.py --portable-only --skip-pip %*
set "EXIT_CODE=%ERRORLEVEL%"

echo.
if not "%EXIT_CODE%"=="0" (
    echo [ERRORE] Creazione Portable interrotta con codice %EXIT_CODE%.
    pause
    exit /b %EXIT_CODE%
)

if exist "%~dp0release" (
    echo Apertura cartella release...
    explorer "%~dp0release"
)

echo Tutto pronto! Premi un tasto per chiudere.
pause >nul
endlocal
