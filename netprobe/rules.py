"""
NetProbe - 分类与规则引擎
1) 设备类型分类：依据端口 / 关键字 / MAC OUI 规则，规则可手动编辑，优先级高的优先。
2) 网段分类：依据 CIDR -> 位置标签（如 172.16.12.0/24 -> 412区域）。
"""
import re
import ipaddress
import db


def _ip_in_cidr(ip, cidr):
    try:
        return ipaddress.ip_address(ip) in ipaddress.ip_network(cidr, strict=False)
    except Exception:
        return False


def classify_segment(ip):
    """返回网段规则命中的标签，未命中返回空串。"""
    return match_segment_rule(ip)['label']


def match_segment_rule(ip):
    """返回命中的网段规则信息 {label, location_id}；未命中返回空值与 None。
    location_id 用于将设备按网段自动划分到对应位置节点（区域规划）。
    """
    rows = db.q("SELECT subnet,label,location_id FROM classify_segment_rule WHERE enabled=1 ORDER BY id")
    for r in rows:
        if _ip_in_cidr(ip, r['subnet']):
            return {'label': r['label'] or '', 'location_id': r['location_id']}
    return {'label': '', 'location_id': None}


def classify_device(open_ports, banner='', hostname='', mac=''):
    """
    返回 (device_type, confidence)。
    confidence: 'rule' 命中用户规则, 'auto' 内置启发式, 'unknown' 无法判定。
    """
    ports = set(int(p) for p in open_ports) if open_ports else set()
    banner_l = (banner or '').lower()
    host_l = (hostname or '').lower()
    mac_u = (mac or '').upper().replace('-', ':')
    text = ' '.join([banner_l, host_l])

    # 用户规则（按优先级降序）
    rules = db.q(
        "SELECT match_type,match_value,device_type,priority FROM classify_device_rule "
        "WHERE enabled=1 ORDER BY priority DESC, id")
    for r in rules:
        mt, mv, dt_ = r['match_type'], str(r['match_value']).lower(), r['device_type']
        if mt == 'port':
            try:
                if int(mv) in ports:
                    return dt_, 'rule'
            except ValueError:
                pass
        elif mt == 'keyword':
            if mv in text:
                return dt_, 'rule'
        elif mt == 'mac_oui':
            if mac_u.startswith(mv.upper()):
                return dt_, 'rule'

    # 内置启发式（无规则命中时兜底）
    if 554 in ports or 8000 in ports or 34567 in ports:
        return '监控摄像机' if 554 in ports else '硬盘录像机', 'auto'
    if 161 in ports:
        return '交换机', 'auto'
    if 23 in ports and (80 in ports or 443 in ports):
        return '门禁控制器', 'auto'
    if {22, 3389} & ports and 80 not in ports and 443 not in ports:
        return '服务器', 'auto'
    if 3389 in ports or 445 in ports:
        return '工作站', 'auto'
    if 80 in ports or 443 in ports or 8080 in ports:
        return '网络设备(Web)', 'auto'
    return '未分类', 'unknown'


def apply_auto_classification(asset):
    """对单个资产 dict 计算设备类型与网段标签，返回更新字段 dict。"""
    ports = asset.get('open_ports') or []
    if isinstance(ports, str):
        try:
            ports = __import__('json').loads(ports)
        except Exception:
            ports = []
    dt_, conf = classify_device(ports, asset.get('banner', ''), asset.get('hostname', ''), asset.get('mac', ''))
    seg = match_segment_rule(asset.get('ip', ''))
    return {'device_type': dt_, 'confidence': conf,
            'segment_label': seg['label'], 'segment_location_id': seg['location_id']}
