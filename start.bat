@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1

set "T2TPACKER_PYTHON=python.exe"
set "T2TPACKER_PYTHON_ARGS="
if exist ".venv\Scripts\python.exe" (
    set "T2TPACKER_PYTHON=.venv\Scripts\python.exe"
) else (
    where py.exe >nul 2>&1
    if not errorlevel 1 (
        set "T2TPACKER_PYTHON=py.exe"
        set "T2TPACKER_PYTHON_ARGS=-3"
    )
)

"%T2TPACKER_PYTHON%" %T2TPACKER_PYTHON_ARGS% -m t2tpacker %*
set "T2TPACKER_EXIT_CODE=%ERRORLEVEL%"
popd
if "%~1"=="" if not "%T2TPACKER_EXIT_CODE%"=="0" if not "%T2TPACKER_EXIT_CODE%"=="130" pause
exit /b %T2TPACKER_EXIT_CODE%
