"""
本机状态与流量监控（跨平台：Windows / Linux）。
- Windows：优先 PowerShell/CIM，回退 wmic / netstat。
- Linux（银河麒麟等）：读取 /proc/cpuinfo、/proc/meminfo、/proc/stat、CIM 不存在时读 /proc/uptime、/proc/net/dev。
结果带 3 秒缓存，降低轮询开销。
"""
import json
import os
import re
import sys
import time
import datetime as dt
import subprocess

IS_WIN = sys.platform == 'win32'

if IS_WIN:
    _SILENT = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
else:
    _SILENT = {}

_cache = {'ts': 0, 'data': None}
_net_prev = None   # (ts, sent_bytes, recv_bytes)
_cpu_prev = None   # (ts, total_ticks, idle_ticks)


# ---------------------------------------------------------------------------
# 公共子进程 + 解析
# ---------------------------------------------------------------------------
def _run(cmd, timeout=5):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors='ignore',
                             timeout=timeout, **_SILENT)
        return out.stdout or ''
    except Exception:
        return ''


def _read_proc(path):
    try:
        with open(path) as f:
            return f.read()
    except Exception:
        return ''


# ---------------------------------------------------------------------------
# Windows 实现
# ---------------------------------------------------------------------------
def _strip_bom(s):
    if s and s.startswith('\ufeff'):
        return s[1:]
    return s


def _ps_json(cmd):
    """执行 PowerShell 命令并返回 JSON 对象；失败返回 None。"""
    try:
        out = _run(['powershell', '-NoProfile', '-Command', cmd], timeout=5)
        out = _strip_bom(out).strip()
        if not out:
            return None
        # 修复 PowerShell ConvertTo-Json 对 DateTime 的 .NET Date 序列化（/ 被转义成 \/）
        out = re.sub(r'\\?/Date\((-?\d+)(?:[+-]\d+)?\)\\?/', lambda m: m.group(1), out)
        return json.loads(out)
    except Exception:
        return None


def _parse_date_ms(v):
    try:
        if isinstance(v, (int, float)):
            return dt.datetime.fromtimestamp(v / 1000)
        s = str(v).strip()
        m = re.search(r'^(\d{13,})$', s)
        if m:
            return dt.datetime.fromtimestamp(int(m.group(1)) / 1000)
        s = re.sub(r'Z$', '+00:00', s)
        return dt.datetime.fromisoformat(s)
    except Exception:
        return None


def _cpu_win():
    d = _ps_json('(Get-CimInstance -ClassName Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average')
    if isinstance(d, (int, float)) and d >= 0:
        return int(round(d))
    d = _ps_json('(Get-WmiObject -Class Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average')
    if isinstance(d, (int, float)) and d >= 0:
        return int(round(d))
    try:
        txt = _run(['wmic', 'cpu', 'get', 'loadpercentage'])
        nums = [int(x) for x in re.findall(r'\d+', txt)]
        if nums:
            return nums[-1]
    except Exception:
        pass
    return None


def _mem_win():
    d = _ps_json('Get-CimInstance -ClassName Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,MemoryUsed | ConvertTo-Json -Compress')
    if isinstance(d, dict):
        total = d.get('TotalVisibleMemorySize')
        used = d.get('MemoryUsed')
        if total and used is not None:
            total, used = int(total), int(used)
            return round(used / total * 100), total, total - used
    d = _ps_json('Get-CimInstance -ClassName Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,FreePhysicalMemory | ConvertTo-Json -Compress')
    if isinstance(d, dict):
        total = d.get('TotalVisibleMemorySize')
        free = d.get('FreePhysicalMemory')
        if total and free is not None:
            total, free = int(total), int(free)
            used = total - free
            return round(used / total * 100), total, free
    try:
        txt = _run(['wmic', 'OS', 'get', 'TotalVisibleMemorySize,FreePhysicalMemory', '/Value'])
        total = free = None
        for line in txt.splitlines():
            if 'TotalVisibleMemorySize' in line:
                m = re.search(r'(\d+)', line)
                if m:
                    total = int(m.group(1))
            elif 'FreePhysicalMemory' in line:
                m = re.search(r'(\d+)', line)
                if m:
                    free = int(m.group(1))
        if total and free is not None:
            used = total - free
            return round(used / total * 100), total, free
    except Exception:
        pass
    return None


def _boot_win():
    d = _ps_json('Get-CimInstance -ClassName Win32_OperatingSystem | Select-Object LastBootUpTime | ConvertTo-Json -Compress')
    if isinstance(d, dict):
        v = d.get('LastBootUpTime')
        if v:
            boot = _parse_date_ms(v)
            if boot:
                return boot
    try:
        txt = _run(['wmic', 'os', 'get', 'lastbootuptime'])
        m = re.search(r'(\d{14})', txt)
        if m:
            return dt.datetime.strptime(m.group(1), '%Y%m%d%H%M%S')
    except Exception:
        pass
    return None


def _net_sample_win():
    global _net_prev
    recv = sent = None
    try:
        d = _ps_json('Get-NetAdapterStatistics | Select-Object ReceivedBytes,SentBytes | ConvertTo-Json -Compress')
        if isinstance(d, dict):
            d = [d]
        if isinstance(d, list):
            recv = sum(int(x.get('ReceivedBytes') or 0) for x in d)
            sent = sum(int(x.get('SentBytes') or 0) for x in d)
    except Exception:
        pass
    if recv is None or sent is None:
        try:
            txt = _run(['netstat', '-e'])
            for line in txt.splitlines():
                if '已接收的字节' in line or ('Bytes' in line and '接收' in line):
                    nums = re.findall(r'\d+', line.replace(',', ''))
                    if len(nums) >= 2:
                        recv = int(nums[0])
                        sent = int(nums[1])
                        break
        except Exception:
            pass
    now = time.time()
    up = down = 0.0
    if recv is not None and sent is not None:
        if _net_prev:
            d = now - _net_prev[0]
            if d > 0.2:
                down = max(0.0, (recv - _net_prev[1]) / d)
                up = max(0.0, (sent - _net_prev[2]) / d)
        _net_prev = (now, recv, sent)
    return recv, sent, up, down


# ---------------------------------------------------------------------------
# Linux 实现（银河麒麟等标准 Linux，读取 /proc）
# ---------------------------------------------------------------------------
def _cpu_linux():
    global _cpu_prev
    try:
        for line in _read_proc('/proc/stat').splitlines():
            if line.startswith('cpu '):
                parts = [int(x) for x in line.split()[1:]]
                break
        else:
            return None
        now = time.time()
        total = sum(parts)
        idle = parts[3]
        if _cpu_prev:
            pt, ptotal, pidle = _cpu_prev
            dtotal = total - ptotal
            didle = idle - pidle
            dt_s = now - pt
            if dtotal > 0 and dt_s > 0:
                usage = (dtotal - didle) / dtotal * 100.0
                _cpu_prev = (now, total, idle)
                return int(round(usage))
        _cpu_prev = (now, total, idle)
        return None  # 首采样无增量，下一轮给出真实值
    except Exception:
        return None


def _mem_linux():
    try:
        info = {}
        for line in _read_proc('/proc/meminfo').splitlines():
            m = re.match(r'(\w+):\s+(\d+)\s*kB', line)
            if m:
                info[m.group(1)] = int(m.group(2))
        total = info.get('MemTotal')
        available = info.get('MemAvailable')
        if available is None:
            available = info.get('MemFree', 0) + info.get('Buffers', 0) + info.get('Cached', 0)
        if total and available is not None:
            used = total - available
            return round(used / total * 100), total, available
    except Exception:
        return None
    return None


def _boot_linux():
    try:
        up = float(_read_proc('/proc/uptime').split()[0])
        return dt.datetime.now() - dt.timedelta(seconds=up)
    except Exception:
        return None


def _net_sample_linux():
    global _net_prev
    recv = sent = 0
    try:
        for line in _read_proc('/proc/net/dev').splitlines():
            if ':' not in line:
                continue
            name, rest = line.split(':', 1)
            if name.strip() == 'lo':
                continue
            nums = [int(x) for x in rest.split()]
            if len(nums) >= 9:
                recv += nums[0]   # rx bytes
                sent += nums[8]   # tx bytes
    except Exception:
        recv = sent = None
    now = time.time()
    up = down = 0.0
    if recv is not None and sent is not None:
        if _net_prev:
            d = now - _net_prev[0]
            if d > 0.2:
                down = max(0.0, (recv - _net_prev[1]) / d)
                up = max(0.0, (sent - _net_prev[2]) / d)
        _net_prev = (now, recv, sent)
    return recv, sent, up, down


# ---------------------------------------------------------------------------
# 统一入口
# ---------------------------------------------------------------------------
def get_host_info():
    global _cache
    now = time.time()
    if _cache['data'] and now - _cache['ts'] < 3:
        data = dict(_cache['data'])
    else:
        if IS_WIN:
            cpu, mem, boot = _cpu_win(), _mem_win(), _boot_win()
        else:
            cpu, mem, boot = _cpu_linux(), _mem_linux(), _boot_linux()
        boot_str = ''
        uptime = ''
        if boot:
            boot_str = boot.strftime('%Y-%m-%d %H:%M:%S')
            delta = dt.datetime.now() - boot
            uptime = '%d天 %02d:%02d' % (delta.days, delta.seconds // 3600,
                                        (delta.seconds % 3600) // 60)
        data = {
            'cpu': cpu,
            'mem': mem[0] if mem else None,
            'mem_total_mb': (mem[1] // 1024) if mem else None,
            'mem_free_mb': (mem[2] // 1024) if mem else None,
            'boot_time': boot_str,
            'uptime': uptime,
        }
        _cache = {'ts': now, 'data': data}
    if IS_WIN:
        recv, sent, up, down = _net_sample_win()
    else:
        recv, sent, up, down = _net_sample_linux()
    data = dict(data)
    data['net_recv_total'] = recv
    data['net_sent_total'] = sent
    data['net_up'] = up
    data['net_down'] = down
    return data


if __name__ == '__main__':
    print(json.dumps(get_host_info(), ensure_ascii=False, indent=2, default=str))
