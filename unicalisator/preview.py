import platform
import subprocess
import tempfile
import threading
from dataclasses import replace
from pathlib import Path
from .core import PROCESS_FLAGS, Runner, binary, probe, recipe
from .effects import grade, effects_graph


def first_frame(path, cfg):
    """Render the first source frame with export geometry, grade and image layer."""
    media,_ = probe(path)
    rec=recipe(media,replace(cfg,extend=False),1)
    w,h=rec['dimensions']
    if cfg.mode=='fast' and platform.system()=='Darwin' and cfg.encoder in ('auto','hevc_videotoolbox') and cfg.mac_gpu:
        from .mac_gpu import build_worker,render_video,prepare_layer
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)/'frame.png'
            runner=Runner(threading.Event(),lambda e:None)
            rec=prepare_layer(rec,Path(tmp),runner)
            render_video(build_worker(),media,rec,dest,None,runner,preview=True)
            return dest.read_bytes(),media
    inputs=['-i',media.path]
    layer=None
    if rec['overlay'] and rec['opacity']:
        layer=1
        inputs+=['-i',str(Path(rec['overlay']).resolve())]
    graph=[f"[0:{media.video_index}]setpts=PTS-STARTPTS,scale={w}:{h}:flags=lanczos:out_range=tv,setsar=1,{grade(rec)},format=yuv420p[vjoined]"]
    graph+=effects_graph(rec,layer,preview=True)
    data=subprocess.check_output([binary('ffmpeg'),'-v','error',*inputs,
        '-filter_complex_threads','2','-filter_complex',';'.join(graph),'-map','[styled]',
        '-frames:v','1','-f','image2pipe','-vcodec','png','-'],timeout=30,creationflags=PROCESS_FLAGS)
    return data,media
