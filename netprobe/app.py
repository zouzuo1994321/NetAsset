"""
NetProbe - 主程序 / Web 服务 / 打包入口
提供 REST API + 单页前端。所有任务在服务端后台线程运行，进度存服务端，
前端轮询即可在刷新后续接，不受页面刷新影响。
"""
import os
import sys
import re
import json
import ipaddress
import hashlib
import webbrowser
import threading
import mimetypes

from flask import (Flask, request, jsonify, session, send_file,
                   send_from_directory)
import db
import engine
import rules
import reports
import scheduler
import hostinfo
import lic
import authmgr

# ---------------------------------------------------------------------------
# 资源路径（兼容 PyInstaller 单文件）
# ---------------------------------------------------------------------------
def resource_path(rel):
    base = getattr(sys, '_MEIPASS', os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


TEMPLATE_DIR = resource_path('templates')
STATIC_DIR = resource_path('static')

app = Flask(__name__, template_folder=TEMPLATE_DIR, static_folder=STATIC_DIR,
            static_url_path='/static')

# 版本号规则：YYMMDD + 当日迭代次数(4位)。例 2026-08-27 第1次迭代 => 2608270001
# 后续每次迭代请递增末4位；Windows exe 与 Docker 镜像同源，版本号两端一致。
VERSION = '2609020014'
_SECRET_PATH = os.path.join(db.DATA_DIR, '.secret')
if not os.path.exists(_SECRET_PATH):
    with open(_SECRET_PATH, 'w') as f:
        f.write(os.urandom(24).hex())
app.secret_key = open(_SECRET_PATH).read()
# 会话持久化：避免频繁重新登录（本地单用户工具，7 天内免登录）
from datetime import timedelta
app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=7)


def current_user():
    return session.get('user', 'system')


def _is_admin():
    u = session.get('user')
    if not u:
        return False
    row = db.qone("SELECT role FROM users WHERE username=?", (u,))
    return bool(row and row['role'] == 'admin')


# ---------------------------------------------------------------------------
# 鉴权
# ---------------------------------------------------------------------------
@app.before_request
def auth_guard():
    # 公开接口（无需登录）：登录、版本、授权状态/激活/特征码/删除授权
    _PUBLIC = ('/api/login', '/api/version', '/api/logo',
               '/api/auth/feature-code', '/api/auth/feature-code/regenerate',
               '/api/auth/status', '/api/auth/activate',
               '/api/auth/deactivate')
    if request.path.startswith('/api/') and request.path not in _PUBLIC:
        if not session.get('user'):
            return jsonify({'error': 'unauthorized'}), 401


@app.route('/api/login', methods=['POST'])
def api_login():
    data = request.get_json(force=True, silent=True) or {}
    user = (data.get('username') or '').strip()
    pw = data.get('password') or ''
    ip = request.remote_addr
    row = db.qone("SELECT * FROM users WHERE username=?", (user,))
    ok = False
    if row:
        import hashlib
        ph = hashlib.sha256((row['salt'] + pw).encode()).hexdigest()
        ok = (ph == row['password_hash'])
    if ok:
        # 授权拦截：临时授权过期则禁止登录
        st = authmgr.status()
        if st.get('need_login_block'):
            db.log_login(user, ip, 'fail', '临时授权已到期，禁止登录')
            return jsonify({'ok': False, 'msg': '临时授权已到期，请重新授权后登录',
                            'need_auth': True, 'reason': 'temp_expired',
                            'feature_code': authmgr.feature_code()}), 403
        session['user'] = user
        session.permanent = True
        db.log_login(user, ip, 'success')
        return jsonify({'ok': True, 'user': user})
    db.log_login(user, ip, 'fail', '密码错误或无此用户')
    return jsonify({'ok': False, 'msg': '用户名或密码错误'}), 401


@app.route('/api/logout', methods=['POST'])
def api_logout():
    u = current_user()
    session.clear()
    db.log_login(u, request.remote_addr, 'logout')
    return jsonify({'ok': True})


@app.route('/api/me')
def api_me():
    if session.get('user'):
        return jsonify({'authenticated': True, 'user': session['user'], 'version': VERSION})
    return jsonify({'authenticated': False}), 401


# ---------------------------------------------------------------------------
# 版本 / 授权（公开，无需登录）
# ---------------------------------------------------------------------------
@app.route('/api/version')
def api_version():
    return jsonify({'version': VERSION})


@app.route('/api/auth/feature-code')
def api_auth_feature_code():
    """返回本机离线授权特征码（带生成时间戳）及有效期信息。"""
    return jsonify(authmgr.feature_code_info())


@app.route('/api/auth/status')
def api_auth_status():
    """返回当前授权状态。"""
    return jsonify(authmgr.status())


@app.route('/api/auth/activate', methods=['POST'])
def api_auth_activate():
    """输入 / 变更授权：根据密钥获得对应时长授权。"""
    d = request.get_json(force=True, silent=True) or {}
    key = (d.get('key') or '').strip()
    ok, msg, st = authmgr.activate(key)
    if ok:
        return jsonify({'ok': True, 'msg': msg, 'status': st})
    return jsonify({'ok': False, 'msg': msg}), 400


@app.route('/api/auth/feature-code/regenerate', methods=['POST'])
def api_auth_feature_code_regen():
    """重新生成带当前时间戳的离线授权特征码（登录页 / 授权管理均可调用）。"""
    return jsonify(authmgr.regenerate_feature_code())


@app.route('/api/auth/deactivate', methods=['POST'])
def api_auth_deactivate():
    """删除当前授权：重置为默认 7 天临时授权（公开，登录页与日志中心均可调用）。"""
    st = authmgr.deactivate()
    return jsonify({'ok': True, 'msg': '已删除当前授权，已重置为默认 7 天临时授权', 'status': st})


# ---------------------------------------------------------------------------
# 首页 / 静态
# ---------------------------------------------------------------------------
@app.route('/')
def index():
    return send_file(os.path.join(TEMPLATE_DIR, 'index.html'))


# ---------------------------------------------------------------------------
# 大屏统计
# ---------------------------------------------------------------------------
def _seg_label_by_cidr(ip):
    """未命中网段规则时的兜底网段标签：取 IP 所属 /24 的网关地址（x.x.x.1）。"""
    try:
        net = ipaddress.ip_network('%s/24' % ip, strict=False)
        gw = str(list(net.hosts())[0]) if net.prefixlen < 31 else ip
        return '%s/24' % net.network_address
    except Exception:
        return '未分类'


@app.route('/api/dashboard')
def api_dashboard():
    total = db.qone("SELECT COUNT(*) c FROM assets")['c']
    online = db.qone("SELECT COUNT(*) c FROM assets WHERE status='online'")['c']
    offline = db.qone("SELECT COUNT(*) c FROM assets WHERE status='offline'")['c']
    unknown = total - online - offline
    new_week = db.qone("SELECT COUNT(*) c FROM assets WHERE first_seen>=?", (db.week_start(),))['c']
    running = [dict(t) for tid, t in engine.TASKS.items() if t['status'] == 'running']
    for t in running:
        try:
            t['detail_obj'] = json.loads(t['detail']) if t.get('detail') else {}
        except Exception:
            t['detail_obj'] = {}
    off_list = db.q("SELECT ip,name,device_type,last_seen FROM assets WHERE status='offline' ORDER BY last_seen DESC LIMIT 10")
    recent = db.q("SELECT ts,username,action,target FROM logs_operation ORDER BY id DESC LIMIT 8")
    probe_total = db.qone("SELECT COUNT(*) c FROM assets WHERE probe_mode<>'off'")['c']
    memo = db.qone("SELECT content FROM memo WHERE mkey=?", ('weekly',))
    # ---- 网络拓扑：按网段（segment_label 命中规则，未命中按 /24 归属网关）聚类 ----
    rows = db.q("SELECT ip,segment_label,status FROM assets")
    seg_map = {}
    for a in rows:
        lab = a['segment_label'] or _seg_label_by_cidr(a['ip'])
        d = seg_map.setdefault(lab or '未分类', {'label': lab or '未分类', 'total': 0, 'online': 0, 'offline': 0})
        d['total'] += 1
        if a['status'] == 'online':
            d['online'] += 1
        else:
            d['offline'] += 1
    topology = sorted(seg_map.values(), key=lambda x: -x['total'])
    # ---- 资产类型排行 ----
    tr = db.q("SELECT device_type, COUNT(*) c FROM assets GROUP BY device_type ORDER BY c DESC")
    type_ranking = [{'type': r['device_type'] or '未知', 'count': r['c']} for r in tr]
    return jsonify({
        'total': total, 'online': online, 'offline': offline, 'unknown': unknown,
        'new_week': new_week, 'running': running, 'offline_list': [dict(r) for r in off_list],
        'recent_ops': [dict(r) for r in recent], 'now': db.now_iso(), 'probe_total': probe_total,
        'host': hostinfo.get_host_info(),
        'memo': memo['content'] if memo else '',
        'version': VERSION,
        'topology': topology,
        'type_ranking': type_ranking,
    })


@app.route('/api/memo')
def api_memo_get():
    k = request.args.get('key', 'weekly')
    r = db.qone("SELECT content FROM memo WHERE mkey=?", (k,))
    return jsonify({'content': r['content'] if r else ''})


@app.route('/api/setting/<key>', methods=['GET'])
def api_setting_get(key):
    r = db.qone("SELECT svalue FROM settings WHERE skey=?", (key,))
    return jsonify({'key': key, 'value': r['svalue'] if r else ''})


@app.route('/api/setting/<key>', methods=['PUT'])
def api_setting_put(key):
    d = request.get_json(force=True, silent=True) or {}
    val = d.get('value', '')
    db.execute("INSERT INTO settings(skey,svalue) VALUES(?,?) "
               "ON CONFLICT(skey) DO UPDATE SET svalue=excluded.svalue", (key, val))
    return jsonify({'ok': True, 'key': key, 'value': val})


# 自定义 logo（登录页/主界面侧边栏共享）
LOGO_PATH = os.path.join(db.DATA_DIR, 'logo.png')

@app.route('/api/logo', methods=['GET'])
def api_logo_get():
    """返回自定义 logo，不存在则回退到默认 /static/logo.png。"""
    if os.path.exists(LOGO_PATH):
        return send_file(LOGO_PATH, mimetype='image/png')
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), 'static/logo.png', mimetype='image/png')

@app.route('/api/logo', methods=['POST'])
def api_logo_post():
    """上传自定义 logo 图片并保存到 data/logo.png。"""
    if 'file' not in request.files:
        return jsonify({'ok': False, 'msg': '缺少文件'}), 400
    f = request.files['file']
    if not f or f.filename == '':
        return jsonify({'ok': False, 'msg': '空文件'}), 400
    mime = f.mimetype or mimetypes.guess_type(f.filename)[0] or ''
    if not mime.startswith('image/'):
        return jsonify({'ok': False, 'msg': '请上传图片文件'}), 400
    os.makedirs(os.path.dirname(LOGO_PATH), exist_ok=True)
    f.save(LOGO_PATH)
    return jsonify({'ok': True, 'msg': 'logo 已更新'})

@app.route('/api/logo', methods=['DELETE'])
def api_logo_delete():
    """删除自定义 logo，回退到默认。"""
    if os.path.exists(LOGO_PATH):
        os.remove(LOGO_PATH)
    return jsonify({'ok': True, 'msg': '已恢复默认 logo'})



@app.route('/api/memo', methods=['PUT'])
def api_memo_put():
    d = request.get_json(force=True, silent=True) or {}
    k = (d.get('key') or 'weekly')
    content = d.get('content', '') or ''
    if db.qone("SELECT 1 FROM memo WHERE mkey=?", (k,)):
        db.execute("UPDATE memo SET content=?,updated_at=? WHERE mkey=?", (content, db.now_iso(), k))
    else:
        db.execute("INSERT INTO memo(mkey,content,updated_at) VALUES(?,?,?)", (k, content, db.now_iso()))
    return jsonify({'ok': True})


# ---------------------------------------------------------------------------
# 资产
# ---------------------------------------------------------------------------
def location_path_text(location_id):
    if not location_id:
        return ''
    names = []
    cur = location_id
    guard = 0
    while cur and guard < 20:
        r = db.qone("SELECT name,parent_id FROM locations WHERE id=?", (cur,))
        if not r:
            break
        names.insert(0, r['name'])
        cur = r['parent_id']
        guard += 1
    return '/'.join(names)


def descendant_ids(location_id):
    result = [location_id]
    stack = [location_id]
    while stack:
        pid = stack.pop()
        for r in db.q("SELECT id FROM locations WHERE parent_id=?", (pid,)):
            result.append(r['id'])
            stack.append(r['id'])
    return result


def asset_plan_coverage():
    """返回 {ip: 计划标签}，标记被启用的『探活计划』覆盖的资产。"""
    cov = {}
    assets = [r['ip'] for r in db.q("SELECT ip FROM assets")]
    if not assets:
        return cov
    for s in db.q("SELECT * FROM schedules WHERE enabled=1 AND kind='asset_probe'"):
        s = dict(s)
        subnets = [x.strip() for x in str(s['subnet']).split(',') if x.strip()]
        label = _plan_label(s)
        if not subnets or 'all' in subnets:
            for ip in assets:
                cov.setdefault(ip, label)
        else:
            ips = set(engine.expand_targets(','.join(subnets)))
            for ip in assets:
                if ip in ips:
                    cov.setdefault(ip, label)
    return cov


def _plan_label(s):
    s = dict(s)
    freq = s['freq']
    if freq == 'minutes':
        return '%s(每%s分钟)' % (s.get('name', ''), s.get('interval_val') or 1)
    if freq == 'hours':
        return '%s(每%s小时)' % (s.get('name', ''), s.get('interval_val') or 1)
    if freq == 'daily':
        return '%s(每天%s)' % (s.get('name', ''), s.get('time') or '09:00')
    if freq == 'weekly':
        return '%s(每周)' % s.get('name', '')
    if freq == 'monthly':
        return '%s(每月)' % s.get('name', '')
    return s.get('name', '计划')


@app.route('/api/assets')
def api_assets():
    q = request.args.get('q', '').strip()
    dtype = request.args.get('type', '').strip()
    status = request.args.get('status', '').strip()
    seg = request.args.get('segment', '').strip()
    loc = request.args.get('location_id', '').strip()
    # 每列筛选
    f_ip = request.args.get('f_ip', '').strip()
    f_name = request.args.get('f_name', '').strip()
    f_dtype = request.args.get('f_dtype', '').strip()
    f_conf = request.args.get('f_conf', '').strip()
    f_status = request.args.get('f_status', '').strip()
    f_seg = request.args.get('f_seg', '').strip()
    f_loc = request.args.get('f_loc', '').strip()
    f_udept = request.args.get('f_udept', '').strip()
    f_person = request.args.get('f_person', '').strip()
    try:
        page = max(1, int(request.args.get('page', 1)))
    except (TypeError, ValueError):
        page = 1
    ps_raw = request.args.get('page_size', '100')
    if ps_raw in ('all', '0'):
        page_size = 0          # 0 = 不限制（全部显示）
    else:
        try:
            page_size = int(ps_raw)
        except (TypeError, ValueError):
            page_size = 100
        if page_size not in (50, 100, 500, 1000, 5000):
            page_size = 100
    conds = []
    params = []
    if q:
        conds.append("(ip LIKE ? OR name LIKE ? OR asset_no LIKE ? OR hostname LIKE ? OR mac LIKE ?)")
        params += ['%' + q + '%'] * 5
    if dtype:
        conds.append("device_type=?")
        params.append(dtype)
    if status:
        conds.append("status=?")
        params.append(status)
    if seg:
        conds.append("segment_label=?")
        params.append(seg)
    if loc:
        ids = descendant_ids(int(loc))
        conds.append("location_id IN (%s)" % ','.join('?' * len(ids)))
        params += ids
    # 每列筛选条件
    if f_ip:
        conds.append("ip LIKE ?")
        params.append('%' + f_ip + '%')
    if f_name:
        conds.append("(name LIKE ? OR asset_no LIKE ?)")
        params += ['%' + f_name + '%'] * 2
    if f_dtype:
        conds.append("device_type=?")
        params.append(f_dtype)
    if f_conf:
        conds.append("confidence=?")
        params.append(f_conf)
    if f_status:
        conds.append("status=?")
        params.append(f_status)
    if f_seg:
        conds.append("segment_label=?")
        params.append(f_seg)
    if f_loc:
        conds.append("location_text LIKE ?")
        params.append('%' + f_loc + '%')
    if f_udept:
        conds.append("use_dept LIKE ?")
        params.append('%' + f_udept + '%')
    if f_person:
        conds.append("(use_person LIKE ? OR device_person LIKE ?)")
        params += ['%' + f_person + '%'] * 2
    where = (" WHERE " + " AND ".join(conds)) if conds else ""
    total = db.qone("SELECT COUNT(*) c FROM assets" + where, params)['c']
    sql = "SELECT * FROM assets" + where + " ORDER BY segment_label, ip"
    if page_size:
        sql += " LIMIT ? OFFSET ?"
        rows = db.q(sql, params + [page_size, (page - 1) * page_size])
    else:
        rows = db.q(sql, params)
    cov = asset_plan_coverage()
    items = [db.asset_to_dict(r) for r in rows]
    for it in items:
        it['plan'] = cov.get(it['ip'], '')
    return jsonify({
        'items': items,
        'total': total,
        'page': page,
        'page_size': page_size,
    })


@app.route('/api/assets/<int:aid>', methods=['GET'])
def api_asset_get(aid):
    r = db.qone("SELECT * FROM assets WHERE id=?", (aid,))
    if not r:
        return jsonify({'error': 'not found'}), 404
    return jsonify(db.asset_to_dict(r))


@app.route('/api/assets', methods=['POST'])
def api_asset_create():
    d = request.get_json(force=True, silent=True) or {}
    ip = (d.get('ip') or '').strip()
    if not ip:
        return jsonify({'error': 'IP 必填'}), 400
    if db.qone("SELECT 1 FROM assets WHERE ip=?", (ip,)):
        return jsonify({'error': '该 IP 已存在'}), 400
    ts = db.now_iso()
    ltxt = location_path_text(d.get('location_id')) if d.get('location_id') else ''
    db.execute(
        "INSERT INTO assets(ip,source,status,name,asset_no,install_date,location_id,location_text,"
        "use_dept,resp_dept,use_person,device_person,device_type,confidence,notes,created_at,updated_at) "
        "VALUES(?, 'manual','unknown',?,?,?,?,?,?,?,?,?,?, 'manual',?,?,?)",
        (ip, d.get('name', ''), d.get('asset_no', ''), d.get('install_date', ''),
         d.get('location_id'), ltxt, d.get('use_dept', ''), d.get('resp_dept', ''),
         d.get('use_person', ''), d.get('device_person', ''),
         d.get('device_type', '未分类'), d.get('notes', ''), ts, ts))
    db.log_operation(current_user(), '新增资产', ip, json.dumps(d, ensure_ascii=False))
    return jsonify({'ok': True})


@app.route('/api/assets/<int:aid>', methods=['PUT'])
def api_asset_update(aid):
    r = db.qone("SELECT * FROM assets WHERE id=?", (aid,))
    if not r:
        return jsonify({'error': 'not found'}), 404
    d = request.get_json(force=True, silent=True) or {}
    fields = ['name', 'asset_no', 'install_date', 'use_dept', 'resp_dept',
              'use_person', 'device_person', 'notes', 'probe_mode',
              'probe_minutes', 'probe_hours', 'probe_time']
    upd = {k: d.get(k, r[k]) for k in fields}
    if 'location_id' in d:
        upd['location_id'] = d['location_id']
        upd['location_text'] = location_path_text(d['location_id']) if d['location_id'] else ''
    if 'device_type' in d and d['device_type']:
        upd['device_type'] = d['device_type']
        upd['confidence'] = 'manual'
    sett = ','.join('%s=?' % k for k in upd)
    db.execute("UPDATE assets SET %s, updated_at=? WHERE id=?" % sett,
               list(upd.values()) + [db.now_iso(), aid])
    db.log_operation(current_user(), '编辑资产', r['ip'],
                     '类型:%s 位置:%s' % (upd.get('device_type'), upd.get('location_text')))
    return jsonify({'ok': True})


@app.route('/api/assets/<int:aid>', methods=['DELETE'])
def api_asset_delete(aid):
    r = db.qone("SELECT ip FROM assets WHERE id=?", (aid,))
    if not r:
        return jsonify({'error': 'not found'}), 404
    db.execute("DELETE FROM assets WHERE id=?", (aid,))
    db.log_operation(current_user(), '删除资产', r['ip'])
    return jsonify({'ok': True})


@app.route('/api/assets/batch-delete', methods=['POST'])
def api_assets_batch_delete():
    d = request.get_json(force=True, silent=True) or {}
    ids = [int(x) for x in d.get('ids', []) if str(x).isdigit()]
    if not ids:
        return jsonify({'error': '未选择资产'}), 400
    db.execute("DELETE FROM assets WHERE id IN (%s)" % ','.join('?' * len(ids)), ids)
    db.log_operation(current_user(), '批量删除资产', '%d 个' % len(ids))
    return jsonify({'ok': True, 'count': len(ids)})


@app.route('/api/assets/batch-update', methods=['POST'])
def api_assets_batch_update():
    d = request.get_json(force=True, silent=True) or {}
    ids = [int(x) for x in d.get('ids', []) if str(x).isdigit()]
    fields = d.get('fields', {})
    allowed = ['name', 'asset_no', 'device_type', 'use_dept', 'resp_dept', 'use_person',
               'device_person', 'notes', 'location_id', 'status']
    upd = {k: fields[k] for k in allowed if k in fields and fields[k] not in (None, '')}
    if 'location_id' in fields:
        lid = fields['location_id'] or None
        upd['location_id'] = lid
        upd['location_text'] = location_path_text(lid) if lid else ''
    if 'device_type' in upd and upd['device_type']:
        upd['confidence'] = 'manual'
    if not upd or not ids:
        return jsonify({'error': '未选择字段或资产'}), 400
    sett = ','.join('%s=?' % k for k in upd)
    db.execute("UPDATE assets SET %s,updated_at=? WHERE id IN (%s)" % (sett, ','.join('?' * len(ids))),
               list(upd.values()) + [db.now_iso()] + ids)
    db.log_operation(current_user(), '批量编辑资产', '%d 个' % len(ids), json.dumps(upd, ensure_ascii=False))
    return jsonify({'ok': True, 'count': len(ids)})


# ---------------------------------------------------------------------------
# 扫描 / 探活
# ---------------------------------------------------------------------------
@app.route('/api/scan/start', methods=['POST'])
def api_scan_start():
    d = request.get_json(force=True, silent=True) or {}
    subnets = [s.strip() for s in re.split(r'[\s,;]+', str(d.get('subnets', ''))) if s.strip()]
    if not subnets:
        return jsonify({'error': '请填写网段'}), 400
    port_fallback = bool(d.get('port_fallback', True))
    loc_raw = d.get('location_id')
    location_id = None
    if loc_raw not in (None, '', 0):
        try:
            location_id = int(loc_raw)
        except (ValueError, TypeError):
            location_id = None
    tid = engine.start_network_scan(subnets, current_user(), port_fallback, location_id)
    return jsonify({'ok': True, 'task_id': tid})


@app.route('/api/probe/start', methods=['POST'])
def api_probe_start():
    d = request.get_json(force=True, silent=True) or {}
    ids = d.get('ids') or []
    if not ids:
        return jsonify({'error': '请选择资产'}), 400
    tid = engine.start_asset_probe([int(x) for x in ids], current_user())
    return jsonify({'ok': True, 'task_id': tid})


@app.route('/api/task/<tid>')
def api_task(tid):
    t = engine.get_task(tid)
    if not t:
        return jsonify({'error': 'not found'}), 404
    try:
        t['detail_obj'] = json.loads(t['detail']) if t.get('detail') else {}
    except Exception:
        t['detail_obj'] = {}
    return jsonify(t)


@app.route('/api/tasks/active')
def api_tasks_active():
    running = [dict(t) for tid, t in engine.TASKS.items() if t['status'] == 'running']
    return jsonify(running)


@app.route('/api/offline-events')
def api_offline_events():
    """离线设备报警事件流：前端按 last_seq 增量拉取，避免重复弹窗。"""
    try:
        since = int(request.args.get('since', 0))
    except (TypeError, ValueError):
        since = 0
    latest, evs = engine.get_offline_events(since)
    return jsonify({'latest_seq': latest, 'events': evs})


# ---------------------------------------------------------------------------
# 设备类型规则
# ---------------------------------------------------------------------------
@app.route('/api/rules/device', methods=['GET'])
def api_rules_device():
    rows = db.q("SELECT * FROM classify_device_rule ORDER BY priority DESC, id")
    return jsonify([dict(r) for r in rows])


@app.route('/api/rules/device', methods=['POST'])
def api_rule_device_create():
    d = request.get_json(force=True, silent=True) or {}
    db.execute(
        "INSERT INTO classify_device_rule(name,enabled,priority,match_type,match_value,device_type,note) "
        "VALUES(?,?,?,?,?,?,?)",
        (d.get('name', ''), 1 if d.get('enabled', True) else 0, int(d.get('priority', 0)),
         d.get('match_type', 'port'), str(d.get('match_value', '')), d.get('device_type', ''),
         d.get('note', '')))
    rid = db.lastrowid()
    db.log_operation(current_user(), '新增设备分类规则', d.get('device_type', ''), json.dumps(d, ensure_ascii=False))
    return jsonify({'ok': True, 'id': rid})


@app.route('/api/rules/device/<int:rid>', methods=['PUT'])
def api_rule_device_update(rid):
    d = request.get_json(force=True, silent=True) or {}
    fields = ['name', 'enabled', 'priority', 'match_type', 'match_value', 'device_type', 'note']
    upd = {k: d.get(k, db.qone("SELECT * FROM classify_device_rule WHERE id=?", (rid,))[k]) for k in fields}
    sett = ','.join('%s=?' % k for k in upd)
    db.execute("UPDATE classify_device_rule SET %s WHERE id=?" % sett, list(upd.values()) + [rid])
    return jsonify({'ok': True})


@app.route('/api/rules/device/<int:rid>', methods=['DELETE'])
def api_rule_device_delete(rid):
    db.execute("DELETE FROM classify_device_rule WHERE id=?", (rid,))
    db.log_operation(current_user(), '删除设备分类规则', str(rid))
    return jsonify({'ok': True})


# ---------------------------------------------------------------------------
# 网段规则
# ---------------------------------------------------------------------------
@app.route('/api/rules/segment', methods=['GET'])
def api_rules_segment():
    rows = db.q("SELECT * FROM classify_segment_rule ORDER BY id")
    return jsonify([dict(r) for r in rows])


@app.route('/api/rules/segment', methods=['POST'])
def api_rule_segment_create():
    d = request.get_json(force=True, silent=True) or {}
    lid = d.get('location_id') or None
    db.execute("INSERT INTO classify_segment_rule(enabled,subnet,label,note,location_id) VALUES(?,?,?,?,?)",
               (1 if d.get('enabled', True) else 0, d.get('subnet', ''), d.get('label', ''), d.get('note', ''), lid))
    rid = db.lastrowid()
    db.log_operation(current_user(), '新增网段规则', d.get('subnet', ''), d.get('label', ''))
    return jsonify({'ok': True, 'id': rid})


@app.route('/api/rules/segment/<int:rid>', methods=['PUT'])
def api_rule_segment_update(rid):
    d = request.get_json(force=True, silent=True) or {}
    fields = ['enabled', 'subnet', 'label', 'note', 'location_id']
    base = db.qone("SELECT * FROM classify_segment_rule WHERE id=?", (rid,))
    upd = {}
    for k in fields:
        v = d.get(k, base[k])
        if k == 'location_id':
            v = v or None
        upd[k] = v
    sett = ','.join('%s=?' % k for k in upd)
    db.execute("UPDATE classify_segment_rule SET %s WHERE id=?" % sett, list(upd.values()) + [rid])
    return jsonify({'ok': True})


@app.route('/api/rules/segment/<int:rid>', methods=['DELETE'])
def api_rule_segment_delete(rid):
    db.execute("DELETE FROM classify_segment_rule WHERE id=?", (rid,))
    db.log_operation(current_user(), '删除网段规则', str(rid))
    return jsonify({'ok': True})


@app.route('/api/rules/segment/reclassify', methods=['POST'])
def api_rules_segment_reclassify():
    """按网段规则批量重算所有资产的位置（区域规划自动划分）。
    已手动设置位置(location_id 来自手动设置)的资产不覆盖——这里以"当前位置是否为空"判断，
    仅对未明确归属的资产按命中规则的 location_id 重新划分。返回受影响行数。"""
    rows = db.q("SELECT id,ip,location_id FROM assets")
    changed = 0
    for a in rows:
        rule = rules.match_segment_rule(a['ip'])
        target = rule.get('location_id')
        if target and (a['location_id'] in (None, 0, '')):
            db.execute("UPDATE assets SET location_id=?,updated_at=? WHERE id=?",
                       (target, db.now_iso(), a['id']))
            changed += 1
    db.log_operation(current_user(), '按网段规则重划分位置', '影响 %d 个资产' % changed)
    return jsonify({'ok': True, 'changed': changed})


# ---------------------------------------------------------------------------
# 位置树
# ---------------------------------------------------------------------------
def build_tree():
    rows = db.q("SELECT id,name,parent_id,sort FROM locations ORDER BY sort, id")
    nodes = {r['id']: {'id': r['id'], 'name': r['name'], 'parent_id': r['parent_id'], 'children': []} for r in rows}
    roots = []
    for r in rows:
        n = nodes[r['id']]
        if r['parent_id'] and r['parent_id'] in nodes:
            nodes[r['parent_id']]['children'].append(n)
        else:
            roots.append(n)
    return roots


@app.route('/api/locations')
def api_locations():
    return jsonify({'tree': build_tree()})


@app.route('/api/locations', methods=['POST'])
def api_location_create():
    d = request.get_json(force=True, silent=True) or {}
    pid = d.get('parent_id') or 0
    name = (d.get('name') or '').strip()
    if not name:
        return jsonify({'error': '名称必填'}), 400
    db.execute("INSERT INTO locations(name,parent_id,sort) VALUES(?,?,?)", (name, pid, 0))
    lid = db.lastrowid()
    db.log_operation(current_user(), '新增位置节点', name, 'parent=%s' % pid)
    return jsonify({'ok': True, 'id': lid})


@app.route('/api/locations/<int:lid>', methods=['DELETE'])
def api_location_delete(lid):
    node = db.qone("SELECT parent_id FROM locations WHERE id=?", (lid,))
    if not node:
        return jsonify({'error': 'not found'}), 404
    parent = node['parent_id']
    db.execute("UPDATE locations SET parent_id=? WHERE parent_id=?", (parent, lid))
    db.execute("UPDATE assets SET location_id=?, location_text='' WHERE location_id=?", (parent or None, lid))
    db.execute("DELETE FROM locations WHERE id=?", (lid,))
    db.log_operation(current_user(), '删除位置节点', str(lid))
    return jsonify({'ok': True})


@app.route('/api/locations/<int:lid>', methods=['PUT'])
def api_location_update(lid):
    node = db.qone("SELECT * FROM locations WHERE id=?", (lid,))
    if not node:
        return jsonify({'error': 'not found'}), 404
    d = request.get_json(force=True, silent=True) or {}
    name = (d.get('name') or '').strip() or node['name']
    new_parent = d.get('parent_id', node['parent_id'])
    if new_parent:
        new_parent = int(new_parent)
        if new_parent == lid:
            return jsonify({'error': '不能移动到自身'}), 400
        if new_parent in set(descendant_ids(lid)):
            return jsonify({'error': '不能移动到自己的子孙节点下'}), 400
    sort = d.get('sort', node['sort'])
    db.execute("UPDATE locations SET name=?,parent_id=?,sort=? WHERE id=?", (name, new_parent, sort, lid))
    db.log_operation(current_user(), '编辑位置节点', name, 'parent=%s' % new_parent)
    return jsonify({'ok': True})


@app.route('/api/locations/<int:lid>/move', methods=['POST'])
def api_location_move(lid):
    d = request.get_json(force=True, silent=True) or {}
    direction = d.get('dir', 'up')
    node = db.qone("SELECT * FROM locations WHERE id=?", (lid,))
    if not node:
        return jsonify({'error': 'not found'}), 404
    pid = node['parent_id']
    sibs = [r['id'] for r in db.q("SELECT id,sort FROM locations WHERE parent_id=? ORDER BY sort,id", (pid,))]
    if len(sibs) < 2:
        return jsonify({'ok': True})
    i = sibs.index(lid)
    j = i - 1 if direction == 'up' else i + 1
    if j < 0 or j >= len(sibs):
        return jsonify({'ok': True})
    sibs[i], sibs[j] = sibs[j], sibs[i]
    for idx, nid in enumerate(sibs):
        db.execute("UPDATE locations SET sort=? WHERE id=?", (idx * 10, nid))
    db.log_operation(current_user(), '调整位置顺序', str(lid))
    return jsonify({'ok': True})


# ---------------------------------------------------------------------------
# 调度计划
# ---------------------------------------------------------------------------
@app.route('/api/schedules', methods=['GET'])
def api_schedules():
    rows = db.q("SELECT * FROM schedules ORDER BY id")
    return jsonify([dict(r) for r in rows])


@app.route('/api/schedules', methods=['POST'])
def api_schedule_create():
    d = request.get_json(force=True, silent=True) or {}
    kind = d.get('kind', 'network_scan')
    if kind not in ('network_scan', 'asset_probe'):
        kind = 'network_scan'
    sd = {'freq': d.get('freq', 'daily'), 'time': d.get('time', '02:00'),
          'weekday': d.get('weekday'), 'day': d.get('day'),
          'interval_val': d.get('interval_val', 1)}
    nxt = scheduler.compute_next_run(sd).strftime('%Y-%m-%d %H:%M:%S')
    db.execute(
        "INSERT INTO schedules(name,enabled,kind,subnet,freq,time,weekday,day,interval_val,next_run,created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (d.get('name', ''), 1 if d.get('enabled', True) else 0, kind, d.get('subnet', ''),
         d.get('freq', 'daily'), d.get('time', '02:00'), d.get('weekday'), d.get('day'),
         int(d.get('interval_val', 1) or 1), nxt, db.now_iso()))
    sid = db.lastrowid()
    db.log_operation(current_user(), '新增' + ('探活' if kind == 'asset_probe' else '测绘') + '计划',
                     d.get('name', ''), d.get('subnet', ''))
    scheduler.refresh_next_runs()
    return jsonify({'ok': True, 'id': sid})


@app.route('/api/schedules/<int:sid>', methods=['PUT'])
def api_schedule_update(sid):
    d = request.get_json(force=True, silent=True) or {}
    base = db.qone("SELECT * FROM schedules WHERE id=?", (sid,))
    if not base:
        return jsonify({'error': 'not found'}), 404
    fields = ['name', 'enabled', 'subnet', 'freq', 'time', 'weekday', 'day', 'interval_val']
    upd = {k: d.get(k, base[k]) for k in fields}
    nxt = scheduler.compute_next_run(upd).strftime('%Y-%m-%d %H:%M:%S')
    upd['next_run'] = nxt
    sett = ','.join('%s=?' % k for k in upd)
    db.execute("UPDATE schedules SET %s WHERE id=?" % sett, list(upd.values()) + [sid])
    scheduler.refresh_next_runs()
    return jsonify({'ok': True})


@app.route('/api/schedules/<int:sid>', methods=['DELETE'])
def api_schedule_delete(sid):
    db.execute("DELETE FROM schedules WHERE id=?", (sid,))
    db.log_operation(current_user(), '删除测绘计划', str(sid))
    scheduler.refresh_next_runs()
    return jsonify({'ok': True})


# ---------------------------------------------------------------------------
# 报告导出
# ---------------------------------------------------------------------------
@app.route('/api/reports/asset')
def api_report_asset():
    p = reports.export_asset_list()
    return send_file(p, as_attachment=True, download_name=os.path.basename(p))


@app.route('/api/reports/topology')
def api_report_topology():
    p = reports.export_topology_svg()
    return send_file(p, as_attachment=True, download_name=os.path.basename(p))


@app.route('/api/reports/weekly')
def api_report_weekly():
    p = reports.export_weekly()
    return send_file(p, as_attachment=True, download_name=os.path.basename(p))


@app.route('/api/reports/log/<kind>')
def api_report_log(kind):
    if kind not in ('operation', 'login', 'run', 'probe'):
        return jsonify({'error': 'bad kind'}), 400
    p = reports.export_log(kind)
    return send_file(p, as_attachment=True, download_name=os.path.basename(p))


@app.route('/api/logs')
def api_logs():
    kind = request.args.get('kind', 'operation')
    limit = int(request.args.get('limit', 200))
    table = {'operation': 'logs_operation', 'login': 'logs_login', 'run': 'logs_run', 'probe': 'logs_probe'}.get(kind)
    if not table:
        return jsonify({'error': 'bad kind'}), 400
    rows = db.q("SELECT * FROM %s ORDER BY id DESC LIMIT ?" % table, (limit,))
    return jsonify([dict(r) for r in rows])


# ---------------------------------------------------------------------------
# 用户管理
# ---------------------------------------------------------------------------
@app.route('/api/users')
def api_users():
    if not _is_admin():
        return jsonify({'error': 'forbidden'}), 403
    rows = db.q("SELECT id,username,role,created_at FROM users ORDER BY id")
    return jsonify([dict(r) for r in rows])


@app.route('/api/users', methods=['POST'])
def api_user_create():
    if not _is_admin():
        return jsonify({'error': 'forbidden'}), 403
    d = request.get_json(force=True, silent=True) or {}
    username = (d.get('username') or '').strip()
    pw = d.get('password') or ''
    role = d.get('role', 'operator') if d.get('role') in ('admin', 'operator') else 'operator'
    if not username or not pw:
        return jsonify({'error': '用户名和密码必填'}), 400
    if db.qone("SELECT 1 FROM users WHERE username=?", (username,)):
        return jsonify({'error': '用户名已存在'}), 400
    uid = db.create_user(username, pw, role)
    db.log_operation(current_user(), '新建用户', username, role)
    return jsonify({'ok': True, 'id': uid})


@app.route('/api/users/<int:uid>', methods=['PUT'])
def api_user_update(uid):
    if not _is_admin():
        return jsonify({'error': 'forbidden'}), 403
    row = db.qone("SELECT * FROM users WHERE id=?", (uid,))
    if not row:
        return jsonify({'error': 'not found'}), 404
    d = request.get_json(force=True, silent=True) or {}
    new_name = (d.get('username') or '').strip() or row['username']
    role = d.get('role', row['role'])
    if role not in ('admin', 'operator'):
        role = row['role']
    sets = ['username=?', 'role=?']
    params = [new_name, role]
    if d.get('password'):
        salt = os.urandom(8).hex()
        ph = hashlib.sha256((salt + d['password']).encode('utf-8')).hexdigest()
        sets += ['password_hash=?', 'salt=?']
        params += [ph, salt]
    db.execute("UPDATE users SET %s WHERE id=?" % ','.join(sets), params + [uid])
    db.log_operation(current_user(), '修改用户', new_name, role)
    return jsonify({'ok': True})


@app.route('/api/users/<int:uid>', methods=['DELETE'])
def api_user_delete(uid):
    if not _is_admin():
        return jsonify({'error': 'forbidden'}), 403
    row = db.qone("SELECT * FROM users WHERE id=?", (uid,))
    if not row:
        return jsonify({'error': 'not found'}), 404
    if row['username'] == current_user():
        return jsonify({'error': '不能删除当前登录用户'}), 400
    if row['role'] == 'admin' and db.qone("SELECT COUNT(*) c FROM users WHERE role='admin'")['c'] <= 1:
        return jsonify({'error': '至少保留一个管理员'}), 400
    db.execute("DELETE FROM users WHERE id=?", (uid,))
    db.log_operation(current_user(), '删除用户', row['username'])
    return jsonify({'ok': True})


# ---------------------------------------------------------------------------
# 启动
# ---------------------------------------------------------------------------
def find_port(start=5000, end=5020):
    import socket
    for p in range(start, end + 1):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            s.bind(('127.0.0.1', p))
            s.close()
            return p
        except OSError:
            continue
    return start


def kill_other_instances():
    """启动前杀掉其它正在运行的 NetAsset.exe 实例，保证单实例（关闭网页不影响后台运行）。"""
    me = os.getpid()
    killed = []
    try:
        import subprocess
        if os.name == 'nt':
            # 优先 wmic，失败回退 tasklist
            try:
                out = subprocess.check_output(
                    "wmic process where \"name='NetAsset.exe'\" get ProcessId",
                    shell=True, text=True, stderr=subprocess.DEVNULL)
                pids = [l.strip() for l in out.splitlines()[1:] if l.strip().isdigit()]
            except Exception:
                try:
                    out = subprocess.check_output(
                        'tasklist /FI "IMAGENAME eq NetAsset.exe" /NH',
                        shell=True, text=True, stderr=subprocess.DEVNULL)
                    pids = []
                    for l in out.splitlines():
                        if 'NetAsset.exe' in l:
                            parts = l.split()
                            if parts and parts[1].isdigit():
                                pids.append(parts[1])
                except Exception:
                    pids = []
            for pid in pids:
                pid = int(pid)
                if pid != me:
                    try:
                        subprocess.run(['taskkill', '/PID', str(pid), '/F'],
                                       capture_output=True, timeout=5)
                        killed.append(pid)
                    except Exception:
                        pass
        else:
            # 非 Windows：尽力通过 pgrep 处理
            try:
                out = subprocess.check_output(['pgrep', '-f', 'NetAsset'],
                                              text=True, stderr=subprocess.DEVNULL)
                for pid in [int(x) for x in out.split() if x.strip().isdigit()]:
                    if pid != me:
                        try:
                            os.kill(pid, 9)
                            killed.append(pid)
                        except Exception:
                            pass
            except Exception:
                pass
    except Exception:
        pass
    return killed


def main():
    # 优先处理：杀掉之前在运行的实例（关闭网页 / 刷新网页不影响后台进程）
    try:
        killed = kill_other_instances()
        if killed:
            db.log_run('INFO', '已终止旧实例: %s' % killed)
    except Exception:
        pass
    db.init_db()
    # 首次运行自动授予默认 7 天临时授权（删除授权亦重置为默认临时授权）
    try:
        authmgr.ensure_seed()
    except Exception as e:
        db.log_run('ERROR', '授权种子初始化失败: %s' % e)
    # 支持通过环境变量指定监听地址/端口，便于 Docker 等容器场景
    host = os.environ.get('NETASSET_HOST', '127.0.0.1')
    port = int(os.environ.get('NETASSET_PORT') or find_port())
    try:
        scheduler.start_scheduler()
        scheduler.ensure_default_probes()
    except Exception as e:
        db.log_run('ERROR', '调度器启动失败: %s' % e)
    url = 'http://%s:%d/' % (host, port)
    if not os.environ.get('NETASSET_NO_BROWSER'):
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    db.log_run('INFO', 'NetAsset 启动，监听 %s' % url)
    app.run(host=host, port=port, threaded=True, use_reloader=False)


if __name__ == '__main__':
    main()
