"""FFmpeg backend for NVENC CQ and two-pass x265."""
import os
import subprocess
from pathlib import Path

from .core import binary, ExportError, PROCESS_FLAGS, frame_expression, nvenc_args
from .effects import effects_graph


class IncompatibleSegments(ExportError):
    pass


def packet_sizes(path):
    result = subprocess.run([binary('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'packet=size', '-of', 'csv=p=0', str(path)],
        capture_output=True,text=True,encoding="utf-8",errors="replace",creationflags=PROCESS_FLAGS,timeout=30)
    if result.returncode:
        raise ExportError(result.stderr)
    return [int(line) for line in result.stdout.splitlines() if line.strip()]


def encode_x265(runner, args, path, rate, workers, segment, stage):
    """Run both passes on precisely the same frames, in a private job directory."""
    fps = segment['fps']
    threads = min(7, max(1, (os.cpu_count() or 4) // workers))
    params = (f'log-level=error:pools={threads}:frame-threads={min(3,threads)}:open-gop=0:'
              f'keyint={round(10*fps)}:info=0:bframes=5:aq-mode=3')
    base = [*args, '-c:v', 'libx265', '-preset', 'medium', '-b:v', f'{rate}k',
            '-pix_fmt', 'yuv420p']
    # Relative stats avoid x265's colon separator in Windows drive letters.
    # The two passes never share a stats path with another variant.
    if segment['main']:
        runner.run([*base, '-x265-params', params + ':pass=1:stats=main.stats',
                    '-f', 'null', '-'], segment['duration'], segment['index'],
                   'x265_analysis', cwd=path.parent)
        params += ':pass=2:stats=main.stats'
    return runner.run([*base, '-x265-params', params, '-tag:v', 'hvc1',
                       '-video_track_timescale', '600000', str(path)],
                      segment['duration'], segment['index'], stage, cwd=path.parent)


def slate_input(rec, index, trim, label):
    """Feed the same scaled still to CQ probes and the final encode."""
    w, h = rec['dimensions']
    fps = rec['fps']
    if rec.get('image'):
        inputs = ['-framerate', str(fps), '-i', str(Path(rec['image']).resolve())]
        # Decode and scale a single frame, then repeat its pixels before HEVC.
        source = (f'scale={w}:{h}:force_original_aspect_ratio=decrease,'
                  f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,'
                  'trim=end_frame=1,tpad=stop_mode=clone:stop=-1,')
    else:
        inputs = ['-f', 'lavfi', '-i', f'color=c=0x182335:s={w}x{h}:r={fps}']
        source = ''
    return inputs, f'[{index}:v]{source}trim={trim},setpts=PTS-STARTPTS[{label}]'


def ffmpeg_encoder(media, rec, runner, encoder, main_filter, full_inputs, full_graph, workers):
    """Use identical scaling and effects for both passes and for CQ probes."""
    fps = rec['fps']

    def run(segment, rate, path, stage, inputs, graph):
        count = round(segment['duration'] * fps)
        args = [*inputs, '-filter_complex_threads', '2', '-/filter_complex', str(graph),
                '-map', '[vout]', '-an', '-map_metadata', '-1']
        plan = segment.get('slate')
        if plan:
            # One uninterrupted encoder session with a closed GOP at the
            # transition and at regular intervals throughout the slate.
            frames = plan['frames']
            interval = plan['key_interval']
            count = frames + plan['packets']
            args += ['-fps_mode', 'passthrough', '-enc_time_base', '1:600000',
                     '-force_key_frames', f'expr:gte(n,{frames})*eq(mod(n-{frames},{interval}),0)',
                     '-forced-idr', '1']
            if encoder == 'libx265':
                # x265 budgets bits by frame count at the nominal frame rate.
                rate = max(1, round(rate * frames / count))
        else:
            args += ['-fps_mode', 'cfr', '-r', str(fps)]
        args += ['-frames:v', str(count)]
        if encoder == 'libx265':
            return encode_x265(runner, args, path, rate, workers, segment, stage)
        return runner.run([*args, *nvenc_args(segment['quality']), '-tag:v', 'hvc1',
                           '-video_track_timescale', '600000', str(path)],
                          segment['duration'], segment['index'], stage)

    def encode(segment, rate, path, stage):
        if segment['main'] and segment['duration'] > segment['main']:
            return run(segment, rate, path, stage, full_inputs, full_graph)
        if segment.get('slate') and not segment['main']:
            trim = f"end_frame={segment['slate']['packets']}"
            inputs, still = slate_input(segment, 0, trim, 'vjoined')
            filters = [still]
        elif segment.get('samples'):
            inputs, filters, labels = [], [], []
            for i, offset in enumerate(segment['samples']):
                inputs += ['-ss', str(offset), '-t', str(segment['sample_length']), '-i', media.path]
                filters.append(f'[{i}:{media.video_index}]setpts=PTS-STARTPTS[part{i}]')
                labels.append(f'[part{i}]')
            filters.append(''.join(labels)+f'concat=n={len(labels)}:v=1:a=0[sample]')
            filters += [main_filter.replace(f'[0:{media.video_index}]', '[sample]')
                                   .replace(f'start_duration={media.video_offset}:', 'start_duration=0:'),
                        '[vmain]null[vjoined]']
        else:
            inputs = ['-i', media.path]
            filters = [main_filter, '[vmain]null[vjoined]']
        layer = None
        if segment['overlay'] and segment['opacity']:
            layer = inputs.count('-i')
            inputs += ['-i', str(Path(segment['overlay']).resolve())]
        filters += effects_graph(segment, layer)
        matrix = 'bt709' if media.color_space == 'bt709' else 'bt601'
        filters.append(f'[styled]scale=out_range=tv:out_color_matrix={matrix},'
                       f'setparams=range=tv:color_primaries={media.color_primaries}:'
                       f'color_trc={media.color_transfer}:colorspace={media.color_space}[sdr]')
        if segment['black']:
            expr = frame_expression(segment['black'])
            filters.append(f"[sdr]drawbox=color=black:t=fill:enable='{expr}'[vout]")
        else:
            filters.append('[sdr]null[vout]')
        if segment.get('slate'):
            filters[-1] = filters[-1].removesuffix('[vout]') + (
                f",settb=1/600000,setpts=N*{segment['slate']['step']}[vout]")
        graph = path.with_suffix('.txt')
        graph.write_text(';\n'.join(filters), encoding='utf-8', newline='\n')
        return run(segment, rate, path, stage, inputs, graph)

    return encode
