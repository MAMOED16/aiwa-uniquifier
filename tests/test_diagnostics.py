import json
from dataclasses import replace
import platform
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unicalisator.core import Settings, run_batch


@unittest.skipUnless(platform.system()=='Darwin' and shutil.which('xcrun') and shutil.which('ffmpeg'), 'Mac with Swift/Metal required')
class DiagnosticsTests(unittest.TestCase):
    def test_metal_metrics_and_stage_timings(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp); source=folder/'source.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=160x200:r=30:d=1',
                '-c:v','libx264',str(source)],check=True)
            cfg=Settings(variants=1,extend=False,black_frames=False,blur=0,encoder='hevc_videotoolbox',diagnostics=True,seed=42)
            result=run_batch(source,folder/'out',cfg)
            self.assertEqual(result['failed'],[])
            report=result['reports'][result['completed'][0]]
            metrics=report['native_metrics']
            self.assertTrue(metrics['hardware_encoder_required'])
            self.assertGreater(metrics['gpu_tasks'],0)
            self.assertGreater(metrics['gpu_kernel_seconds'],0)
            self.assertGreater(metrics['main_wall_seconds'],0)
            self.assertGreater(metrics['output_frames'],metrics['source_frames_rendered'])
            self.assertTrue(any(s['stage']=='rendering' and s['seconds']>0 for s in report['stage_timings']))
            ordinary=run_batch(source,folder/'ordinary',replace(cfg,diagnostics=False))
            self.assertEqual(ordinary['failed'],[])
            other=ordinary['reports'][ordinary['completed'][0]]
            self.assertIsNone(other['native_metrics']['gpu_kernel_seconds'])
            def frame(path):
                return subprocess.check_output(['ffmpeg','-v','error','-i',path,'-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'])
            a,b=frame(result['completed'][0]),frame(ordinary['completed'][0])
            self.assertEqual(len(a),len(b))
            self.assertLess(sum(abs(x-y) for x,y in zip(a,b))/len(a),2.0)

