#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
NetAsset 授权密钥生成软件（离线）

用途：根据「用户的离线授权特征码」生成对应授权密钥，便于离线给其他使用人授权。
  - 临时授权：通用固定码（7 天，仅可使用一次；亦为系统默认授权）
  - 学习授权：通用固定码（999 天，仅可使用一次）
  - 正式授权：由「用户机器显示的离线授权特征码」经加密算法生成，支持时长：
        1 个月 / 3 个月 / 6 个月 / 1 年 / 3 年 / 5 年 / 永久

本文件内算法与 NetAsset/netprobe/lic.py 完全一致（含 SECRET），请勿修改。
临时 / 学习 为通用码，任何人运行本工具都能得到，可直接写入 README；
正式授权密钥需结合每台机器的特征码，无法从 README 推导。

依赖：仅 Python 标准库（无需安装任何第三方包）。
用法：
  交互模式：  python keygen.py
  命令行：    python keygen.py --show-feature            # 显示本机特征码
             python keygen.py --feature XXXX-... --type official --duration 1y
             python keygen.py --feature XXXX-... --type temp
             python keygen.py --feature XXXX-... --type learn
             python keygen.py --verify --feature XXXX-... --key XXXX-...
"""
import os
import sys
import uuid
import json
import hashlib
import hmac
import argparse
import datetime

# ===== 与 NetAsset/netprobe/lic.py 完全一致（请勿修改） =====
SECRET = b'NetAsset-Aperture-License-v1-8f3c2a'
TEMP_CODE = '0000-0000-0000-0000-0000'
LEARN_CODE = '9999-9999-9999-9999-9999'
TEMP_DAYS = 7
LEARN_DAYS = 999
FEATURE_CODE_VALID_DAYS = 7

# 新版特征码结构：48 位十六进制 = 8 位时间戳 + 40 位机器哈希
FEATURE_CODE_HEX_LEN = 48
FEATURE_CODE_TS_HEX_LEN = 8

# 正式授权时长体系（与 lic.py 完全一致）
DURATIONS = {
    '1m': (30, '1 个月'),
    '3m': (90, '3 个月'),
    '6m': (180, '6 个月'),
    '1y': (365, '1 年'),
    '3y': (1095, '3 年'),
    '5y': (1825, '5 年'),
    'perm': (None, '永久'),
}
DUR_CHOICES = list(DURATIONS.keys())


def machine_fingerprint():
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


def _format_hex_groups(raw):
    raw = (raw or '').upper()
    return '-'.join(raw[i:i + 4] for i in range(0, len(raw), 4))


def _strip_feature_code(fc):
    return ''.join(c for c in (fc or '').upper() if c in '0123456789ABCDEF')


def _is_old_format(fc_clean):
    return len(fc_clean) == 110 and fc_clean[:14].isdigit()


def normalize_feature_code(fc):
    clean = _strip_feature_code(fc)
    if _is_old_format(clean):
        return '-'.join([clean[:14]] + [clean[i:i + 4] for i in range(14, 110, 4)])
    if len(clean) == FEATURE_CODE_HEX_LEN:
        return _format_hex_groups(clean)
    return (fc or '').strip().upper()


def parse_feature_code_ts(fc):
    """解析特征码时间戳（YYYYMMDDHHMMSS），兼容旧/新格式。"""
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


def feature_code(fp=None, ts=None):
    if fp is None:
        fp = machine_fingerprint()
    if ts is None:
        unix_ts = int(datetime.datetime.utcnow().timestamp())
    elif isinstance(ts, (int, float)):
        unix_ts = int(ts)
    else:
        try:
            dt = datetime.datetime.strptime(str(ts), '%Y%m%d%H%M%S')
            unix_ts = int(dt.timestamp())
        except Exception:
            unix_ts = int(datetime.datetime.utcnow().timestamp())
    ts_hex = format(unix_ts, '08X')
    h = hashlib.sha512(fp.encode('utf-8')).hexdigest()
    mh = h[:40].upper()
    return _format_hex_groups(ts_hex + mh)


def official_key(fc, dur='perm'):
    fc = normalize_feature_code(fc)
    dur = dur if dur in DURATIONS else 'perm'
    raw = hmac.new(SECRET, ('%s|%s' % (fc, dur)).encode('utf-8'), hashlib.sha256).hexdigest()
    return '-'.join(raw[i:i + 4] for i in (0, 4, 8, 12, 16)).upper()


def normalize_key(key):
    return (key or '').strip().upper().replace(' ', '')


def match_official_duration(key, fc):
    k = normalize_key(key)
    fc = normalize_feature_code(fc)
    if not k or not fc:
        return None
    for dur in DURATIONS:
        if k == official_key(fc, dur):
            return dur
    return None


def classify_key(key, fp=None):
    k = normalize_key(key)
    if not k:
        return (None, 'empty')
    if k == normalize_key(TEMP_CODE):
        return ('temp', None)
    if k == normalize_key(LEARN_CODE):
        return ('learn', None)
    if fp is not None and k == official_key(feature_code(fp)):
        return ('official', None)
    return (None, 'invalid')
# ===========================================================


def gen(type_name, fc, dur='perm'):
    if type_name == 'temp':
        return TEMP_CODE, '%d 天' % TEMP_DAYS
    if type_name == 'learn':
        return LEARN_CODE, '%d 天' % LEARN_DAYS
    if type_name == 'official':
        if not fc:
            return None, '需要用户提供其机器的离线授权特征码'
        if dur not in DURATIONS:
            return None, '未知授权时长'
        return official_key(fc, dur), DURATIONS[dur][1]
    return None, '未知类型'


def interactive():
    print('=' * 52)
    print('   NetAsset 授权密钥生成软件（离线）')
    print('=' * 52)
    print('本机离线授权特征码：', feature_code())
    print('（将用户机器显示的「离线授权特征码」发给你可以生成其正式密钥）')
    print('-' * 52)
    while True:
        print('\n请选择：')
        print('  1) 显示本机离线授权特征码')
        print('  2) 生成【临时授权】码（7 天，通用，系统默认授权）')
        print('  3) 生成【学习授权】码（999 天，通用）')
        print('  4) 生成【正式授权】密钥（需用户输入特征码）')
        print('  5) 校验密钥类型')
        print('  0) 退出')
        try:
            c = input('> ').strip()
        except (EOFError, KeyboardInterrupt):
            print(); break
        if c == '0':
            break
        elif c == '1':
            print('本机离线授权特征码：', feature_code())
        elif c == '2':
            print('临时授权码：', TEMP_CODE, '（%d 天，仅可使用一次，系统默认授权）' % TEMP_DAYS)
        elif c == '3':
            print('学习授权码：', LEARN_CODE, '（%d 天，仅可使用一次）' % LEARN_DAYS)
        elif c == '4':
            fc = input('请输入用户的离线授权特征码：').strip()
            print('请选择授权时长：')
            for i, d in enumerate(DUR_CHOICES, 1):
                print('  %d) %s' % (i, DURATIONS[d][1]))
            sel = input('> ').strip()
            dur = DUR_CHOICES[int(sel) - 1] if sel.isdigit() and 1 <= int(sel) <= len(DUR_CHOICES) else 'perm'
            key, dur_label = gen('official', fc, dur)
            if key:
                print('正式授权密钥：', key, '（%s）' % dur_label)
            else:
                print('错误：', dur_label)
        elif c == '5':
            fc = input('请输入该密钥对应的离线授权特征码（校验正式密钥时需要）：').strip()
            key = input('请输入待校验的密钥：').strip()
            t, err = classify_key(key, machine_fingerprint() if not fc else None)
            if err == 'empty':
                print('错误：密钥为空')
            elif err == 'invalid':
                # 用给定特征码再校验一次（针对其他机器）
                if fc and match_official_duration(key, fc):
                    print('类型：正式授权（基于输入的特征码校验通过，时长：%s）' % DURATIONS[match_official_duration(key, fc)][1])
                else:
                    print('无效密钥')
            else:
                print('类型：', {'temp': '临时授权', 'learn': '学习授权', 'official': '正式授权'}[t])
        else:
            print('无效选择')


def main():
    ap = argparse.ArgumentParser(description='NetAsset 授权密钥生成软件（离线）')
    ap.add_argument('--show-feature', action='store_true', help='显示本机离线授权特征码')
    ap.add_argument('--feature', help='用户的离线授权特征码（生成/校验正式密钥时使用）')
    ap.add_argument('--type', choices=['temp', 'learn', 'official'], help='生成类型')
    ap.add_argument('--duration', choices=DUR_CHOICES, help='正式授权时长：%s' % '/'.join(DUR_CHOICES))
    ap.add_argument('--key', help='待校验的密钥')
    ap.add_argument('--verify', action='store_true', help='校验密钥类型')
    args = ap.parse_args()

    if args.show_feature:
        print(feature_code())
        return
    if args.verify:
        t, err = classify_key(args.key, machine_fingerprint() if not args.feature else None)
        if err == 'invalid' and args.feature and match_official_duration(args.key, args.feature):
            print('official')
        elif err == 'empty':
            print('error: empty key')
        elif err == 'invalid':
            print('invalid')
        else:
            print(t)
        return
    if args.type:
        if args.type == 'official' and not args.duration:
            print('error: 生成正式授权需指定 --duration（%s）' % '/'.join(DUR_CHOICES))
            sys.exit(1)
        key, dur = gen(args.type, args.feature, args.duration or 'perm')
        if key:
            print(key)
        else:
            print('error:', dur)
            sys.exit(1)
        return
    interactive()


if __name__ == '__main__':
    main()
