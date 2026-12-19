"""Native Metal image processing with required hardware HEVC encoding."""
import hashlib
import json
import platform
import subprocess
from pathlib import Path
from .effects import ROOT


def build_worker():
    if (ROOT/'bin'/'metal-video').is_file():
        return ROOT/'bin'/'metal-video'
    source = Path(__file__).parent/'native'/'MetalVideo.swift'
    key = hashlib.sha256(source.read_bytes()+platform.machine().encode()).hexdigest()[:16]
    destination = Path.home()/'Library'/'Caches'/'Unicalisator'/key/'metal-video'
    if not destination.exists():
        destination.parent.mkdir(parents=True,exist_ok=True)
        result = subprocess.run(['xcrun','swiftc','-O','-suppress-warnings',str(source),'-o',str(destination)],capture_output=True,text=True,timeout=120)
        if result.returncode:
            raise RuntimeError('Не удалось собрать Metal-модуль. Нужны Apple Command Line Tools.\n'+result.stderr[-3000:])
    return destination


def prepare_layer(rec, temp, runner):
    if not rec['overlay'] or not rec['opacity']:
        return dict(rec,overlay='')
    w,h=rec['dimensions']
    layer=temp/'overlay.png'
    runner.run(['-i',str(Path(rec['overlay']).resolve()),'-vf',
                f'scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,format=rgba',
                '-frames:v','1',str(layer)],0,rec['index'],'overlay')
    return dict(rec,overlay=str(layer))


def render_video(worker, media, rec, output, image, runner, diagnostics=False, stage="rendering", preview=False):
    config = dict(preview=preview,overlay=rec['overlay'],blur=rec['blur'],opacity=rec['opacity'],blend=rec['blend'],diagnostics=diagnostics,source=media.path, output=str(output.resolve()), image=str(image.resolve()) if image else None,
        width=rec['dimensions'][0],height=rec['dimensions'][1],fps=rec['fps'],main=rec['main'],
        duration=rec['duration'],speed=rec['speed'],videoOffset=media.video_offset,
        **{key:rec[key] for key in ('contrast','saturation','gamma','brightness','red','blue','black')})
    if rec.get('quality') is not None:
        config['quality'] = rec['quality'] / 100
    if rec.get('slate'):
        config['slateFrames'] = rec['slate']['packets']
        config['keySeconds'] = rec['slate']['key_interval'] / 2
    if rec.get('samples'):
        config.update(samples=rec['samples'], sampleLength=rec['sample_length'], videoOffset=0)
    path = output.with_suffix('.json')
    path.write_text(json.dumps(config))
    output.unlink(missing_ok=True)
    return runner.command([str(worker),str(path)],rec['duration'],rec['index'],stage)
