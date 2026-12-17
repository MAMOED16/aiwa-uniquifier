"""Run from repository root with pip install -e '.[desktop,build]'."""
from pathlib import Path
import shutil
import subprocess
import sys
from unicalisator.mac_gpu import build_worker

root=Path.cwd()
assets=root/'unicalisator'/'assets'
args=[sys.executable,'-m','PyInstaller','--noconfirm','--windowed','--onedir',
      '--name','AIWA Uniquifier','--specpath','build','--paths',str(root),
      '--osx-bundle-identifier','studio.aiwa.uniquifier','--icon',str(assets/'icon.icns'),
      '--add-data',f'{assets}:assets','--exclude-module','PySide6.QtWebEngineCore']
for path in (shutil.which('ffmpeg'),shutil.which('ffprobe'),build_worker()):
    args.extend(['--add-binary',f'{path}:bin'])
subprocess.run([*args,str(root/'tools'/'entry.py')],check=True)
app=root/'dist'/'AIWA Uniquifier.app'
plist=app/'Contents'/'Info.plist'
subprocess.run(['plutil','-replace','CFBundleShortVersionString','-string','1.3.1',str(plist)],check=True)
subprocess.run(['plutil','-replace','CFBundleVersion','-string','131',str(plist)],check=True)
subprocess.run(['codesign','--force','--sign','-',str(app)],check=True)
subprocess.run(['codesign','--verify','--deep','--strict',str(app)],check=True)
subprocess.run(['ditto','-c','-k','--sequesterRsrc','--keepParent',str(app),str(root/'dist'/'AIWA-Uniquifier-1.3.1-macOS-arm64.zip')],check=True)
