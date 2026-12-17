import subprocess
import tempfile
import unittest
from pathlib import Path
from dataclasses import replace
from unicalisator.core import Settings,run_batch,probe


class ReleaseTests(unittest.TestCase):
    def test_shared_queue_clean_output_and_profiles(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            out=root/'results'
            src=root/'Сцена один.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=160x200:r=30:d=1.2',
                            '-c:v','libx264','-metadata','title=PRIVATE',str(src)],check=True)
            other=root/'other'
            other.mkdir()
            copy=other/src.name
            copy.write_bytes(src.read_bytes())
            third=root/'third.mov'
            third.write_bytes(src.read_bytes())
            files=[src,copy,third]
            image=root/'test.png'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=red:s=100x80','-frames:v','1',str(image)],check=True)
            stages=[]
            cfg=Settings(variants=1,workers=7,target_mb=50,encoder='libx265',extend=False,overlay=str(image),
                         device='Galaxy S25 Ultra',fps=90,speed_min=.9,speed_max=1.1)
            run=run_batch(files,out,cfg,stages.append)
            self.assertFalse(run['failed'],run['failed'])
            self.assertEqual(len(run['completed']),3)
            self.assertEqual({p.name for p in out.iterdir()},{'Сцена один','Сцена один (2)','third'})
            first_end=next(i for i,e in enumerate(stages) if e['stage']=='complete')
            self.assertEqual({e['source'] for e in stages[:first_end] if e.get('phase')=='rendering'},{0,1,2})
            for name in run['completed']:
                info,meta=probe(Path(name))
                self.assertAlmostEqual(info.fps,90,places=3)
                self.assertEqual(meta['format']['tags']['model'],cfg.device)
                self.assertNotIn('PRIVATE',str(meta))
                self.assertNotIn('Lavf',str(meta['format']['tags']))
                self.assertEqual(len([e for e in run['reports'][name]['stage_timings'] if e['stage']=='rendering']),1)
            original=Path(run['completed'][0]).read_bytes()
            again=run_batch(src,out,replace(cfg,device='iPhone 16',fps=25,blur=0,overlay='',target_mb=200))
            self.assertFalse(again['failed'],again['failed'])
            self.assertEqual(Path(again['completed'][0]).name,'Сцена один_002.mp4')
            self.assertEqual(Path(run['completed'][0]).read_bytes(),original)
            self.assertTrue(all(p.suffix=='.mp4' for p in out.rglob('*') if p.is_file()))

    def test_invalid_file_does_not_stop_siblings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'good.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=160x200:r=30:d=1.2',
                            '-c:v','libx264',str(source)],check=True)
            cfg=Settings(variants=1,extend=False,encoder='libx265')
            run=run_batch([root/'gone.mov',source],root/'out',cfg)
            self.assertEqual(len(run['failed']),1)
            self.assertEqual(len(run['completed']),1)
