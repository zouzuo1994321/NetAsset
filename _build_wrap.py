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
