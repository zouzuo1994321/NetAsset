"""
NetProbe - 计划调度
- 资产测绘计划：每天/周/月 指定时间 对指定网段测绘（APScheduler 后台）
- 资产周期探活：每分钟检查到期资产，触发探活（engine.run_due_probes）
- 日志清理：每日执行，保留>=90天
采用「每分钟 ticker 检查到期任务」的方式，避免动态增删 job，规则变更即时生效。
"""
import datetime as dt
from apscheduler.schedulers.background import BackgroundScheduler

import db
import engine

_sched = None
_last_purge = None


def compute_next_run(s, now=None):
    now = now or dt.datetime.now()
    try:
        s = dict(s)
    except Exception:
        pass
    try:
        hh, mm = (int(x) for x in (s.get('time') or '02:00').split(':'))
    except Exception:
        hh, mm = 2, 0
    if s['freq'] == 'minutes':
        n = int(s.get('interval_val') or 1)
        return now + dt.timedelta(minutes=max(1, n))
    if s['freq'] == 'hours':
        n = int(s.get('interval_val') or 1)
        return now + dt.timedelta(hours=max(1, n))
    if s['freq'] == 'daily':
        t = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if t <= now:
            t += dt.timedelta(days=1)
        return t
    if s['freq'] == 'weekly':
        wd = int(s['weekday']) if s['weekday'] is not None else 0
        days = (wd - now.weekday()) % 7
        t = (now + dt.timedelta(days=days)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if t <= now:
            t += dt.timedelta(days=7)
        return t
    if s['freq'] == 'monthly':
        day = max(1, min(int(s['day']) if s['day'] else 1, 28))
        y, m = now.year, now.month
        try:
            t = now.replace(year=y, month=m, day=day, hour=hh, minute=mm, second=0, microsecond=0)
        except Exception:
            t = now.replace(year=y, month=m, day=28, hour=hh, minute=mm, second=0, microsecond=0)
        if t <= now:
            if m == 12:
                t = now.replace(year=y + 1, month=1, day=day, hour=hh, minute=mm, second=0, microsecond=0)
            else:
                t = now.replace(year=y, month=m + 1, day=day, hour=hh, minute=mm, second=0, microsecond=0)
        return t
    return now + dt.timedelta(days=1)


def refresh_next_runs():
    for s in db.q("SELECT * FROM schedules WHERE enabled=1"):
        nxt = compute_next_run(s)
        db.execute("UPDATE schedules SET next_run=? WHERE id=?", (nxt.strftime('%Y-%m-%d %H:%M:%S'), s['id']))


def ensure_default_probes():
    """首次启动若无任何探活计划，则创建一个『默认规则：每小时对所有资产探活』的默认计划。
    并对旧版默认名称做迁移统一为『默认规则』。"""
    try:
        # 迁移：将历史默认名称统一为「默认规则」（兼容已存在的数据库）
        db.execute("UPDATE schedules SET name='默认规则' "
                   "WHERE kind='asset_probe' AND (name LIKE '%每小时全资产探活%' OR name LIKE '默认-每小时%')")
        if not db.qone("SELECT 1 FROM schedules WHERE kind='asset_probe'"):
            nxt = compute_next_run({'freq': 'hours', 'interval_val': 1, 'time': '02:00'}) \
                .strftime('%Y-%m-%d %H:%M:%S')
            db.execute(
                "INSERT INTO schedules(name,enabled,kind,subnet,freq,time,interval_val,next_run,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                ('默认规则', 1, 'asset_probe', '', 'hours', '02:00', 1, nxt, db.now_iso()))
            db.log_run('INFO', '已创建默认探活计划：默认规则（每小时对所有资产探活）')
    except Exception as e:
        db.log_run('ERROR', '默认探活计划创建失败: %s' % e)


def _tick():
    try:
        now = dt.datetime.now()
        ns = now.strftime('%Y-%m-%d %H:%M:%S')
        # 周期探活（单资产探活周期）
        engine.run_due_probes()
        # 测绘计划
        for s in db.q("SELECT * FROM schedules WHERE enabled=1 AND kind='network_scan'"):
            due = False
            if not s['next_run']:
                due = True
            else:
                due = s['next_run'] <= ns
            if due:
                subnets = [x.strip() for x in str(s['subnet']).split(',') if x.strip()]
                if subnets:
                    engine.start_network_scan(subnets, username='scheduler')
                    db.log_run('INFO', '按计划[%s]执行资产测绘: %s' % (s['name'], s['subnet']))
                nxt = compute_next_run(s, now)
                db.execute("UPDATE schedules SET last_run=?,next_run=? WHERE id=?",
                           (ns, nxt.strftime('%Y-%m-%d %H:%M:%S'), s['id']))
        # 探活计划（对指定网段/全部资产执行探活）
        for s in db.q("SELECT * FROM schedules WHERE enabled=1 AND kind='asset_probe'"):
            due = (not s['next_run']) or s['next_run'] <= ns
            if due:
                subnets = [x.strip() for x in str(s['subnet']).split(',') if x.strip()]
                ids = engine.asset_ids_for_probe(subnets)
                # 手动探活规则优先：已为单资产设置独立探活周期(probe_mode<>off)的资产，
                # 由其手动规则(run_due_probes)负责，计划规则不重复探活。
                if ids:
                    manual_ids = {r['id'] for r in db.q("SELECT id FROM assets WHERE probe_mode<>'off'")}
                    ids = [i for i in ids if i not in manual_ids]
                if ids:
                    engine.start_asset_probe(ids, username='scheduler')
                    db.log_run('INFO', '按计划[%s]执行资产探活: %s（%d 台）' % (s['name'], s['subnet'] or '全部资产', len(ids)))
                else:
                    db.log_run('INFO', '按计划[%s]执行资产探活: 全部资产已由手动规则探活，跳过' % s['name'])
                nxt = compute_next_run(s, now)
                db.execute("UPDATE schedules SET last_run=?,next_run=? WHERE id=?",
                           (ns, nxt.strftime('%Y-%m-%d %H:%M:%S'), s['id']))
    except Exception as e:
        db.log_run('ERROR', '调度tick异常: %s' % e)


def _purge():
    global _last_purge
    try:
        db.purge_old_logs(90)
        _last_purge = dt.datetime.now()
    except Exception as e:
        db.log_run('ERROR', '日志清理异常: %s' % e)


def start_scheduler():
    global _sched
    if _sched is not None:
        return
    _sched = BackgroundScheduler(timezone='Asia/Shanghai')
    _sched.add_job(_tick, 'interval', seconds=60, id='tick', max_instances=1)
    _sched.add_job(_purge, 'cron', hour=3, minute=0, id='purge')
    _sched.start()
    refresh_next_runs()
    db.log_run('INFO', '调度器已启动')
