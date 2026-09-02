"""
NetProbe - 扫描与探活引擎
- 网段资产测绘：ping 存活 + 端口指纹 + 自动分类 + 入库（后台线程，进度可查询）
- 资产探活：对已定义资产主动/周期 ping，记录在线离线变化
- 任务进度保存在服务端内存 + DB，前端轮询即可在刷新后续接
"""
import os
import re
import json
import sys
import socket
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
import ipaddress
import datetime as dt

import db
import rules

# 静默运行子进程：Windows 下避免每次 ping/arp 弹出控制台窗口（关键体验问题）
if sys.platform == 'win32':
    _SUBP_SILENT = {'creationflags': getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
else:
    _SUBP_SILENT = {}

# 设备指纹常用端口（聚焦常见设备类型）
COMMON_PORTS = [21, 22, 23, 25, 53, 80, 81, 88, 110, 135, 139, 143, 161, 389, 443,
                445, 465, 512, 513, 514, 587, 636, 808, 873, 902, 993, 995, 1080,
                1099, 1433, 1521, 2049, 2181, 3128, 3306, 3389, 3690, 4369, 5000,
                5432, 5500, 554, 5900, 5985, 5986, 6379, 7001, 7002, 8000, 8008,
                8009, 8080, 8081, 8443, 8888, 9000, 9042, 9090, 9200, 9300, 11211,
                27017, 50070]

TASKS = {}          # task_id -> dict
TASK_LOCK = threading.Lock()

# 离线报警事件（供前端实时弹窗）。模块级内存队列，进程内保留最近一段时间的离线发现。
OFFLINE_EVENTS = []          # list of dict: {seq, ip, device_type, hostname, name, ts}
OFFLINE_EVENTS_LOCK = threading.Lock()
_OFFLINE_SEQ = 0

# ---------------------------------------------------------------------------
# 任务进度
# ---------------------------------------------------------------------------
def _new_task(kind, total):
    import uuid
    tid = uuid.uuid4().hex
    t = {
        'id': tid, 'kind': kind, 'status': 'running',
        'total': total, 'current': 0, 'progress': 0,
        'started_at': db.now_iso(), 'finished_at': '', 'detail': json.dumps({'msg': '初始化...'}),
    }
    with TASK_LOCK:
        TASKS[tid] = t
    db.execute("INSERT INTO tasks(id,kind,status,total,current,progress,started_at,detail) "
               "VALUES(?,?,?,?,?,?,?,?)", (tid, kind, 'running', total, 0, 0, t['started_at'], t['detail']))
    return tid


def update_task(tid, current=None, progress=None, status=None, detail=None, total=None):
    with TASK_LOCK:
        t = TASKS.get(tid)
        if t is None:
            return
        if total is not None:
            t['total'] = total
        if current is not None:
            t['current'] = current
        if progress is not None:
            t['progress'] = progress
        if status is not None:
            t['status'] = status
            if status in ('done', 'error'):
                t['finished_at'] = db.now_iso()
        if detail is not None:
            t['detail'] = detail if isinstance(detail, str) else json.dumps(detail)
    db.execute("UPDATE tasks SET total=?,current=?,progress=?,status=?,finished_at=?,detail=? WHERE id=?",
               (t['total'], t['current'], t['progress'], t['status'], t.get('finished_at', ''), t['detail'], tid))


def get_task(tid):
    with TASK_LOCK:
        t = TASKS.get(tid)
    if t:
        return dict(t)
    row = db.qone("SELECT * FROM tasks WHERE id=?", (tid,))
    if row:
        d = dict(row)
        try:
            d['detail_obj'] = json.loads(d['detail']) if d['detail'] else {}
        except Exception:
            d['detail_obj'] = {}
        return d
    return None


# ---------------------------------------------------------------------------
# 离线报警事件（前端实时弹窗）
# ---------------------------------------------------------------------------
def push_offline_event(info):
    """记录一条『设备本次探活新发现离线』事件，供前端右侧弹窗报警。
    仅记录状态由在线/未知 -> 离线的变化；重复告警去抖交给前端。"""
    global _OFFLINE_SEQ
    with OFFLINE_EVENTS_LOCK:
        _OFFLINE_SEQ += 1
        ev = {
            'seq': _OFFLINE_SEQ,
            'ip': info.get('ip', '') or '',
            'device_type': info.get('device_type', '') or '未知',
            'hostname': info.get('hostname', '') or '',
            'name': info.get('name', '') or '',
            'ts': db.now_iso(),
        }
        OFFLINE_EVENTS.append(ev)
        # 控制内存增长：保留最近 200 条，丢弃 30 分钟前的旧事件
        if len(OFFLINE_EVENTS) > 200:
            OFFLINE_EVENTS[:] = OFFLINE_EVENTS[-200:]
        cutoff = (dt.datetime.now() - dt.timedelta(minutes=30)).strftime('%Y-%m-%d %H:%M:%S')
        while OFFLINE_EVENTS and OFFLINE_EVENTS[0]['ts'] < cutoff:
            OFFLINE_EVENTS.pop(0)
    return ev


def get_offline_events(since_seq=0):
    """返回 seq > since_seq 的事件及当前最新 seq，供前端轮询。"""
    with OFFLINE_EVENTS_LOCK:
        latest = _OFFLINE_SEQ
        evs = [dict(e) for e in OFFLINE_EVENTS if e['seq'] > since_seq]
    return latest, evs


# ---------------------------------------------------------------------------
# 网络工具
# ---------------------------------------------------------------------------
def expand_targets(spec):
    """解析目标表达式，返回 ip 列表。
    支持多种写法，且可任意用逗号 / 空格 / 换行混合分隔，方便人员操作：
      - CIDR：       192.168.1.0/24
      - 起止IP：     10.0.0.1-10.0.0.50
      - 单IP：       10.0.0.1
      - 逗号/换行拼接：192.168.1.0/24,10.0.0.1-10.0.0.50
    """
    ips = []
    # 任意非 IP 字符(逗号/空格/换行/分号/制表符)均可作为分隔符
    for raw in re.split(r'[\s,;]+', str(spec)):
        part = raw.strip()
        if not part:
            continue
        if '-' in part and '/' not in part:
            a, b = part.split('-', 1)
            try:
                s = int(ipaddress.ip_address(a))
                e = int(ipaddress.ip_address(b))
                for i in range(s, e + 1):
                    ips.append(str(ipaddress.ip_address(i)))
            except Exception:
                pass
        else:
            try:
                net = ipaddress.ip_network(part, strict=False)
                for h in net.hosts():
                    ips.append(str(h))
            except Exception:
                ips.append(part)
    # 去重保序
    seen, out = set(), []
    for ip in ips:
        if ip not in seen:
            seen.add(ip)
            out.append(ip)
    return out


def ping_ip(ip, timeout=400):
    """跨平台存活探测。
    Windows: ping -n 1 -w <ms>；Linux: ping -c 1 -W <s>。
    判定统一用小写 'ttl='（Windows/Linux 输出均含），并兼容中文 '回复来自'。
    ping 命令不可用（如精简容器）时回退到 TCP 端口探测。返回是否存活。
    超时从 600ms 降到 400ms、子进程超时 3s→2s，缩短大网段逐 IP 探测耗时。
    """
    try:
        if sys.platform == 'win32':
            out = subprocess.run(['ping', '-n', '1', '-w', str(timeout), ip],
                                 capture_output=True, text=True, errors='ignore',
                                 timeout=2, **_SUBP_SILENT)
        else:
            out = subprocess.run(['ping', '-c', '1', '-W', '1', ip],
                                 capture_output=True, text=True, errors='ignore', timeout=2)
        txt = (out.stdout + out.stderr).lower()
        if 'ttl=' in txt:
            return True
        if '回复来自' in txt and '无法访问' not in txt:
            return True
        if '1 received' in txt or '1 packets received' in txt:
            return True
        return False
    except Exception:
        # ping 不可用 → TCP 端口兜底（只要常见端口有响应即视为存活）
        try:
            return bool(quick_alive_check(ip))
        except Exception:
            return False


# 快速存活探测端口：当 ICMP 被禁用时，通过这些常见端口判断主机是否存活
QUICK_PORTS = [21, 22, 23, 80, 135, 139, 443, 445, 554, 800, 8000, 8080, 8443, 3389, 161]


def scan_ports(ip, ports=None, timeout=0.3, workers=24):
    """并发端口指纹：单 IP 内按端口维度并行探测，避免 77 端口串行累计（原 ~27s/IP）。
    超时 0.35s→0.3s，单 IP 端口扫描耗时降到约 0.3~1.7s，端口扫描阶段整体随网段规模线性扩展。
    """
    ports = ports or COMMON_PORTS
    open_ports = []

    def _probe(p):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            if s.connect_ex((ip, p)) == 0:
                return p
        except Exception:
            pass
        finally:
            try:
                s.close()
            except Exception:
                pass
        return None

    with ThreadPoolExecutor(max_workers=min(workers, len(ports) or 1)) as ex:
        for r in ex.map(_probe, ports):
            if r:
                open_ports.append(r)
    return open_ports


def quick_alive_check(ip, ports=QUICK_PORTS, timeout=0.25):
    """ICMP 不通时的存活兜底：对少量常见端口快速探测，返回开放端口列表（空表示未存活）。"""
    open_ports = []
    for p in ports:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(timeout)
            if s.connect_ex((ip, p)) == 0:
                open_ports.append(p)
            s.close()
        except Exception:
            pass
    return open_ports


_BANNER_PORTS = {80: 'http', 8080: 'http', 8000: 'http', 8008: 'http', 8888: 'http',
                 8443: 'https', 443: 'https', 22: 'ssh', 21: 'ftp', 23: 'telnet',
                 3306: 'mysql', 5432: 'postgres', 6379: 'redis', 161: 'snmp'}


def grab_banner(ip, ports):
    banners = []
    for p in ports:
        if p not in _BANNER_PORTS:
            continue
        proto = _BANNER_PORTS[p]
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(0.8)
            s.connect((ip, p))
            if proto in ('http', 'https'):
                s.sendall(b"GET / HTTP/1.0\r\nHost: %s\r\n\r\n" % ip.encode())
            data = s.recv(512)
            s.close()
            txt = data.decode('utf-8', 'ignore').replace('\r', ' ').replace('\n', ' ').strip()
            if txt:
                banners.append('%d:%s' % (p, txt[:160]))
        except Exception:
            pass
    return ' | '.join(banners)


def get_mac(ip):
    try:
        out = subprocess.run(['arp', '-a'], capture_output=True, text=True, errors='ignore', timeout=5, **_SUBP_SILENT)
        for line in out.stdout.splitlines():
            if ip in line:
                m = re.search(r'([0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}'
                              r'[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2})', line)
                if m:
                    return m.group(1).upper()
    except Exception:
        pass
    return ''


def get_hostname(ip):
    try:
        socket.setdefaulttimeout(1.0)
        return socket.gethostbyaddr(ip)[0]
    except Exception:
        return ''


# ---------------------------------------------------------------------------
# 局域网真实性校验（防止网关 proxy-ARP 伪造回复产生"空资产"）
# ---------------------------------------------------------------------------
def get_local_subnets():
    """返回本机各网卡直连网段(ip_network 列表)，用于判断某 IP 是否在本机二层可达网段。"""
    nets = []
    try:
        out = subprocess.run(['ipconfig'], capture_output=True, text=True, errors='ignore',
                             timeout=10, **_SUBP_SILENT)
        cur = {}
        for line in out.stdout.splitlines():
            mip = re.search(r'IPv4[^:]*:\s*(\d+\.\d+\.\d+\.\d+)', line)
            msm = re.search(r'子网掩码[^:]*:\s*(\d+\.\d+\.\d+\.\d+)', line)
            if mip:
                cur['ip'] = mip.group(1)
            if msm:
                cur['sm'] = msm.group(1)
            if cur.get('ip') and cur.get('sm'):
                try:
                    nets.append(ipaddress.ip_network('%s/%s' % (cur['ip'], cur['sm']), strict=False))
                except Exception:
                    pass
                cur = {}
    except Exception:
        pass
    return nets


def get_gateway_info():
    """返回默认网关的 IP 集合与 MAC 集合（用于识别 proxy-ARP 伪造回复）。"""
    info = {'ips': set(), 'macs': set()}
    try:
        out = subprocess.run(['route', 'print', '0.0.0.0'], capture_output=True, text=True,
                             errors='ignore', timeout=10, **_SUBP_SILENT)
        for line in out.stdout.splitlines():
            if '0.0.0.0' in line:
                p = line.split()
                if len(p) >= 3 and re.match(r'\d+\.\d+\.\d+\.\d+', p[2]):
                    info['ips'].add(p[2])
        if info['ips']:
            arp = subprocess.run(['arp', '-a'], capture_output=True, text=True,
                                 errors='ignore', timeout=5, **_SUBP_SILENT)
            for line in arp.stdout.splitlines():
                p = line.split()
                if len(p) >= 2 and p[0] in info['ips']:
                    m = re.search(r'([0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}'
                                  r'[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2})', p[1])
                    if m:
                        info['macs'].add(m.group(1).upper())
    except Exception:
        pass
    return info


def arp_table():
    """一次读取整张 ARP 缓存，返回 {ip: mac}。比逐个 arp -a 高效。"""
    m = {}
    try:
        out = subprocess.run(['arp', '-a'], capture_output=True, text=True,
                             errors='ignore', timeout=5, **_SUBP_SILENT)
        for line in out.stdout.splitlines():
            p = line.split()
            if len(p) >= 2 and re.match(r'\d+\.\d+\.\d+\.\d+', p[0]):
                mm = re.search(r'([0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}'
                               r'[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2}[-:][0-9A-Fa-f]{2})', p[1])
                if mm:
                    m[p[0]] = mm.group(1).upper()
    except Exception:
        pass
    return m


def _is_real_host(ip, mac, local_subnets, gw):
    """判断扫描命中的 IP 是否为真实主机（而非网关 proxy-ARP 伪造）。

    规则：
      - 非本机直连网段：ICMP/端口探测结果可信，直接视为真实主机；
      - 网关自身 IP：真实设备，保留；
      - 本机直连网段但无 MAC（ARP 无人应答）或 MAC 即网关 MAC：属于伪造回复，判为假存活。
    """
    if ip in gw['ips']:
        return True
    try:
        addr = ipaddress.ip_address(ip)
    except Exception:
        return True
    in_local = any(addr in n for n in local_subnets)
    if not in_local:
        return True
    if not mac or mac in gw['macs']:
        return False
    return True


# ---------------------------------------------------------------------------
# 资产入库
# ---------------------------------------------------------------------------
def upsert_asset(scan, location_id=None):
    ip = scan['ip']
    existing = db.qone("SELECT * FROM assets WHERE ip=?", (ip,))
    if existing:
        # 已存在：更新存活/端口，仅当非手动分类时刷新类型
        upd = {
            'mac': scan.get('mac') or existing['mac'],
            'hostname': scan.get('hostname') or existing['hostname'],
            'open_ports': json.dumps(scan.get('open_ports', [])),
            'banner': scan.get('banner', ''),
            'status': 'online',
            'last_probe': db.now_iso(),
            'last_seen': db.now_iso(),
            'updated_at': db.now_iso(),
        }
        # 自动区域划分：资产尚无安装位置时，优先用扫描指定的位置，否则按网段规则自动归属
        # （不覆盖用户手动设置的位置）
        if existing['location_id'] in (None, 0, ''):
            seg_loc = rules.match_segment_rule(ip).get('location_id')
            auto_loc = location_id or seg_loc
            if auto_loc:
                upd['location_id'] = auto_loc
        if existing['confidence'] != 'manual':
            ac = rules.apply_auto_classification(scan)
            upd['device_type'] = ac['device_type']
            upd['confidence'] = ac['confidence']
            upd['segment_label'] = ac['segment_label']
        else:
            upd['segment_label'] = existing['segment_label'] or rules.classify_segment(ip)
        sett = ','.join('%s=?' % k for k in upd)
        db.execute("UPDATE assets SET %s WHERE ip=?" % sett, list(upd.values()) + [ip])
        return db.qone("SELECT * FROM assets WHERE ip=?", (ip,)), False
    else:
        ac = rules.apply_auto_classification(scan)
        ts = db.now_iso()
        # 新资产：位置优先用扫描指定，否则按网段规则自动划分
        final_loc = location_id or ac.get('segment_location_id')
        db.execute(
            "INSERT INTO assets(ip,mac,hostname,device_type,confidence,open_ports,banner,"
            "status,last_probe,first_seen,last_seen,source,segment_label,location_id,created_at,updated_at) "
            "VALUES(?,?,?,?,?,?,?,'online',?,?,?, 'scan',?,?,?,?)",
            (ip, scan.get('mac', ''), scan.get('hostname', ''), ac['device_type'], ac['confidence'],
             json.dumps(scan.get('open_ports', [])), scan.get('banner', ''), ts, ts, ts,
             ac['segment_label'], final_loc, ts, ts))
        return db.qone("SELECT * FROM assets WHERE ip=?", (ip,)), True


# ---------------------------------------------------------------------------
# 网段测绘（后台，并发）
# ---------------------------------------------------------------------------
def _scan_one(ip, port_fallback, mac_map):
    """并发阶段：仅做存活+端口探测，返回候选 dict（不含 MAC 校验/主机名）。
    未存活返回 None。
    优化：若 IP 已存在于预取的 ARP 表（有 MAC），直接判存活，省去每次启动 ping 子进程——
    这是大网段"700 与 40 个 IP 一样快"的关键修复点（离线 IP 仍走 ping，但有 MAC 的秒级判定）。
    """
    mac = mac_map.get(ip, '') if mac_map else ''
    alive_host = bool(mac)
    if not alive_host:
        alive_host = ping_ip(ip)
    ports = []
    if alive_host:
        ports = scan_ports(ip)
    elif port_fallback:
        # ICMP 被禁用时的存活兜底：端口探活
        if quick_alive_check(ip):
            alive_host = True
            ports = scan_ports(ip)  # 命中后再做完整指纹
    if alive_host:
        return {'ip': ip, 'open_ports': ports, 'banner': '', 'mac': mac, 'hostname': ''}
    return None


def _network_scan_worker(subnets, task_id, username, port_fallback=True, location_id=None):
    try:
        ips = expand_targets(','.join(subnets))
        total = len(ips)
        update_task(task_id, total=total)
        db.log_run('INFO', '开始资产测绘，目标网段 %s，共 %d 个IP，端口兜底=%s' % (','.join(subnets), total, port_fallback))

        # 预取 ARP 表：已解析出 MAC 的 IP 直接判定存活，避免逐个启动 ping 子进程（大网段关键优化）
        try:
            pre_mac = arp_table()
        except Exception:
            pre_mac = {}

        # ---- 阶段一：并发存活探测 + 端口指纹 ----
        candidates = []
        current = 0
        lock = threading.Lock()
        alive_tmp = 0
        # 并发度随网段规模自适应（小网段 40，大网段最多 160），保证吞吐线性扩展
        maxw = min(160, max(40, total))
        with ThreadPoolExecutor(max_workers=maxw) as ex:
            futs = [ex.submit(_scan_one, ip, port_fallback, pre_mac) for ip in ips]
            for f in as_completed(futs):
                res = f.result()
                if res:
                    candidates.append(res)
                    with lock:
                        alive_tmp += 1
                with lock:
                    current += 1
                    prog = int(current / total * 100) if total else 100
                    update_task(task_id, current=current, progress=prog,
                                detail=json.dumps({'msg': '存活探测 %d/%d，命中 %d' % (current, total, alive_tmp),
                                                   'alive': alive_tmp, 'new': 0}))

        # ---- 阶段二：严格校验，剔除网关 proxy-ARP 伪造的"空资产" ----
        local_subnets = get_local_subnets()
        gw = get_gateway_info()
        mac_map = arp_table()
        confirmed, dropped = [], []
        for r in candidates:
            ip = r['ip']
            mac = mac_map.get(ip, '')
            if not _is_real_host(ip, mac, local_subnets, gw):
                dropped.append(ip)
                continue
            r['mac'] = mac
            r['banner'] = grab_banner(ip, r['open_ports']) if r['open_ports'] else ''
            r['hostname'] = get_hostname(ip)
            confirmed.append(r)

        # ---- 入库 / 校验剔除：把已存在的扫描类假资产置为离线 ----
        alive = 0
        new_count = 0
        for r in confirmed:
            _, is_new = upsert_asset(r, location_id)
            alive += 1
            if is_new:
                new_count += 1
        if dropped:
            rows = db.q("SELECT id,ip,source FROM assets WHERE ip IN (%s)"
                        % ','.join('?' * len(dropped)), dropped)
            for a in rows:
                if a['source'] == 'scan':
                    db.execute("UPDATE assets SET status='offline',updated_at=? WHERE id=?",
                               (db.now_iso(), a['id']))
            db.log_run('INFO', '校验剔除 %d 个空资产(网关/proxy-ARP 伪造): %s'
                       % (len(dropped), ','.join(dropped[:20])))

        update_task(task_id, current=total, progress=100, status='done',
                    detail=json.dumps({'msg': '测绘完成，存活 %d，新增 %d，剔除空资产 %d' % (alive, new_count, len(dropped)),
                                       'alive': alive, 'new': new_count, 'dropped': len(dropped)}))
        db.log_operation(username, '资产测绘', ','.join(subnets), '存活%d 新增%d 剔除%d' % (alive, new_count, len(dropped)))
        db.log_run('INFO', '资产测绘完成，存活 %d，新增 %d，剔除空资产 %d' % (alive, new_count, len(dropped)))
    except Exception as e:
        db.log_run('ERROR', '资产测绘异常: %s' % e)
        update_task(task_id, status='error', detail=json.dumps({'msg': '异常: %s' % e}))


def start_network_scan(subnets, username='system', port_fallback=True, location_id=None):
    tid = _new_task('network_scan', 1)
    t = threading.Thread(target=_network_scan_worker, args=(subnets, tid, username, port_fallback, location_id), daemon=True)
    t.start()
    return tid


# ---------------------------------------------------------------------------
# 资产探活（后台）
# ---------------------------------------------------------------------------
def _probe_worker(asset_ids, task_id, username):
    try:
        rows = db.q("SELECT * FROM assets WHERE id IN (%s)" % ','.join('?' * len(asset_ids)), asset_ids) \
            if asset_ids else []
        total = len(rows)
        update_task(task_id, total=total)
        current = 0
        offline = 0
        online = 0
        offline_details = []
        ts_now = db.now_iso()
        for a in rows:
            current += 1
            ok = ping_ip(a['ip'])
            new_status = 'online' if ok else 'offline'
            if new_status == 'offline':
                offline += 1
                offline_details.append('%s 离线 %s' % (a['ip'], ts_now))
            else:
                online += 1
            changed = a['status'] != new_status
            # 在线时同步刷新 last_seen，保证“最后在线”列实时更新
            if new_status == 'online':
                db.execute("UPDATE assets SET status=?,last_probe=?,last_seen=? WHERE id=?",
                           (new_status, ts_now, ts_now, a['id']))
            else:
                db.execute("UPDATE assets SET status=?,last_probe=? WHERE id=?",
                           (new_status, ts_now, a['id']))
            db.log_probe(a['id'], a['ip'], new_status, '主动探活' if not changed else '状态变化')
            if changed:
                db.log_operation(username, '探活状态变化', a['ip'], '%s -> %s' % (a['status'], new_status))
                # 本次探活新发现离线：记录事件，触发前端右侧报警弹窗（3 秒）
                if new_status == 'offline':
                    push_offline_event({'ip': a['ip'], 'device_type': a['device_type'],
                                        'hostname': a['hostname'], 'name': a['name']})
            prog = int(current / total * 100) if total else 100
            update_task(task_id, current=current, progress=prog,
                        detail=json.dumps({'msg': '探活 %d/%d，在线 %d 离线 %d' % (current, total, online, offline),
                                           'online': online, 'offline': offline}))
        update_task(task_id, current=total, progress=100, status='done',
                    detail=json.dumps({'msg': '探活完成，在线 %d 离线 %d' % (online, offline),
                                       'online': online, 'offline': offline}))
        db.log_run('INFO', '资产探活完成，在线 %d 离线 %d' % (online, offline))
        if offline_details:
            db.log_run('INFO', '离线资产明细：\n' + '\n'.join(offline_details))
    except Exception as e:
        db.log_run('ERROR', '资产探活异常: %s' % e)
        update_task(task_id, status='error', detail=json.dumps({'msg': '异常: %s' % e}))


def start_asset_probe(asset_ids, username='system'):
    tid = _new_task('asset_probe', len(asset_ids))
    t = threading.Thread(target=_probe_worker, args=(asset_ids, tid, username), daemon=True)
    t.start()
    return tid


def asset_ids_for_probe(subnets):
    """根据网段表达式返回需要探活的资产 id 列表；subnets 为空/['all'] 表示全部资产。"""
    if not subnets or subnets == ['all'] or subnets == ['']:
        rows = db.q("SELECT id FROM assets")
        return [r['id'] for r in rows]
    ips = set(expand_targets(','.join(subnets)))
    if not ips:
        return []
    rows = db.q("SELECT id,ip FROM assets")
    return [r['id'] for r in rows if r['ip'] in ips]


# ---------------------------------------------------------------------------
# 周期探活调度（被 scheduler 每分钟触发）
# ---------------------------------------------------------------------------
def run_due_probes():
    """扫描到期需探活的资产并批量探活（每次最多一批）。"""
    now = dt.datetime.now()
    due = db.q("SELECT id FROM assets WHERE probe_mode<>'off' AND (next_probe IS NULL OR next_probe<=?)",
               (now.strftime('%Y-%m-%d %H:%M:%S'),))
    ids = [r['id'] for r in due]
    if not ids:
        return None
    # 重新计算下次探活时间
    for a in db.q("SELECT * FROM assets WHERE id IN (%s)" % ','.join('?' * len(ids)), ids):
        nxt = _next_probe_time(a, now)
        db.execute("UPDATE assets SET next_probe=? WHERE id=?", (nxt, a['id']))
    return start_asset_probe(ids, username='scheduler')


def _next_probe_time(a, now):
    mode = a['probe_mode']
    try:
        if mode == 'minutes' and a['probe_minutes']:
            return (now + dt.timedelta(minutes=int(a['probe_minutes']))).strftime('%Y-%m-%d %H:%M:%S')
        if mode == 'hours' and a['probe_hours']:
            return (now + dt.timedelta(hours=int(a['probe_hours']))).strftime('%Y-%m-%d %H:%M:%S')
        if mode == 'daily' and a['probe_time']:
            t = dt.datetime.strptime(a['probe_time'], '%H:%M').replace(
                year=now.year, month=now.month, day=now.day)
            if t <= now:
                t += dt.timedelta(days=1)
            return t.strftime('%Y-%m-%d %H:%M:%S')
    except Exception:
        pass
    return (now + dt.timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
