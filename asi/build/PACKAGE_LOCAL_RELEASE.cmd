@echo off
setlocal
cd /d "%~dp0..\.."
echo [OtterRR] Packaging release archive from staged build...
python asi\build\package_release.py %*
set "PKG_RESULT=%ERRORLEVEL%"
echo.
if "%PKG_RESULT%"=="0" (
    echo [OtterRR] Release archive written under "%CD%\dist\"
) else (
    echo [OtterRR] Packaging failed with exit code %PKG_RESULT%.
)
exit /b %PKG_RESULT%
