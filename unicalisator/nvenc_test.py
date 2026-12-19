"""Offline comparison for the portable Windows build. Only share the CSV."""
import csv
import re
import subprocess
import tempfile
import time
from pathlib import Path

from .core import PROCESS_FLAGS, Settings, binary, run_batch


def similarity(source, result, seconds):
    # Neutral export, same resolution, 30fps grid. Compare the moving clip only.
    graph = ('[0:v:0]setpts=PTS-STARTPTS,fps=30,scale=out_range=tv,format=yuv420p[ref];'
             '[1:v:0]setpts=PTS-STARTPTS,format=yuv420p[enc];'
             '[enc][ref]ssim=shortest=1')
    p = subprocess.run([binary('ffmpeg'), '-hide_banner', '-nostats', '-nostdin',
        '-t', str(seconds), '-i', str(source), '-t', str(seconds), '-i', str(result),
        '-an', '-filter_complex', graph, '-f', 'null', '-'], capture_output=True,
        encoding='utf-8', errors='replace', creationflags=PROCESS_FLAGS)
    match = re.search(r'SSIM .*All:([0-9.]+)', p.stderr)
    return match.group(1) if match and not p.returncode else ''


def measure(sources, folder, engine=run_batch):
    report = folder/'NVENC.csv'
    with report.open('w', encoding='utf-8-sig', newline='') as f:
        writer = csv.writer(f, delimiter=';')
        writer.writerow(['clip','mode','encoder','status','width','height','main_seconds','target_kbps',
                         'CQ','MB','slate_KB','encode_seconds','probe_seconds','total_seconds','SSIM','CQ_probes_kbps'])
        for number, source in enumerate(sources, 1):
            for mode in ('fast','quality'):
                print(f'{number}/{len(sources)}  {mode}', flush=True)
                cfg = Settings(encoder='hevc_nvenc' if mode=='fast' else 'libx265', mode=mode, fps=30, speech_mono=True,
                    duration_min=600, duration_max=600, target_mb=30, seed=42, speed_min=1,
                    speed_max=1, color=False, black_frames=False, device='none')
                try:
                    started = time.monotonic()
                    run = engine(source, folder/mode, cfg)
                    elapsed_total = time.monotonic() - started
                    if run['failed']:
                        raise RuntimeError(run['failed'][0]['error'])
                    name, data = next(iter(run['reports'].items()))
                    rc = data['rate_control']
                    rec = data['recipe']
                    def elapsed(stage):
                        return round(sum(t['seconds'] for t in data['stage_timings'] if t['stage']==stage), 2)
                    score = similarity(source, name, rec['main'])
                    status = 'compact' if rc.get('compact') else 'CFR'
                    writer.writerow([number, mode, data['encoder'], status, *rec['dimensions'], round(rec['main'], 3),
                        rc.get('target_kbps',''), rc.get('quality') or '', round(data['bytes']/1e6,3),
                        round(rc['compact']['bytes']/1000,2) if rc.get('compact') else '',
                        round(elapsed('rendering')+elapsed('x265_analysis'),2), elapsed('quality_probe'), round(elapsed_total,2), score,
                        ' '.join(f'{q}={kbps:.0f}' for q,kbps in rc.get('measurements', []))])
                except Exception as exc:
                    print(str(exc), flush=True)
                    writer.writerow([number, mode, cfg.encoder, 'error', *(['']*12)])
                f.flush()
    return report


def main():
    from PySide6.QtWidgets import QApplication, QFileDialog
    app = QApplication([])
    files, _ = QFileDialog.getOpenFileNames(None, 'Выберите видео до 10 минут', '', 'Видео (*.mp4 *.mov *.mkv)')
    if not files:
        return
    dest = QFileDialog.getExistingDirectory(None, 'Куда сохранить тестовые MP4 и NVENC.csv?')
    if not dest:
        return
    folder = Path(tempfile.mkdtemp(prefix='AIWA-NVENC-', dir=dest))
    print(measure([Path(f) for f in files], folder))
    app.quit()


if __name__ == '__main__':
    main()
