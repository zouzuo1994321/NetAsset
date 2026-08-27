@echo off
chcp 936 >nul
REM NetAsset Docker build and save script
setlocal
cd /d %~dp0

echo [1/2] Building image netasset:latest ...
docker build -t netasset:latest .
if errorlevel 1 (
    echo Build failed. Please make sure Docker is running and network is OK.
    pause
    exit /b 1
)

echo [2/2] Saving image to NetAsset-docker-image.tar ...
docker save -o NetAsset-docker-image.tar netasset:latest
if errorlevel 1 (
    echo Save failed.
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
pause
