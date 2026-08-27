"""
本机状态与流量监控（Windows）。
优先使用 PowerShell/CIM 获取 CPU/内存/启动时间/网卡流量，
PowerShell 不可用时回退到 wmic/netstat。
结果带 3 秒缓存，降低轮询开销。
"""
import json
import os
import re
import sys
import time
import datetime as dt
import subprocess

if sys.platform == 'win32':
    _SILENT = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
else:
    _SILENT = {}

_cache = {'ts': 0, 'data': None}
_net_prev = None  # (ts, sent_bytes, recv_bytes)


def _run(cmd, timeout=5):
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, errors='ignore',
                           timeout=timeout, **_SILENT)
        return out.stdout or ''
    except Exception:
        return ''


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
        # 修复 PowerShell ConvertTo-Json 对 DateTime 的 .NET Date 序列化（JSON 中 / 被转义成 \/）
        out = re.sub(r'\\?/Date\((-?\d+)(?:[+-]\d+)?\)\\?/', lambda m: m.group(1), out)
        return json.loads(out)
    except Exception:
        return None


def _parse_date_ms(v):
    """把 /Date(ms)/ 或 ISO 字符串解析为 datetime。"""
    try:
        if isinstance(v, (int, float)):
            return dt.datetime.fromtimestamp(v / 1000)
        s = str(v).strip()
        m = re.search(r'^(\d{13,})$', s)
        if m:
            return dt.datetime.fromtimestamp(int(m.group(1)) / 1000)
        # ISO 格式：2026-08-26T10:36:05Z 或带 +08:00
        s = re.sub(r'Z$', '+00:00', s)
        return dt.datetime.fromisoformat(s)
    except Exception:
        return None


def _cpu():
    # 优先 PowerShell CIM
    d = _ps_json('(Get-CimInstance -ClassName Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average')
    if isinstance(d, (int, float)) and d >= 0:
        return int(round(d))
    d = _ps_json('(Get-WmiObject -Class Win32_Processor | Measure-Object -Property LoadPercentage -Average).Average')
    if isinstance(d, (int, float)) and d >= 0:
        return int(round(d))
    # 回退 wmic
    try:
        txt = _run(['wmic', 'cpu', 'get', 'loadpercentage'])
        nums = [int(x) for x in re.findall(r'\d+', txt)]
        if nums:
            return nums[-1]
    except Exception:
        pass
    return None


def _mem():
    # 优先 PowerShell CIM
    d = _ps_json('Get-CimInstance -ClassName Win32_OperatingSystem | Select-Object TotalVisibleMemorySize,FreePhysicalMemory | ConvertTo-Json -Compress')
    if isinstance(d, dict):
        total = d.get('TotalVisibleMemorySize')
        free = d.get('FreePhysicalMemory')
        if total and free is not None:
            total, free = int(total), int(free)
            used = total - free
            return round(used / total * 100), total, free
    # 回退 wmic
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


def _boot():
    # 优先 PowerShell CIM
    d = _ps_json('Get-CimInstance -ClassName Win32_OperatingSystem | Select-Object LastBootUpTime | ConvertTo-Json -Compress')
    if isinstance(d, dict):
        v = d.get('LastBootUpTime')
        if v:
            boot = _parse_date_ms(v)
            if boot:
                return boot
    # 回退 wmic
    try:
        txt = _run(['wmic', 'os', 'get', 'lastbootuptime'])
        m = re.search(r'(\d{14})', txt)
        if m:
            return dt.datetime.strptime(m.group(1), '%Y%m%d%H%M%S')
    except Exception:
        pass
    return None


def _net_sample():
    """返回 (recv_bytes, sent_bytes, up_bytes/s, down_bytes/s)。"""
    global _net_prev
    recv = sent = None
    # 优先 PowerShell Get-NetAdapterStatistics（汇总所有适配器）
    try:
        d = _ps_json('Get-NetAdapterStatistics | Select-Object ReceivedBytes,SentBytes | ConvertTo-Json -Compress')
        if isinstance(d, dict):
            d = [d]
        if isinstance(d, list):
            recv = sum(int(x.get('ReceivedBytes') or 0) for x in d)
            sent = sum(int(x.get('SentBytes') or 0) for x in d)
    except Exception:
        pass
    # 回退 netstat -e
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


def get_host_info():
    global _cache
    now = time.time()
    if _cache['data'] and now - _cache['ts'] < 3:
        data = dict(_cache['data'])
    else:
        cpu = _cpu()
        mem = _mem()
        boot = _boot()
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
    recv, sent, up, down = _net_sample()
    data = dict(data)
    data['net_recv_total'] = recv
    data['net_sent_total'] = sent
    data['net_up'] = up
    data['net_down'] = down
    return data


if __name__ == '__main__':
    print(json.dumps(get_host_info(), ensure_ascii=False, indent=2, default=str))
