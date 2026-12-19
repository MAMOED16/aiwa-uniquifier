import json
import platform
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from unicalisator.core import Runner, Settings, probe, recipe
from unicalisator.mac_gpu import build_worker, render_video


@unittest.skipUnless(platform.system() == 'Darwin' and shutil.which('xcrun'), 'Apple hardware required')
class SegmentTests(unittest.TestCase):
    def test_apple_q_cfr_keeps_every_frame_and_timestamp(self):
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
                    log = render_video(worker, media, dict(rec,quality=55), output, None, runner)
                    metrics = json.loads(next(s.split('=', 1)[1] for s in log.splitlines() if s.startswith('NATIVE_METRICS=')))
                    self.assertEqual(metrics['output_frames'], total)
                    raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror', '-i', str(output),
                        '-vf', 'scale=1:1', '-fps_mode', 'passthrough', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'])
                    self.assertEqual(len(raw), total)
                    self.assertEqual([n for n, value in enumerate(raw) if value < 3], black)
                    frames = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
                        '-show_entries', 'frame=best_effort_timestamp_time', '-of', 'json', str(output)]))['frames']
                    self.assertEqual(len(frames), total)
                    for n, frame in enumerate(frames):
                        self.assertAlmostEqual(float(frame['best_effort_timestamp_time']), n/fps, delta=2/600000)



@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class PortableSegmentTests(unittest.TestCase):
    def test_tail_frames_and_audio(self):
        from unicalisator.core import run_batch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/'clip.mp4'
            art = root/'image.png'
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=white:s=320x400:r=30:d=2',
                '-f', 'lavfi', '-i', 'sine=d=2', '-c:v', 'libx264', '-c:a', 'aac', '-colorspace', 'bt709',
                '-color_trc', 'bt709', '-color_primaries', 'bt709', str(src)], check=True)
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=100x120',
                '-frames:v', '1', str(art)], check=True)
            cfg = Settings(mode='quality', compact_tail=False, fps=30, speed_min=1, speed_max=1, duration_min=26,
                           duration_max=26, seed=124, music=str(src), image=str(art), overlay=str(art),
                           opacity=12, blur=.4, device='none')
            result = run_batch(src, root/'out', cfg)
            self.assertFalse(result['failed'], result['failed'])
            name = result['completed'][0]
            report = result['reports'][name]
            self.assertIsNone(report['rate_control']['compact'])
            self.assertEqual(report['encoder'], 'libx265')
            self.assertEqual([e['stage'] for e in report['stage_timings'] if e['stage'] in ('rendering','x265_analysis')],
                             ['x265_analysis','rendering'])
            media, _ = probe(Path(name))
            self.assertAlmostEqual(media.video_duration, 26, delta=.001)
            self.assertAlmostEqual(media.audio_duration, 26, delta=.03)
            raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror', '-i', name, '-vf',
                'scale=1:1', '-fps_mode', 'passthrough', '-pix_fmt', 'gray', '-f', 'rawvideo', '-'])
            self.assertEqual(len(raw), 26*30)
            self.assertEqual([i for i, v in enumerate(raw) if v < 3], report['recipe']['black'])
            self.assertGreater(raw[59], raw[60]+50)
            self.assertGreater(raw[60], 25)
