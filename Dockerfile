# NetAsset Docker 镜像
# 注意：本应用原生面向 Windows 网络工具（arp/ipconfig/PowerShell/route/netstat 等）。
# Linux 容器内部分功能（本机状态、网段测绘、资产探活）可能不可用或返回空值，
# 但 Web 管理界面、规则配置、资产列表、报告导出等核心功能可正常运行。
FROM python:3.13-slim

WORKDIR /app

# 仅安装运行时依赖（PyInstaller 为 Windows 打包专用，镜像内不需要）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制应用源码（netprobe 为小写包名，保持不动以免破坏 import）
COPY netprobe/ ./netprobe/

# 数据统一写入 /app/data，并通过 volumes 挂载持久化
ENV NETASSET_HOST=0.0.0.0
ENV NETASSET_PORT=5000
ENV NETASSET_NO_BROWSER=1
ENV NETASSET_DATA_DIR=/app/data
RUN mkdir -p /app/data

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:5000/').status==200 else 1)" || exit 1

CMD ["python", "netprobe/app.py"]
