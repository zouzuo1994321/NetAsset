"""
授权密钥算法（APP 与「授权密钥生成软件」共用同一套常量与算法）。

机器指纹       = 机器识别码(MachineGuid / 主机名) + MAC 地址
离线授权特征码 = 48 位十六进制字符串（12 组 XXXX-XXXX-...）
                前 8 位十六进制 = Unix 时间戳（秒），将生成时间隐藏在特征码内
                后 40 位十六进制 = sha512(机器指纹) 前 40 位十六进制（机器绑定）
                特征码生成后 7 天内需换取授权密钥，否则应重新生成
                旧版格式 <YYYYMMDDHHMMSS>-<24 组机器哈希> 仍兼容解析有效期
正式授权密钥   = HMAC-SHA256(SECRET, 特征码 + "|" + 时长码) 前 20 位，格式 XXXX-XXXX-XXXX-XXXX-XXXX
                时长码 ∈ {1m,3m,6m,1y,3y,5y,perm}，分别对应 1/3/6 个月、1/3/5 年、永久
临时 / 学习授权 = 通用固定码（与机器无关），由「授权密钥生成软件」直接输出。

注意：SECRET 为算法私钥，APP 与生成器必须保持一致；切勿外泄到公开文档。
"""
import os
import uuid
import hashlib
import hmac
import datetime

# 加密算法私钥（APP 与密钥生成器必须一致；请勿写入公开文档 / README）
SECRET = b'NetAsset-Aperture-License-v1-8f3c2a'

TEMP_CODE = '0000-0000-0000-0000-0000'
LEARN_CODE = '9999-9999-9999-9999-9999'

TEMP_DAYS = 7
LEARN_DAYS = 999

# 特征码有效期（生成后需在此天数内换取授权密钥）
FEATURE_CODE_VALID_DAYS = 7

# 新版特征码结构：48 位十六进制 = 8 位时间戳 + 40 位机器哈希
FEATURE_CODE_HEX_LEN = 48          # 十六进制字符总数
FEATURE_CODE_TS_HEX_LEN = 8        # 前 8 位十六进制 = 4 字节 Unix 时间戳

# 正式授权时长体系：时长码 -> (天数, 中文标签)；perm 表示永久
DURATIONS = {
    '1m': (30, '1 个月'),
    '3m': (90, '3 个月'),
    '6m': (180, '6 个月'),
    '1y': (365, '1 年'),
    '3y': (1095, '3 年'),
    '5y': (1825, '5 年'),
    'perm': (None, '永久'),
}


def machine_fingerprint():
    """返回本机指纹字符串：机器识别码 + MAC 地址。"""
    mac = uuid.getnode()
    mac_hex = '%012X' % mac
    guid = ''
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r'SOFTWARE\Microsoft\Cryptography') as k:
            guid = winreg.QueryValueEx(k, 'MachineGuid')[0]
    except Exception:
        guid = ''
    if not guid:
        guid = os.environ.get('COMPUTERNAME', '') or ''
    if not guid:
        try:
            guid = os.uname().nodename
        except Exception:
            guid = 'unknown'
    return '%s|%s' % (guid, mac_hex)


def machine_hash(fp=None):
    """由机器指纹生成 48 字节（96 位十六进制）机器哈希，格式 XXXX-XXXX-...（共 24 组）。"""
    if fp is None:
        fp = machine_fingerprint()
    h = hashlib.sha512(fp.encode('utf-8')).hexdigest()  # 128 位十六进制 = 64 字节
    return '-'.join(h[i:i + 4] for i in range(0, 96, 4)).upper()


def machine_hash_40(fp=None):
    """由机器指纹生成 40 位十六进制机器哈希（新版特征码使用）。"""
    if fp is None:
        fp = machine_fingerprint()
    h = hashlib.sha512(fp.encode('utf-8')).hexdigest()
    return h[:40].upper()


def now_stamp():
    """当前时间戳字符串 YYYYMMDDHHMMSS（14 位）。"""
    return datetime.datetime.now().strftime('%Y%m%d%H%M%S')


def now_unix():
    """当前 Unix 时间戳（秒，UTC）。"""
    return int(datetime.datetime.utcnow().timestamp())


def _format_hex_groups(raw):
    """将连续十六进制字符串格式化为 XXXX-XXXX-...（每 4 位一组）。"""
    raw = (raw or '').upper()
    return '-'.join(raw[i:i + 4] for i in range(0, len(raw), 4))


def _strip_feature_code(fc):
    """去掉特征码中的非十六进制字符，返回大写连续字符串。"""
    return ''.join(c for c in (fc or '').upper() if c in '0123456789ABCDEF')


def feature_code(fp=None, ts=None):
    """生成新版 48 位离线授权特征码：前 8 位十六进制隐藏 Unix 时间戳，后 40 位为机器哈希。

    特征码生成后 7 天内需换取授权密钥，否则应重新生成。
    """
    if ts is None:
        unix_ts = now_unix()
    elif isinstance(ts, (int, float)):
        unix_ts = int(ts)
    else:
        # 兼容传入 YYYYMMDDHHMMSS 字符串（内部测试用）
        try:
            dt = datetime.datetime.strptime(str(ts), '%Y%m%d%H%M%S')
            unix_ts = int(dt.timestamp())
        except Exception:
            unix_ts = now_unix()
    ts_hex = format(unix_ts, '08X')
    raw = ts_hex + machine_hash_40(fp)
    return _format_hex_groups(raw)


def _is_old_format(fc_clean):
    """判断是否为旧版格式：<14 位时间戳>-<24 组机器哈希>（共 110 位十六进制）。"""
    return len(fc_clean) == 110 and fc_clean[:14].isdigit()


def parse_feature_code_ts(fc):
    """从特征码解析时间戳（YYYYMMDDHHMMSS），失败返回 None。

    同时兼容旧版 <14 位时间戳>-... 与新版 <8 位十六进制时间戳><40 位机器哈希>。
    """
    fc_clean = _strip_feature_code(fc)
    if _is_old_format(fc_clean):
        return fc_clean[:14]
    if len(fc_clean) == FEATURE_CODE_HEX_LEN:
        try:
            unix_ts = int(fc_clean[:FEATURE_CODE_TS_HEX_LEN], 16)
            dt = datetime.datetime.utcfromtimestamp(unix_ts)
            return dt.strftime('%Y%m%d%H%M%S')
        except Exception:
            return None
    return None


def feature_code_valid(fc):
    """特征码是否在有效期内（生成后 7 天内）。返回 (是否有效, 失效 ISO 时间 或 None)。"""
    ts = parse_feature_code_ts(fc)
    if not ts:
        return (False, None)
    try:
        gen = datetime.datetime.strptime(ts, '%Y%m%d%H%M%S')
    except Exception:
        return (False, None)
    expire = gen + datetime.timedelta(days=FEATURE_CODE_VALID_DAYS)
    return (expire >= datetime.datetime.now(), expire.isoformat())


def normalize_feature_code(fc):
    """返回特征码的规范显示形式（大写、按 4 位分组），用于 HMAC 输入对齐。"""
    clean = _strip_feature_code(fc)
    if _is_old_format(clean):
        # 旧版格式保持原样
        return '-'.join([clean[:14]] + [clean[i:i + 4] for i in range(14, 110, 4)])
    if len(clean) == FEATURE_CODE_HEX_LEN:
        return _format_hex_groups(clean)
    # 无法识别则原样返回（uppercase）
    return (fc or '').strip().upper()


def official_key(fc, dur='perm'):
    """由离线授权特征码 + 时长码生成 20 位正式授权密钥（XXXX-XXXX-XXXX-XXXX-XXXX）。"""
    fc = normalize_feature_code(fc)
    dur = dur if dur in DURATIONS else 'perm'
    raw = hmac.new(SECRET, ('%s|%s' % (fc, dur)).encode('utf-8'), hashlib.sha256).hexdigest()
    return '-'.join(raw[i:i + 4] for i in (0, 4, 8, 12, 16)).upper()


def normalize_key(key):
    return (key or '').strip().upper().replace(' ', '')


def match_official_duration(key, fc):
    """校验正式授权密钥是否匹配指定特征码，返回命中的时长码；不匹配返回 None。"""
    k = normalize_key(key)
    fc = normalize_feature_code(fc)
    if not k or not fc:
        return None
    for dur in DURATIONS:
        if k == official_key(fc, dur):
            return dur
    return None


def classify_key(key):
    """校验临时 / 学习密钥类型（与机器无关）。

    返回 ('temp'|'learn', None) 表示合法；返回 (None, 'empty'|'invalid') 表示非法。
    正式授权需结合特征码，请用 match_official_duration() 校验。
    """
    k = normalize_key(key)
    if not k:
        return (None, 'empty')
    if k == normalize_key(TEMP_CODE):
        return ('temp', None)
    if k == normalize_key(LEARN_CODE):
        return ('learn', None)
    return (None, 'invalid')
