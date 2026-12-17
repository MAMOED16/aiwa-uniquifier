"""Export and preview share the same grade and compositing parameters."""
from datetime import datetime, timezone, timedelta
from pathlib import Path
import secrets
import sys

ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent))
PIANO = str(ROOT / 'assets' / 'piano.mp3')
DEVICES = ('iPhone 16', 'iPhone 16 Pro Max', 'iPhone 16 Pro', 'iPhone 17 Pro Max',
           'Galaxy A16 5G', 'Galaxy A06 4G', 'Galaxy S25 Ultra', 'iPhone 17', 'iPhone 15', 'iPhone 16e')
MODES = ('normal', 'screen', 'add', 'multiply', 'overlay', 'luminosity')


def metadata_args(device):
    args = ['-map_metadata','-1','-map_metadata:s','-1','-map_chapters','-1','-bitexact',
            '-metadata','encoder=', '-metadata:s:a:0','encoder=']
    if device == 'none':
        return args + ['-metadata:s:v:0','encoder=', '-movflags','+faststart']
    apple = device.startswith('iPhone')
    make = 'Apple' if apple else 'samsung'
    stamp = (datetime.now(timezone.utc) - timedelta(seconds=secrets.randbelow(7*86400))).isoformat(timespec='seconds')
    tags = {'make': make, 'model': device, 'creation_time': stamp}
    if apple:
        tags.update({'com.apple.quicktime.make':make, 'com.apple.quicktime.model':device,
                     'com.apple.quicktime.creationdate':stamp})
    for key,value in tags.items():
        args.extend(['-metadata',f'{key}={value}'])
    video, audio = ('Core Media Video','Core Media Audio') if apple else ('VideoHandle','SoundHandle')
    return args + ['-metadata:s:v:0','encoder=HEVC', '-metadata:s:v:0',f'handler_name={video}',
                   '-metadata:s:a:0',f'handler_name={audio}', '-movflags','+faststart+use_metadata_tags']


def grade(rec):
    return (f"eq=contrast={rec['contrast']}:saturation={rec['saturation']}:gamma={rec['gamma']}:brightness={rec['brightness']},"
            f"colorchannelmixer=rr={rec['red']}:bb={rec['blue']}")


def effects_graph(rec, layer_index, preview=False):
    w,h=rec['dimensions']
    chain=[]
    current='vjoined'
    if layer_index is not None:
        # Crop to cover, keep PNG alpha. Compute the blend in RGB and use
        # the scaled alpha channel as a mask for all blend modes.
        opacity=rec['opacity']
        mode=rec['blend']
        chain += [f'[{layer_index}:v]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,format=gbrap,split[art][maskin]',
                  f'[maskin]alphaextract,lut=y=val*{opacity},format=gray[mask]',
                  '[vjoined]format=gbrp,split[base][mix]']
        if mode=='normal':
            chain += ['[mix]nullsink','[art]format=gbrp[blended]']
        elif mode=='luminosity':
            chain += ['[mix]format=yuv444p[bg]','[art]format=yuv444p[fg]',
                      '[bg][fg]blend=c0_expr=B:c1_expr=A:c2_expr=A,format=gbrp[blended]']
        else:
            op='addition' if mode=='add' else mode
            chain += ['[art]format=gbrp[fg]', f'[mix][fg]blend=all_mode={op}[blended]']
        chain += ['[base][blended][mask]maskedmerge,format=yuv420p[composite]']
        current='composite'
    seconds=rec['blur']
    if seconds and not preview:
        fps=rec['fps']
        sigma=min(w,h)/22.5
        commands=';'.join(f'{max(0,(n-.25)/fps):.8f} gblur sigma {sigma*(1-n/fps/seconds):.6f}'
                          for n in range(int(seconds*fps)+1))
        chain.append(f"[{current}]sendcmd=c='{commands}',gblur=sigma={sigma}:steps=2:enable='lt(t,{seconds})'[soft]")
        current='soft'
    chain.append(f'[{current}]format=yuv420p[styled]')
    return chain
