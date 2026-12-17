import array
import json
import math
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unicalisator.core import Settings, run_batch


@unittest.skipUnless(shutil.which('ffmpeg'),'FFmpeg required')
class SyncTests(unittest.TestCase):
    def test_retiming_markers(self):
        self.check_retiming(False)

    def test_retiming_markers_with_tail(self):
        self.check_retiming(True)

    def test_mono_retiming_with_music(self):
        self.check_retiming(True, mono=True)

    def check_retiming(self, extend, mono=False):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp); source=root/'markers.mp4'
            video="color=c=black:s=160x200:r=30:d=4,drawbox=color=white:t=fill:enable='between(t,0.5,0.6)+between(t,1.5,1.6)+between(t,2.5,2.6)'"
            audio="aevalsrc=0.5*sin(2*PI*440*t)*(between(t\\,0.5\\,0.6)+between(t\\,1.5\\,1.6)+between(t\\,2.5\\,2.6)):s=48000:d=4"
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i',video,'-f','lavfi','-i',audio,'-c:v','libx264','-c:a','aac',str(source)],check=True)
            cfg=Settings(variants=1,speed_min=1.10,speed_max=1.10,color=False,black_frames=False,blur=0,encoder='auto',
                         extend=extend, speech_mono=mono, music=str(source), duration_min=8, duration_max=8)
            result=run_batch(source,root/'out',cfg)
            self.assertEqual(result['failed'],[],result['failed'])
            output=result['completed'][0]
            streams=result['reports'][output]['probe']['streams']
            audio_streams=[s for s in streams if s['codec_type']=='audio']
            self.assertEqual(len(audio_streams),1)
            self.assertEqual(audio_streams[0]['channels'],1 if mono else 2)
            if extend:
                self.assertAlmostEqual(float(audio_streams[0]['duration']),8,delta=.023)
            raw=subprocess.check_output(['ffmpeg','-v','error','-i',output,'-vf','scale=1:1','-pix_fmt','gray','-f','rawvideo','-'])
            frames=[i/60 for i,v in enumerate(raw) if v>180 and (i==0 or raw[i-1]<=180)]
            main=result['reports'][output]['recipe']['main']
            pcm=subprocess.check_output(['ffmpeg','-v','error','-i',output,'-t',str(main),'-vn','-ac','1','-ar','48000','-f','f32le','-'])
            values=array.array('f'); values.frombytes(pcm)
            rms=[math.sqrt(sum(x*x for x in values[i:i+480])/480) for i in range(0,len(values),480)]
            peaks=[i*.01 for i,v in enumerate(rms) if v>.02 and (i==0 or rms[i-1]<=.02)]
            self.assertEqual(len(frames),3,frames)
            self.assertEqual(len(peaks),3,peaks)
            offsets=[a-v for a,v in zip(peaks,frames)]
            self.assertTrue(all(abs(v)<=.04 for v in offsets),offsets)
            self.assertLessEqual(max(offsets)-min(offsets),.02+1e-6)
            print('\nMeasured encoder:',result['encoder'],'A/V offsets:',offsets)
