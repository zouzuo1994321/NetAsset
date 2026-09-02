"""
NetProbe - 数据库层
负责 SQLite 初始化、连接管理、通用读写辅助函数。
所有用户数据存放在 exe 同级的 data/ 目录，保证打包后持久化。
"""
import os
import sqlite3
import json
import threading
import datetime as dt

# ---------------------------------------------------------------------------
# 路径解析
# ---------------------------------------------------------------------------
def _base_dir():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


import sys  # noqa  (放后面避免影响上面的判断)
BASE_DIR = _base_dir()
# 允许通过环境变量 NETASSET_DATA_DIR 覆盖数据目录，便于 Docker 等容器场景
# 将 SQLite 数据库与报告统一存放到挂载卷（如 /app/data），保证持久化。
DATA_DIR = os.environ.get('NETASSET_DATA_DIR') or os.path.join(BASE_DIR, 'data')
os.makedirs(DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(DATA_DIR, 'netprobe.db')

_local = threading.local()


def conn():
    """每个线程独立连接，避免多线程写冲突。"""
    c = getattr(_local, 'conn', None)
    if c is None:
        c = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA foreign_keys=ON")
        _local.conn = c
    return c


def now_iso():
    return dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def today_str():
    return dt.datetime.now().strftime('%Y-%m-%d')


def week_start():
    d = dt.datetime.now()
    monday = d - dt.timedelta(days=d.weekday())
    return monday.strftime('%Y-%m-%d 00:00:00')


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------
def init_db():
    c = conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        salt TEXT NOT NULL,
        role TEXT DEFAULT 'admin',
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS assets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ip TEXT UNIQUE NOT NULL,
        mac TEXT,
        hostname TEXT,
        device_type TEXT DEFAULT '未分类',
        confidence TEXT DEFAULT 'unknown',
        open_ports TEXT,
        banner TEXT,
        vendor TEXT,
        status TEXT DEFAULT 'unknown',
        last_probe TEXT,
        first_seen TEXT,
        last_seen TEXT,
        source TEXT DEFAULT 'scan',
        name TEXT,
        asset_no TEXT,
        install_date TEXT,
        location_id INTEGER,
        location_text TEXT,
        use_dept TEXT,
        resp_dept TEXT,
        use_person TEXT,
        device_person TEXT,
        segment_label TEXT,
        probe_mode TEXT DEFAULT 'off',
        probe_minutes INTEGER,
        probe_hours INTEGER,
        probe_time TEXT,
        next_probe TEXT,
        notes TEXT,
        created_at TEXT,
        updated_at TEXT
    );

    CREATE TABLE IF NOT EXISTS locations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        parent_id INTEGER,
        sort INTEGER DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS classify_device_rule (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        enabled INTEGER DEFAULT 1,
        priority INTEGER DEFAULT 0,
        match_type TEXT,
        match_value TEXT,
        device_type TEXT,
        note TEXT
    );

    CREATE TABLE IF NOT EXISTS classify_segment_rule (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        enabled INTEGER DEFAULT 1,
        subnet TEXT,
        label TEXT,
        note TEXT,
        location_id INTEGER
    );

    CREATE TABLE IF NOT EXISTS schedules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT,
        enabled INTEGER DEFAULT 1,
        kind TEXT DEFAULT 'network_scan',
        subnet TEXT,
        freq TEXT,
        time TEXT,
        weekday INTEGER,
        day INTEGER,
        interval_val INTEGER DEFAULT 1,
        last_run TEXT,
        next_run TEXT,
        created_at TEXT
    );

    CREATE TABLE IF NOT EXISTS memo (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        mkey TEXT UNIQUE NOT NULL,
        content TEXT,
        updated_at TEXT
    );

    CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY,
        kind TEXT,
        status TEXT,
        total INTEGER DEFAULT 0,
        current INTEGER DEFAULT 0,
        progress INTEGER DEFAULT 0,
        started_at TEXT,
        finished_at TEXT,
        detail TEXT
    );

    CREATE TABLE IF NOT EXISTS logs_operation (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, username TEXT, action TEXT, target TEXT, detail TEXT
    );
    CREATE TABLE IF NOT EXISTS logs_login (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, username TEXT, ip TEXT, result TEXT, detail TEXT
    );
    CREATE TABLE IF NOT EXISTS logs_run (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, level TEXT, message TEXT
    );
    CREATE TABLE IF NOT EXISTS logs_probe (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts TEXT, asset_id INTEGER, ip TEXT, status TEXT, detail TEXT
    );
    CREATE TABLE IF NOT EXISTS settings (
        skey TEXT PRIMARY KEY,
        svalue TEXT
    );
    """)
    c.commit()
    # 兼容旧库：补充新字段（已存在的库不会因 CREATE IF NOT EXISTS 自动加列）
    for col, sqltype, table in (('interval_val', 'INTEGER DEFAULT 1', 'schedules'),
                                 ('location_id', 'INTEGER', 'classify_segment_rule')):
        try:
            c.execute("ALTER TABLE %s ADD COLUMN %s %s" % (table, col, sqltype))
        except Exception:
            pass
    _seed_defaults(c)
    c.commit()


def _seed_defaults(c):
    # 默认管理员
    if c.execute("SELECT 1 FROM users WHERE username='admin'").fetchone() is None:
        salt = os.urandom(8).hex()
        ph = _hash_pw('admin123', salt)
        c.execute("INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
                  ('admin', ph, salt, 'admin', now_iso()))

    # 默认设备类型规则
    def_rules = [
        ('RTSP视频流(554)', 'port', '554', '监控摄像机', '开放554端口，通常为监控摄像机'),
        ('DVR网页(8000)', 'port', '8000', '硬盘录像机', '开放8000端口，常见于硬盘录像机'),
        ('SNMP网管(161)', 'port', '161', '交换机', '开放SNMP，通常为网络设备/交换机'),
        ('SSH(22)', 'port', '22', '服务器', '开放SSH，倾向服务器'),
        ('RDP远程桌面(3389)', 'port', '3389', '工作站', '开放RDP，倾向Windows工作站/服务器'),
        ('SMB共享(445)', 'port', '445', '工作站', '开放SMB，倾向Windows主机'),
        ('Telnet+HTTP(门禁)', 'port', '23', '门禁控制器', '开放Telnet，可能为门禁/物联设备'),
    ]
    if c.execute("SELECT COUNT(*) FROM classify_device_rule").fetchone()[0] == 0:
        for name, mt, mv, dt_, note in def_rules:
            c.execute("INSERT INTO classify_device_rule(name,enabled,priority,match_type,match_value,device_type,note) VALUES(?,1,0,?,?,?,?)",
                      (name, mt, mv, dt_, note))

    # 默认位置树：楼栋 -> 房间
    if c.execute("SELECT COUNT(*) FROM locations").fetchone()[0] == 0:
        cur = c.execute("INSERT INTO locations(name,parent_id,sort) VALUES('总部大楼',0,0)")
        bid = cur.lastrowid
        for i, r in enumerate(['412房间', '421房间']):
            c.execute("INSERT INTO locations(name,parent_id,sort) VALUES(?,?,?)", (r, bid, i))


def _hash_pw(pw, salt):
    import hashlib
    return hashlib.sha256((salt + pw).encode('utf-8')).hexdigest()


def create_user(username, pw, role='operator'):
    salt = os.urandom(8).hex()
    ph = _hash_pw(pw, salt)
    c = conn()
    c.execute("INSERT INTO users(username,password_hash,salt,role,created_at) VALUES(?,?,?,?,?)",
              (username, ph, salt, role, now_iso()))
    c.commit()
    return c.execute("SELECT last_insert_rowid()").fetchone()[0]


# ---------------------------------------------------------------------------
# 通用读写
# ---------------------------------------------------------------------------
def q(sql, params=()):
    return conn().execute(sql, params).fetchall()


def qone(sql, params=()):
    return conn().execute(sql, params).fetchone()


def execute(sql, params=()):
    c = conn()
    c.execute(sql, params)
    c.commit()
    return c


def executemany(sql, seq):
    c = conn()
    c.executemany(sql, seq)
    c.commit()


def lastrowid():
    return conn().execute("SELECT last_insert_rowid()").fetchone()[0]


# ---------------------------------------------------------------------------
# 日志
# ---------------------------------------------------------------------------
def log_run(level, message):
    try:
        execute("INSERT INTO logs_run(ts,level,message) VALUES(?,?,?)", (now_iso(), level, message))
    except Exception:
        pass


def log_operation(username, action, target='', detail=''):
    try:
        execute("INSERT INTO logs_operation(ts,username,action,target,detail) VALUES(?,?,?,?,?)",
                (now_iso(), username, action, target, detail))
    except Exception:
        pass


def log_login(username, ip, result, detail=''):
    try:
        execute("INSERT INTO logs_login(ts,username,ip,result,detail) VALUES(?,?,?,?,?)",
                (now_iso(), username, ip, result, detail))
    except Exception:
        pass


def log_probe(asset_id, ip, status, detail=''):
    try:
        execute("INSERT INTO logs_probe(ts,asset_id,ip,status,detail) VALUES(?,?,?,?,?)",
                (now_iso(), asset_id, ip, status, detail))
    except Exception:
        pass


def purge_old_logs(keep_days=90):
    """清理超过 keep_days 天的日志，保证至少保留 90 天。"""
    try:
        cutoff = (dt.datetime.now() - dt.timedelta(days=keep_days)).strftime('%Y-%m-%d %H:%M:%S')
        for t in ('logs_operation', 'logs_login', 'logs_run', 'logs_probe'):
            execute("DELETE FROM %s WHERE ts < ?" % t, (cutoff,))
        log_run('INFO', '日志清理完成，保留>=%d天，截止%s' % (keep_days, cutoff))
    except Exception as e:
        log_run('ERROR', '日志清理失败: %s' % e)


def asset_to_dict(row):
    if row is None:
        return None
    d = dict(row)
    for k in ('open_ports',):
        if d.get(k):
            try:
                d[k] = json.loads(d[k])
            except Exception:
                pass
    return d


if __name__ == '__main__':
    init_db()
    print('DB initialized at', DB_PATH)
