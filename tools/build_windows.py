"""Assemble a portable Windows x64 distribution without a system Python."""
from pathlib import Path
import subprocess
import sys
import shutil
import zipfile
import urllib.request
import tempfile
import struct

cache=Path('build/windows')
cache.mkdir(parents=True,exist_ok=True)
for name,url in [('python','https://www.python.org/ftp/python/3.13.9/python-3.13.9-embed-amd64.zip'),
                 ('ffmpeg','https://www.gyan.dev/ffmpeg/builds/packages/ffmpeg-9.1-essentials_build.zip')]:
    path=cache/(name+'.zip')
    if not path.exists():
        subprocess.run(['curl','-fLsS',url,'-o',str(path)],check=True)
    with zipfile.ZipFile(path) as z:
        assert z.testzip() is None
subprocess.run([sys.executable,'-m','pip','download','--only-binary=:all:','--platform','win_amd64','--python-version','3.13',
                '--dest',str(cache),'PySide6-Essentials==6.12.0'],check=True)
rc=Path('build/app.rc')
rc.write_text('1 ICON "../unicalisator/assets/icon.ico"\n')
exe=cache/'AIWA Uniquifier.exe'
subprocess.run([sys.executable,'-m','ziglang','cc','-target','x86_64-windows-gnu','-Os','-municode',
                '-Wl,--subsystem,windows','tools/launcher.c',str(rc),'-o',str(exe)],check=True)
data=exe.read_bytes()
assert data[struct.unpack_from('<I',data,60)[0]+92:][:2]==b'\x02\x00'
Path('dist').mkdir(exist_ok=True)
with tempfile.TemporaryDirectory(dir='build') as tmp:
    root=Path(tmp)/'AIWA Uniquifier'
    runtime=root/'runtime'
    runtime.mkdir(parents=True)
    shutil.copy2(exe,root)
    (root/'Test-NVENC.cmd').write_text(Path('tools/Test-NVENC.cmd').read_text(),encoding='ascii',newline='\r\n')
    with zipfile.ZipFile(cache/'python.zip') as z: z.extractall(runtime)
    (runtime/'python313._pth').write_text('python313.zip\n.\n')
    for package in ('pyside6_essentials','shiboken6'):
        with zipfile.ZipFile(next(cache.glob(package+'-6.12.0-*.whl'))) as z:
            z.extractall(runtime)
    dest=runtime/'unicalisator'
    shutil.copytree('unicalisator',dest,ignore=shutil.ignore_patterns('.DS_Store','__pycache__','*.swift','*.icns'))
    (dest/'bin').mkdir()
    with zipfile.ZipFile(cache/'ffmpeg.zip') as z:
        for item in z.namelist():
            if Path(item).name.lower() in ('ffmpeg.exe','ffprobe.exe','license','license.txt','readme.txt'):
                (dest/'bin'/Path(item).name).write_bytes(z.read(item))
    for name in ('PySide6/plugins/platforms/qwindows.dll','shiboken6/Shiboken.pyd','unicalisator/bin/ffmpeg.exe',
                 'unicalisator/bin/ffprobe.exe','pythonw.exe','unicalisator/assets/piano.mp3','PySide6/QtWidgets.pyd'):
        assert (runtime/name).is_file(),name
    shutil.make_archive('dist/AIWA-Uniquifier-1.5.5-Windows-x64','zip',tmp,'AIWA Uniquifier')
