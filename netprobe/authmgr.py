"""
授权状态持久化与管理（写入 exe 同级 data/auth.json）。

授权类型：
  - 无（fresh）：自由使用，无限制。
  - temp    临时授权：7 天（默认授权），过期后【禁止登录】。仅可使用一次。
  - learn   学习授权：999 天，过期后【仍可登录】，但进入主界面前弹窗提示获取正式授权。仅可使用一次。
  - official 正式授权：由机器特征码 + 时长码经加密算法生成，支持 1 个月 / 3 个月 / 6 个月 /
            1 年 / 3 年 / 5 年 / 永久。可随时重新输入（变更授权）。

默认授权：首次运行（无 auth.json）自动授予 7 天临时授权；删除授权亦重置为默认 7 天临时授权。

离线授权特征码：由机器指纹生成，带生成时间戳；生成后 7 天内需换取授权密钥，否则应重新生成。
"""
import os
import json
import datetime

import db
import lic

AUTH_PATH = os.path.join(db.DATA_DIR, 'auth.json')

_TYPE_LABEL = {'temp': '临时授权', 'learn': '学习授权', 'official': '正式授权'}


def _now():
    return datetime.datetime.now()


def load_auth():
    try:
        with open(AUTH_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return {'type': None, 'key': None, 'activated_at': None,
                'expires_at': None, 'used_temp': False, 'used_learn': False,
                'feature_code': None, 'dur_code': None}


def save_auth(d):
    try:
        with open(AUTH_PATH, 'w', encoding='utf-8') as f:
            json.dump(d, f, ensure_ascii=False, indent=2)
    except Exception as e:
        return str(e)
    return None


def _expired(d):
    exp = d.get('expires_at')
    if not exp:
        return False
    try:
        return datetime.datetime.fromisoformat(exp) <= _now()
    except Exception:
        return False


def status():
    """返回当前授权状态字典（供前端 / 登录拦截使用）。"""
    d = load_auth()
    t = d.get('type')

    # 特征码信息（始终返回当前存储的特征码及有效期）
    fc = d.get('feature_code') or lic.feature_code()
    fc_valid, fc_expire = lic.feature_code_valid(fc)

    if not t:
        return {'type': None, 'type_label': '未授权（自由使用）', 'valid': True,
                'days_left': None, 'expires_at': None,
                'need_login_block': False, 'learn_expired': False,
                'feature_code': fc, 'feature_code_valid': fc_valid,
                'feature_code_expire_at': fc_expire,
                'dur_label': None}

    exp = d.get('expires_at')
    days_left = None
    expired = False
    if exp:
        exp_dt = datetime.datetime.fromisoformat(exp)
        days_left = (exp_dt - _now()).days
        expired = exp_dt <= _now()

    if t == 'official':
        dur_code = d.get('dur_code') or 'perm'
        dur_label = lic.DURATIONS.get(dur_code, (None, '永久'))[1]
        return {'type': 'official', 'type_label': _TYPE_LABEL.get(t), 'valid': True,
                'days_left': None, 'expires_at': exp,
                'need_login_block': False, 'learn_expired': False,
                'dur_label': dur_label,
                'feature_code': fc, 'feature_code_valid': fc_valid,
                'feature_code_expire_at': fc_expire}
    if t == 'temp':
        return {'type': 'temp', 'type_label': _TYPE_LABEL.get(t), 'valid': not expired,
                'days_left': days_left, 'expires_at': exp,
                'need_login_block': expired, 'learn_expired': False,
                'feature_code': fc, 'feature_code_valid': fc_valid,
                'feature_code_expire_at': fc_expire}
    if t == 'learn':
        return {'type': 'learn', 'type_label': _TYPE_LABEL.get(t), 'valid': not expired,
                'days_left': days_left, 'expires_at': exp,
                'need_login_block': False, 'learn_expired': expired,
                'feature_code': fc, 'feature_code_valid': fc_valid,
                'feature_code_expire_at': fc_expire}
    return {'type': None, 'type_label': '未授权（自由使用）', 'valid': True,
            'days_left': None, 'expires_at': None,
            'need_login_block': False, 'learn_expired': False,
            'feature_code': fc, 'feature_code_valid': fc_valid,
            'feature_code_expire_at': fc_expire, 'dur_label': None}


def activate(key):
    """校验并写入授权，返回 (ok, msg, status_dict)。"""
    k = lic.normalize_key(key)
    if not k:
        return (False, '请输入授权密钥', None)
    d = load_auth()
    now = _now()

    # 临时 / 学习（与机器无关）
    typ, err = lic.classify_key(key)
    if typ == 'temp':
        if d.get('used_temp') and (d.get('type') != 'temp' or _expired(d)):
            return (False, '临时授权仅可使用一次，且已过期，无法重复使用', None)
        exp = (now + datetime.timedelta(days=lic.TEMP_DAYS)).isoformat()
        nd = {'type': 'temp', 'key': lic.normalize_key(lic.TEMP_CODE),
              'activated_at': now.isoformat(), 'expires_at': exp,
              'used_temp': True, 'used_learn': bool(d.get('used_learn', False)),
              'feature_code': d.get('feature_code') or lic.feature_code(),
              'dur_code': None}
        save_auth(nd)
        return (True, '已激活临时授权（%d 天）' % lic.TEMP_DAYS, status())
    if typ == 'learn':
        if d.get('used_learn') and (d.get('type') != 'learn' or _expired(d)):
            return (False, '学习授权仅可使用一次，且已过期，无法重复使用', None)
        exp = (now + datetime.timedelta(days=lic.LEARN_DAYS)).isoformat()
        nd = {'type': 'learn', 'key': lic.normalize_key(lic.LEARN_CODE),
              'activated_at': now.isoformat(), 'expires_at': exp,
              'used_temp': bool(d.get('used_temp', False)), 'used_learn': True,
              'feature_code': d.get('feature_code') or lic.feature_code(),
              'dur_code': None}
        save_auth(nd)
        return (True, '已激活学习授权（%d 天）' % lic.LEARN_DAYS, status())

    # 正式授权：需结合本机特征码 + 时长码校验
    fc = d.get('feature_code') or lic.feature_code()
    dur = lic.match_official_duration(key, fc)
    if dur is None:
        return (False, '授权密钥无效（与本机特征码不匹配）', None)
    fc_valid, _ = lic.feature_code_valid(fc)
    if not fc_valid:
        return (False, '特征码已过期（生成超过 %d 天），请重新生成特征码后再获取授权密钥'
                 % lic.FEATURE_CODE_VALID_DAYS, None)
    days = lic.DURATIONS[dur][0]
    exp = None if days is None else (now + datetime.timedelta(days=days)).isoformat()
    nd = {'type': 'official', 'key': k,
          'activated_at': now.isoformat(), 'expires_at': exp,
          'used_temp': bool(d.get('used_temp', False)),
          'used_learn': bool(d.get('used_learn', False)),
          'feature_code': fc, 'dur_code': dur}
    save_auth(nd)
    return (True, '已激活正式授权（%s）' % lic.DURATIONS[dur][1], status())


def feature_code():
    """返回当前存储（或新生成）的离线授权特征码。"""
    d = load_auth()
    return d.get('feature_code') or lic.feature_code()


def feature_code_info():
    """返回特征码详情：特征码 / 是否有效 / 失效时间。"""
    fc = feature_code()
    valid, expire = lic.feature_code_valid(fc)
    return {'feature_code': fc, 'feature_code_valid': valid,
            'feature_code_expire_at': expire}


def regenerate_feature_code():
    """重新生成带当前时间戳的离线授权特征码并持久化。返回最新详情。"""
    d = load_auth()
    d['feature_code'] = lic.feature_code()
    save_auth(d)
    return feature_code_info()


def _seed_temp():
    """写入默认 7 天临时授权（内部使用）。"""
    now = _now()
    exp = (now + datetime.timedelta(days=lic.TEMP_DAYS)).isoformat()
    nd = {'type': 'temp', 'key': lic.normalize_key(lic.TEMP_CODE),
          'activated_at': now.isoformat(), 'expires_at': exp,
          'used_temp': True, 'used_learn': False,
          'feature_code': lic.feature_code(), 'dur_code': None}
    save_auth(nd)


def ensure_seed():
    """首次运行（无 auth.json 文件）时自动授予默认 7 天临时授权。"""
    if os.path.exists(AUTH_PATH):
        # 兼容旧版：若缺少特征码字段则补写
        d = load_auth()
        if not d.get('feature_code'):
            d['feature_code'] = lic.feature_code()
            save_auth(d)
        return
    _seed_temp()


def deactivate():
    """删除当前授权：重置为默认 7 天临时授权。返回最新状态字典。"""
    _seed_temp()
    return status()
