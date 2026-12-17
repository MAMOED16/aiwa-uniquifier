from dataclasses import replace
from pathlib import Path
import platform
import shutil
import subprocess
import tempfile
import unittest

from unicalisator.core import COLOR_DEFAULTS, Settings, run_batch
from unicalisator.preview import first_frame


def rgb(png):
    return subprocess.check_output(['ffmpeg','-v','error','-i','pipe:0','-vf','scale=64:80:flags=area',
        '-frames:v','1','-pix_fmt','rgb24','-f','rawvideo','-'],input=png)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class PreviewTests(unittest.TestCase):
    def test_composite_matches_decoded_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src=root/'source.mp4'
            layer=root/'layer.png'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=320x400:r=30:d=1',
                '-c:v','libx264','-colorspace','bt709','-color_primaries','bt709','-color_trc','bt709',str(src)],check=True)
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=c=0xaa55cc:s=240x140',
                '-frames:v','1',str(layer)],check=True)
            encoders=['libx265']
            if platform.system()=='Darwin' and shutil.which('xcrun'):
                encoders.append('hevc_videotoolbox')
            for enc in encoders:
                for end in (0,1):
                    with self.subTest(encoder=enc,end=end):
                        cfg=Settings(encoder=enc,extend=False,speed_min=1,speed_max=1,black_frames=False,
                            overlay=str(layer),opacity=35,blend='screen',
                            **{k:v[end] for k,v in COLOR_DEFAULTS.items()})
                        preview=rgb(first_frame(src,cfg)[0])
                        clean=rgb(first_frame(src,replace(cfg,opacity=0))[0])
                        self.assertGreater(sum(abs(x-y) for x,y in zip(preview,clean))/len(clean),5)
                        result=run_batch(src,root/'out',cfg)
                        self.assertFalse(result['failed'],result['failed'])
                        path=Path(result['completed'][0])
                        if enc=='hevc_videotoolbox':
                            # Read the encoded video back through the Apple video
                            # decoder, with no correction or image layer applied.
                            decoded=rgb(first_frame(path,replace(cfg,color=False,overlay=''))[0])
                        else:
                            decoded=rgb(subprocess.check_output(['ffmpeg','-v','error','-i',str(path),
                                '-frames:v','1','-f','image2pipe','-vcodec','png','-']))
                        self.assertEqual(len(preview),len(decoded))
                        error=sum(abs(x-y) for x,y in zip(preview,decoded))/len(decoded)
                        self.assertLess(error,3.0)
