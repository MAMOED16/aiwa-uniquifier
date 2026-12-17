import json
import platform
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from unicalisator.core import Runner, Settings, probe, recipe
from unicalisator.mac_gpu import build_worker
from unicalisator.segments import render_segmented


@unittest.skipUnless(platform.system() == 'Darwin' and shutil.which('xcrun'), 'Apple hardware required')
class SegmentTests(unittest.TestCase):
    def test_reused_prefixes_keep_every_frame_and_timestamp(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root/'source.mp4'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i',
                            'color=white:s=160x200:r=30:d=2', '-c:v', 'libx264', str(source)], check=True)
            media, _ = probe(source)
            worker = build_worker()
            for fps, markers in [(60, True), (59.94, True), (50, False)]:
                with self.subTest(fps=fps, markers=markers):
                    folder = root/str(fps)
                    folder.mkdir()
                    rec = recipe(media, Settings(fps=fps, extend=False,blur=0,color=False, seed=42), 1)
                    main, total = 121, 1137
                    black = [0, main-1, main, main+1, main+180, main+479, total-1] if markers else []
                    rec.update(main=main/fps, duration=total/fps, black=black)
                    output = folder/'video.mp4'
                    runner = Runner(threading.Event(), lambda e: None)
                    log = render_segmented(worker, media, rec, 1000, output, None, runner)
                    metrics = json.loads(next(s.split('=', 1)[1] for s in log.splitlines() if s.startswith('NATIVE_METRICS=')))
                    self.assertLess(metrics['encoded_frames'], total)
                    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror', '-i', str(output),
                        '-vf', 'scale=1:1', '-fps_mode', 'passthrough', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'])
                    self.assertEqual(len(raw), total)
                    self.assertEqual([n for n, value in enumerate(raw) if value < 3], black)
                    frames = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                        '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(output)]))['frames']
                    self.assertEqual(len(frames), total)
                    for n, frame in enumerate(frames):
                        self.assertAlmostEqual(float(frame['best_effort_timestamp_time']), n/fps, delta=2/600000)

