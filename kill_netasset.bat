@echo off
:: NetAsset 进程终止脚本 (v2609020014)
:: 双击运行即可强制结束正在运行的 NetAsset.exe（关闭网页不影响后台进程）
taskkill /IM NetAsset.exe /F
if errorlevel 1 (
  echo 未发现正在运行的 NetAsset.exe 进程。
) else (
  echo 已终止 NetAsset.exe 进程。
)
timeout /t 2 >nul
