@echo off
chcp 936 >nul
REM NetAsset Docker build and save script
setlocal
cd /d %~dp0

echo [0/2] Checking Docker daemon ...
docker info >nul 2>&1
if errorlevel 1 (
    echo.
    echo [ERROR] Cannot connect to Docker daemon.
    echo   Docker Desktop is not running, or the Linux container engine is not ready.
    echo.
    echo How to fix:
    echo   1. Open "Docker Desktop" from the Start menu. Wait until the whale icon in
    echo      the system tray stops animating and shows "Docker Desktop is running".
    echo   2. Make sure Docker Desktop is in "Linux containers" mode (right-click the
    echo      tray icon - Switch to Linux containers), because this image uses a
    echo      Linux base (python:3.13-slim).
    echo   3. If you just started it, wait 10-30 seconds, then run this script again.
    echo.
    echo If the daemon still won't start, open Docker Desktop - Settings - Resources
    echo - WSL Integration, or run:  wsl --install
    echo.
    pause
    exit /b 1
)

echo [1/2] Building image netasset:latest ...
docker build -t netasset:latest .
if errorlevel 1 (
    echo.
    echo [ERROR] Build failed. Check network (need to pull python:3.13-slim) and the Dockerfile.
    pause
    exit /b 1
)

echo [2/2] Saving image to NetAsset-docker-image.tar ...
docker save -o NetAsset-docker-image.tar netasset:latest
if errorlevel 1 (
    echo.
    echo [ERROR] Save failed.
    pause
    exit /b 1
)

echo.
echo Done. Docker image archive:
echo   %CD%\NetAsset-docker-image.tar
echo.
echo Load and run on another machine:
echo   docker load -i NetAsset-docker-image.tar
echo   docker run -d -p 5000:5000 -v "%CD%\data:/app/data" --name netasset netasset:latest
echo.
pause
