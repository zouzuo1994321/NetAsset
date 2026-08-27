"""
NetProbe - 报告导出
资产清单(xlsx) / 资产拓扑图(svg) / 本周测绘(xlsx) / 操作·运行·登录日志(xlsx)
"""
import os
import json
import datetime as dt

import db

REPORT_DIR = os.path.join(db.DATA_DIR, 'reports')
os.makedirs(REPORT_DIR, exist_ok=True)

ASSET_COLUMNS = [
    ('ip', 'IP地址'), ('name', '资产名称'), ('asset_no', '资产编号'),
    ('device_type', '设备类型'), ('confidence', '分类依据'), ('status', '状态'),
    ('mac', 'MAC'), ('hostname', '主机名'), ('open_ports', '开放端口'),
    ('segment_label', '网段/区域'), ('location_text', '安装位置'),
    ('use_dept', '使用部门'), ('resp_dept', '负责部门'),
    ('use_person', '使用责任人'), ('device_person', '设备责任人'),
    ('install_date', '安装日期'), ('first_seen', '首次发现'), ('last_seen', '最后在线'),
    ('source', '来源'),
]


def _ts():
    return dt.datetime.now().strftime('%Y%m%d_%H%M%S')


def export_asset_list(path=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = '资产清单'
    for c, (_, title) in enumerate(ASSET_COLUMNS, 1):
        cell = ws.cell(1, c, title)
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2C3E50')
        cell.alignment = Alignment(horizontal='center')
    rows = db.q("SELECT * FROM assets ORDER BY segment_label, ip")
    for ri, a in enumerate(rows, 2):
        for c, (key, _) in enumerate(ASSET_COLUMNS, 1):
            val = a[key]
            if key == 'open_ports' and val:
                try:
                    val = ','.join(str(x) for x in json.loads(val))
                except Exception:
                    pass
            ws.cell(ri, c, val)
    ws.freeze_panes = 'A2'
    path = path or os.path.join(REPORT_DIR, '资产清单_%s.xlsx' % _ts())
    wb.save(path)
    return path


def build_topology_data():
    rows = db.q("SELECT ip,device_type,status,segment_label,name FROM assets ORDER BY segment_label, ip")
    groups = {}
    for a in rows:
        key = a['segment_label'] or '未分组'
        groups.setdefault(key, []).append(a)
    return groups


def export_topology_svg(path=None):
    groups = build_topology_data()
    W, H = 1200, max(400, 120 + len(groups) * 260)
    parts = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" font-family="Segoe UI,Arial">' % (W, H)]
    parts.append('<rect width="100%" height="100%" fill="#0f1620"/>')
    parts.append('<text x="20" y="34" fill="#e6edf3" font-size="20" font-weight="bold">NetProbe 资产拓扑图</text>')
    y = 80
    colors = {'online': '#27ae60', 'offline': '#e74c3c', 'unknown': '#95a5a6'}
    for gi, (gname, devs) in enumerate(groups.items()):
        x0 = 30
        parts.append('<rect x="%d" y="%d" width="%d" height="%d" rx="10" fill="#16202c" stroke="#2c3e50"/>'
                     % (x0, y, W - 60, max(120, 40 + ((len(devs) + 5) // 6) * 90)))
        parts.append('<text x="%d" y="%d" fill="#5dade2" font-size="15" font-weight="bold">%s (%d)</text>'
                     % (x0 + 14, y + 26, gname, len(devs)))
        cx = x0 + 70
        cy = y + 70
        for di, d in enumerate(devs):
            col = colors.get(d['status'], '#95a5a6')
            node_x = x0 + 30 + (di % 6) * 185
            node_y = y + 60 + (di // 6) * 90
            label = d['name'] or d['ip']
            parts.append('<circle cx="%d" cy="%d" r="14" fill="%s" stroke="#fff" stroke-width="1"/>' % (node_x + 14, node_y, col))
            parts.append('<text x="%d" y="%d" fill="#e6edf3" font-size="11">%s</text>'
                         % (node_x + 34, node_y + 4, (label[:18] + '…') if len(label) > 18 else label))
            parts.append('<text x="%d" y="%d" fill="#8b98a5" font-size="9">%s</text>'
                         % (node_x + 34, node_y + 17, d['device_type']))
        y += max(140, 50 + ((len(devs) + 5) // 6) * 90) + 20
    parts.append('</svg>')
    path = path or os.path.join(REPORT_DIR, '资产拓扑图_%s.svg' % _ts())
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(parts))
    return path


def export_weekly(path=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    wb = Workbook()
    ws = wb.active
    ws.title = '本周测绘'
    ws.append(['指标', '数值'])
    total = db.qone("SELECT COUNT(*) c FROM assets")['c']
    online = db.qone("SELECT COUNT(*) c FROM assets WHERE status='online'")['c']
    offline = db.qone("SELECT COUNT(*) c FROM assets WHERE status='offline'")['c']
    new_week = db.qone("SELECT COUNT(*) c FROM assets WHERE first_seen>=?", (db.week_start(),))['c']
    rows = [('资产总数', total), ('在线', online), ('离线', offline), ('本周新发现', new_week)]
    for k, v in rows:
        ws.append([k, v])
    # 按网段统计
    ws.append([])
    ws.append(['网段/区域', '设备数', '在线', '离线'])
    seg_stats = db.q(
        "SELECT segment_label, COUNT(*) c, SUM(status='online') o, SUM(status='offline') f "
        "FROM assets GROUP BY segment_label ORDER BY segment_label")
    for s in seg_stats:
        ws.append([s['segment_label'] or '未分组', s['c'], s['o'] or 0, s['f'] or 0])
    # 本周离线变化
    ws.append([])
    ws.append(['本周探活离线记录（最近50条）'])
    probes = db.q("SELECT ts,ip,status,detail FROM logs_probe WHERE ts>=? ORDER BY id DESC LIMIT 50", (db.week_start(),))
    ws.append(['时间', 'IP', '状态', '说明'])
    for p in probes:
        ws.append([p['ts'], p['ip'], p['status'], p['detail']])
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2C3E50')
    path = path or os.path.join(REPORT_DIR, '本周资产测绘_%s.xlsx' % _ts())
    wb.save(path)
    return path


def export_log(kind, path=None):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    wb = Workbook()
    ws = wb.active
    meta = {
        'operation': ('操作日志', ['时间', '用户', '动作', '对象', '详情'], 'logs_operation',
                      "SELECT ts,username,action,target,detail FROM logs_operation ORDER BY id DESC"),
        'login': ('登录日志', ['时间', '用户', 'IP', '结果', '详情'], 'logs_login',
                  "SELECT ts,username,ip,result,detail FROM logs_login ORDER BY id DESC"),
        'run': ('运行日志', ['时间', '级别', '消息'], 'logs_run',
                "SELECT ts,level,message FROM logs_run ORDER BY id DESC"),
        'probe': ('探活日志', ['时间', '资产ID', 'IP', '状态', '详情'], 'logs_probe',
                  "SELECT ts,asset_id,ip,status,detail FROM logs_probe ORDER BY id DESC"),
    }
    title, cols, table, sql = meta[kind]
    ws.title = title
    ws.append(cols)
    for cell in ws[1]:
        cell.font = Font(bold=True, color='FFFFFF')
        cell.fill = PatternFill('solid', fgColor='2C3E50')
    for r in db.q(sql):
        ws.append(list(r))
    path = path or os.path.join(REPORT_DIR, '%s_%s.xlsx' % (title, _ts()))
    wb.save(path)
    return path
