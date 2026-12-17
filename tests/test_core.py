import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from unicalisator.core import Media, Settings, dimensions, recipe, run_batch, probe, frame_expression, ExportError, video_rate


class PlanningTests(unittest.TestCase):
    def setUp(self):
        self.media=Media('unused',1080,1350,60,60,0,60,0,0,1,30,1)

    def test_dimensions(self):
        self.assertEqual(dimensions(self.media,720),(720,900))
        self.assertEqual(dimensions(self.media,0),(1080,1350))

    def test_target_size_limits(self):
        self.assertEqual(Settings().target_mb, 100)
        for mb in (10, 49, 50, 200):
            Settings(target_mb=mb, extend=False).validate()
        for mb in (9, 201):
            with self.assertRaisesRegex(ExportError, 'Целевой размер'):
                Settings(target_mb=mb, extend=False).validate()

    def test_audio_budget_uses_actual_file_size(self):
        self.assertGreater(video_rate(30, 600, 60, 3100000), video_rate(30, 600, 60, 9700000))
        self.assertEqual(video_rate(10, 720, 60, 11520000), 100)
        self.assertLessEqual(video_rate(30, 600, 60, 3100000)*75000 + 3100000, 30000000)

    def test_workers_all_and_invalid(self):
        Settings(workers=0, extend=False).validate()
        with self.assertRaises(ExportError):
            Settings(workers=-1, extend=False).validate()

    def test_recipe_and_frame_schedule(self):
        cfg=Settings(black_frames=True)
        a=recipe(self.media,cfg,1)
        self.assertEqual(a,recipe(self.media,cfg,1))
        self.assertNotEqual(a,recipe(self.media,cfg,2))
        self.assertEqual(a['black'][0],0)
        self.assertTrue(all(180<=y-x<=360 for x,y in zip(a['black'],a['black'][1:])))
        self.assertGreaterEqual(a['main'],60/a['speed'])


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'),'FFmpeg required')
class IntegrationTests(unittest.TestCase):
    def test_long_black_schedule_compiles(self):
        expression=frame_expression(list(range(0,43200,180)))
        subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=s=16x16:d=0.1',
                        '-vf',f"drawbox=color=black:t=fill:enable='{expression}'",
                        '-frames:v','1','-f','null','-'],check=True)

    def test_export_and_extension(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); source=folder/'source.mp4'; music=folder/'music.wav'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=160x200:r=30:d=3',
                '-f','lavfi','-i','sine=frequency=440:duration=3','-c:v','libx264','-c:a','aac','-metadata','title=PRIVATE_SOURCE',str(source)],check=True)
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','sine=frequency=220:duration=1',str(music)],check=True)
            cfg=Settings(variants=2,black_frames=True,encoder='libx265',extend=True,
                         duration_min=5,duration_max=5,music=str(music),workers=2)
            result=run_batch(source,folder/'out',cfg)
            self.assertEqual(result['failed'],[],result['failed'])
            self.assertEqual(len(result['completed']),2)
            for name in result['completed']:
                path=Path(name); info,data=probe(path)
                self.assertAlmostEqual(info.duration,5,delta=.05)
                self.assertNotIn('PRIVATE_SOURCE',json.dumps(data))
                self.assertLessEqual(path.stat().st_size,100_000_000)
                pixels=subprocess.check_output(['ffmpeg','-v','error','-i',str(path),'-frames:v','1','-pix_fmt','gray','-f','rawvideo','-'])
                self.assertLess(sum(pixels)/len(pixels),3)
            self.assertNotEqual(Path(result['completed'][0]).read_bytes(),Path(result['completed'][1]).read_bytes())
            cancelled=threading.Event(); cancelled.set()
            with self.assertRaises(Exception): run_batch(source,folder/'cancel',cfg,cancel=cancelled)


if __name__=='__main__': unittest.main()
