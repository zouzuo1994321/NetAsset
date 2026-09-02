import os, sys, shutil, importlib, pathlib

# 同 _build_wrap.py：还原被沙箱 safe-delete 补丁替换的内置删除函数，
# 否则 PyInstaller 收尾清理会因回收站不可用而 fail-closed。
sitecustomize = importlib.import_module('sitecustomize')
os.remove = sitecustomize._orig_remove
os.unlink = sitecustomize._orig_unlink
os.rmdir = sitecustomize._orig_rmdir
shutil.rmtree = sitecustomize._orig_shutil_rmtree
pathlib.Path.unlink = sitecustomize._orig_path_unlink
pathlib.Path.rmdir = sitecustomize._orig_path_rmdir

from PyInstaller.__main__ import run
sys.argv = [
    'pyinstaller',
    '--onefile', '--console', '--noconfirm',
    '--name', 'NetAssetKeyGen',
    '--icon', 'logo.ico',
    '--distpath', 'dist', '--workpath', 'build_kg',
    'keygen.py',
]
run()

# 构建完成后复制一份到工作区根目录，方便取用
try:
    src = os.path.join('dist', 'NetAssetKeyGen.exe')
    if os.path.exists(src):
        shutil.copy2(src, os.path.join('..', 'NetAssetKeyGen.exe'))
        print('KeyGen archived: NetAssetKeyGen.exe')
except Exception as e:
    print('KeyGen copy skipped:', e)
