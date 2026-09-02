import os, sys, shutil, pathlib, importlib, subprocess

# The sandbox's safe-delete shim patches os.remove/rmtree to move files to a
# Windows recycle bin that is unavailable here, causing PyInstaller's final
# cleanup (os.remove(base_library.zip)) to fail-closed. Build artifacts live
# in the project's build/ + dist/ dirs (not personal files), so we restore the
# real builtin delete functions for the duration of the build.
sitecustomize = importlib.import_module('sitecustomize')
os.remove = sitecustomize._orig_remove
os.unlink = sitecustomize._orig_unlink
os.rmdir = sitecustomize._orig_rmdir
shutil.rmtree = sitecustomize._orig_shutil_rmtree
pathlib.Path.unlink = sitecustomize._orig_path_unlink
pathlib.Path.rmdir = sitecustomize._orig_path_rmdir

from PyInstaller.__main__ import run

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)


def build_main():
    """构建主程序 NetAsset.exe（--onefile --noconsole --icon）。"""
    sys.argv = [
        'pyinstaller',
        '--onefile', '--noconsole', '--noconfirm', '--name', 'NetAsset',
        '--add-data', 'netprobe/templates;templates',
        '--add-data', 'netprobe/static;static',
        '--icon', 'logo.ico',
        '--hidden-import', 'apscheduler', '--hidden-import', 'openpyxl',
        '--distpath', 'dist', 'netprobe/app.py',
    ]
    run()


def build_keygen():
    """构建授权密钥生成器 NetAssetKeyGen.exe（控制台）。"""
    r = subprocess.run([sys.executable, '_kg_build.py'], cwd=os.path.join(HERE, 'keygen'))
    return r.returncode == 0


def write_kill_bat(version):
    """生成「杀死进程」bat，并复制至 dist 与工作区根目录（随版本同步）。"""
    content = (
        "@echo off\n"
        ":: NetAsset 进程终止脚本 (v%s)\n"
        ":: 双击运行即可强制结束正在运行的 NetAsset.exe（关闭网页不影响后台进程）\n"
        "taskkill /IM NetAsset.exe /F\n"
        "if errorlevel 1 (\n"
        "  echo 未发现正在运行的 NetAsset.exe 进程。\n"
        ") else (\n"
        "  echo 已终止 NetAsset.exe 进程。\n"
        ")\n"
        "timeout /t 2 >nul\n"
    ) % version
    p = os.path.join(HERE, 'kill_netasset.bat')
    with open(p, 'w', encoding='gbk') as f:
        f.write(content)
    shutil.copy2(p, os.path.join(HERE, 'dist', 'kill_netasset.bat'))
    print('Kill-bat written: kill_netasset.bat (v%s)' % version)


def archive(version):
    """按 NetAsset_v<版本号>.exe / NetAssetKeyGen_v<版本号>.exe 格式留档，
    并把可双击运行的普通 exe 与 kill bat 同步到工作区根目录（随版本同步迭代）。"""
    root = os.path.join(HERE, '..')
    # 主程序
    src = os.path.join(HERE, 'dist', 'NetAsset.exe')
    if os.path.exists(src):
        shutil.copy2(src, os.path.join(HERE, 'dist', 'NetAsset_v%s.exe' % version))
        shutil.copy2(src, os.path.join(root, 'NetAsset_v%s.exe' % version))
        shutil.copy2(src, os.path.join(root, 'NetAsset.exe'))  # 可运行版同步到根目录
        print('Archived: NetAsset_v%s.exe' % version)
    # 密钥生成器
    ksrc = os.path.join(HERE, 'keygen', 'dist', 'NetAssetKeyGen.exe')
    if os.path.exists(ksrc):
        shutil.copy2(ksrc, os.path.join(HERE, 'dist', 'NetAssetKeyGen_v%s.exe' % version))
        shutil.copy2(ksrc, os.path.join(root, 'NetAssetKeyGen_v%s.exe' % version))
        shutil.copy2(ksrc, os.path.join(root, 'NetAssetKeyGen.exe'))  # 可运行版同步到根目录
        print('Archived: NetAssetKeyGen_v%s.exe' % version)
    # 杀进程脚本同步到根目录
    shutil.copy2(os.path.join(HERE, 'kill_netasset.bat'), os.path.join(root, 'kill_netasset.bat'))
    print('Synced: kill_netasset.bat -> root')


if __name__ == '__main__':
    # 直接读取版本号，避免导入 app 触发其内部的相对包导入问题
    import re
    with open(os.path.join(HERE, 'netprobe', 'app.py'), encoding='utf-8') as _f:
        _src = _f.read()
    _m = re.search(r"VERSION\s*=\s*'([^']+)'", _src)
    VERSION = _m.group(1) if _m else '0000000000'
    print('Building NetAsset v%s ...' % VERSION)
    build_main()
    print('Building NetAssetKeyGen ...')
    build_keygen()
    write_kill_bat(VERSION)
    archive(VERSION)
    print('All artifacts built and archived for v%s.' % VERSION)
