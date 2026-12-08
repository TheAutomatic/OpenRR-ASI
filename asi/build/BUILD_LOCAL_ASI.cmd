@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0..\.."
echo [OtterRR] Building OtterRR.asi via WSL...
wsl bash asi/build/build_asi.sh %*
set "BUILD_RESULT=%ERRORLEVEL%"
echo.
if "%BUILD_RESULT%"=="0" (
    echo [OtterRR] Build succeeded.
    echo   ASI plugin : "%CD%\build\asi\stage\OptiScaler\plugins\OtterRR.asi"
    echo   Config INI : "%CD%\build\asi\stage\OtterRR.ini"
    echo   Shaders    : "%CD%\build\asi\stage\OtterRR\shaders"
    echo   Release ZIP: "%CD%\dist\"
) else (
    echo [OtterRR] Build failed with exit code %BUILD_RESULT%.
)
echo.
pause
exit /b %BUILD_RESULT%
