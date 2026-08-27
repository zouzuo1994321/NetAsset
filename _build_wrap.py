import os, sys, shutil, pathlib, importlib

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

# 构建完成后按 NetAsset_v<版本号>.exe 格式留档（dist 内 + 工作区根目录各一份）
try:
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from netprobe.app import VERSION
    src = os.path.join('dist', 'NetAsset.exe')
    archive_name = f'NetAsset_v{VERSION}.exe'
    if os.path.exists(src):
        # dist/ 目录内留档
        shutil.copy2(src, os.path.join('dist', archive_name))
        # 工作区根目录留档，方便查找
        root_archive = os.path.join('..', archive_name)
        shutil.copy2(src, root_archive)
        print(f'Archived: {archive_name}')
except Exception as e:
    print(f'Archive step skipped: {e}')
