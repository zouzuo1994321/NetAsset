@echo off
REM NetAsset 重新打包脚本（需先安装依赖）
setlocal
set VENV=C:\Users\Zero\.workbuddy\binaries\python\envs\default
set PY=%VENV%\Scripts\python.exe
if not exist "%PY%" (
  echo 未找到虚拟环境，请先创建: %PY%
  pause & exit /b 1
)
cd /d %~dp0
"%VENV%\Scripts\pyinstaller.exe" --onefile --noconsole --name NetAsset ^
  --add-data "netprobe/templates;templates" --add-data "netprobe/static;static" ^
  --icon "logo.ico" ^
  --hidden-import apscheduler --hidden-import openpyxl --distpath dist netprobe/app.py
echo.
echo 打包完成，产物在 dist\NetAsset.exe
pause
