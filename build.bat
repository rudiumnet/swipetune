@echo off
rem Build the standalone SwipeTune.exe with PyInstaller.
rem   build.bat            one-file build  -> dist\SwipeTune.exe
rem   build.bat onedir     folder build    -> dist\SwipeTune\SwipeTune.exe (starts faster)
rem   build.bat notest     skip the test suite
setlocal
cd /d "%~dp0"

set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (
    where python >nul 2>nul && set "PY=python"
)
if not defined PY (
    echo Python 3.11 or newer is required. Get it from https://www.python.org/downloads/
    exit /b 1
)

set "SWIPETUNE_ONEDIR="
set "RUN_TESTS=1"
for %%A in (%*) do (
    if /i "%%A"=="onedir" set "SWIPETUNE_ONEDIR=1"
    if /i "%%A"=="notest" set "RUN_TESTS="
)

if not exist ".venv\Scripts\python.exe" (
    echo Creating virtual environment...
    %PY% -m venv .venv || goto :error
)
set "VPY=.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip >nul
echo Installing dependencies...
"%VPY%" -m pip install -r requirements.txt -r requirements-dev.txt || goto :error

if defined RUN_TESTS (
    echo Running tests...
    "%VPY%" -m pytest -q || goto :error
)

echo Building...
"%VPY%" -m PyInstaller --noconfirm --clean SwipeTune.spec || goto :error

if defined SWIPETUNE_ONEDIR (
    set "EXE=dist\SwipeTune\SwipeTune.exe"
) else (
    set "EXE=dist\SwipeTune.exe"
)

echo Checking that the build starts...
set "SMOKE_DIR=%TEMP%\SwipeTune-smoke-test"
if exist "%SMOKE_DIR%" rmdir /s /q "%SMOKE_DIR%"
start "" /wait "%EXE%" --smoke-test --data-dir "%SMOKE_DIR%"
if errorlevel 1 (
    echo The packaged app did not start correctly. See %SMOKE_DIR%\logs\swipetune.log
    goto :error
)
rmdir /s /q "%SMOKE_DIR%" >nul 2>nul

echo.
echo Done: %EXE%
exit /b 0

:error
echo.
echo Build failed.
exit /b 1
