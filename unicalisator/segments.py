"""CFR static tail from closed, independently decodable HEVC prefixes.
Every reused segment starts at an IDR. B frames are disabled for prefix trimming.
A strict hvcC/timebase check gates stream-copy assembly; otherwise use full render.
"""
import json
import math
import subprocess
from pathlib import Path
from .core import binary, ExportError, PROCESS_FLAGS, Cancelled
from .mac_gpu import render_video


class IncompatibleSegments(ExportError):
    pass


def signature(path):
    p=subprocess.run([binary('ffprobe'),'-v','error','-select_streams','v:0','-show_data',
        '-show_entries','stream=codec_name,codec_tag_string,width,height,pix_fmt,time_base,extradata,has_b_frames,color_range,color_space,color_transfer,color_primaries',
        '-of','json',str(path)],capture_output=True,text=True,encoding="utf-8",errors="replace",creationflags=PROCESS_FLAGS,timeout=30)
    if p.returncode: raise ExportError(p.stderr)
    stream=json.loads(p.stdout)['streams'][0]
    if stream.get('has_b_frames') != 0 or not stream.get('extradata'):
        raise IncompatibleSegments('Non-prefix-safe stream or missing HEVC configuration')
    return stream


def packet_sizes(path):
    result = subprocess.run([binary('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'packet=size', '-of', 'csv=p=0', str(path)],
        capture_output=True,text=True,encoding="utf-8",errors="replace",creationflags=PROCESS_FLAGS,timeout=30)
    if result.returncode:
        raise ExportError(result.stderr)
    return [int(line) for line in result.stdout.splitlines() if line.strip()]


def tail_plan(main_frames, total_frames, black_frames, template_frames):
    """(black-first template?, frame count), preserving global black frame indices."""
    black=set(n for n in black_frames if main_frames<=n<total_frames)
    events=sorted(black)+[total_frames]
    position=main_frames
    result=[]
    while position<total_frames:
        next_event=next(n for n in events if n>position)
        size=min(next_event-position,template_frames)
        result.append((position in black,size))
        position+=size
    return result


def render_segmented(worker, media, rec, bitrate, output, image, runner, diagnostics=False):
    fps=rec['fps']; main_count=round(rec['main']*fps); total_count=round(rec['duration']*fps)
    if total_count<=main_count:
        return render_video(worker,media,rec,bitrate,output,image,runner,diagnostics)
    def encode(segment, rate, path, stage):
        return render_video(worker,media,segment,rate,path,image,runner,diagnostics,True,stage)

    return assemble_segments(rec,bitrate,output,runner,encode,metal=True,diagnostics=diagnostics)


def assemble_segments(rec, bitrate, output, runner, encode, *, metal=False, diagnostics=False):
    """Encode the moving clip and at most two static templates, then copy packets."""
    fps=rec['fps']; main_count=round(rec['main']*fps); total_count=round(rec['duration']*fps)
    root=output.parent/'segments';root.mkdir(exist_ok=True)
    template_count=math.ceil(6*fps)+1
    plan=tail_plan(main_count,total_count,rec['black'],template_count)
    template_logs=[]
    main_rec=dict(rec,duration=main_count/fps,main=main_count/fps,black=[n for n in rec['black'] if n<main_count])
    main=root/'main.mp4'
    video_budget = bitrate * 1000 * rec['duration'] / 8
    template_rate = max(100,min(420,round(bitrate*.34))) if rec["duration"]-rec["main"]>20 else bitrate

    def encode_templates(rate, prefix=''):
        templates = {}
        for black in sorted(set(p[0] for p in plan)):
            count=max(n for b,n in plan if b==black)
            template=root/(prefix + ('black.mp4' if black else 'still.mp4'))
            template_rec=dict(rec,main=0,duration=count/fps,black=[0] if black else [])
            template_logs.append(encode(template_rec,rate,template,'tail_template'))
            templates[black]=template
        sizes = {black: packet_sizes(path) for black, path in templates.items()}
        if any(len(sizes[black]) < count for black,count in plan):
            raise IncompatibleSegments('Tail template has fewer frames than requested')
        return sum(sum(sizes[black][:count]) for black,count in plan), templates

    tail_bytes, templates = encode_templates(template_rate)
    # Very low VideoToolbox rate settings can make even flat, unchanged
    # frames larger. Try one other rate on the short templates only.
    tail_seconds = rec['duration'] - rec['main']
    if metal and tail_seconds > 20 and tail_bytes*8 > tail_seconds*125000:
        candidate_bytes, candidate = encode_templates(500, 'alt-')
        if candidate_bytes < tail_bytes:
            tail_bytes, templates, template_rate = candidate_bytes, candidate, 500
    # Spend the remaining video budget on the moving main clip. This also
    # compensates for the less efficient P-only encoding needed for prefix cuts.
    # Avoid crossing a HEVC level on small frames where extra bits add no detail.
    w,h = rec['dimensions']
    ceiling = max(bitrate, min(30000, round(w*h*fps*.125/1000)))
    main_bitrate = min(ceiling, max(min(bitrate, 800), int((video_budget-tail_bytes)*8/rec['main']/1000)))
    logs = [encode(main_rec,main_bitrate,main,'rendering'), *template_logs]
    expected=signature(main)
    template_signatures=[signature(p) for p in templates.values()]
    # AutoLevel may change for very small images at a higher main bitrate.
    # Match the short templates to the main stream in that case.
    allocation_fallback = False
    if any(s!=expected for s in template_signatures) and main_bitrate != template_rate:
        allocation_fallback = True
        # Keep the expensive main clip and re-encode only short templates.
        tail_bytes, templates = encode_templates(main_bitrate)
        template_signatures=[signature(p) for p in templates.values()]
        logs=[logs[0],*template_logs]
    if any(s!=expected for s in template_signatures):
        raise IncompatibleSegments('HEVC configuration differs between main video and tail templates')
    # Paths here are fixed relative basenames; no user filename is interpolated.
    lines=['ffconcat version 1.0',"file 'main.mp4'",f'duration {main_count/fps:.12f}']
    for black,count in plan:
        # Cut between timestamps, avoiding rounding that admits frame count+1.
        lines += [f"file '{templates[black].name}'",f'outpoint {(count-.5)/fps:.12f}',f'duration {count/fps:.12f}']
    manifest=root/'segments.ffconcat'
    manifest.write_text('\n'.join(lines)+'\n',encoding='ascii',newline='\n')
    # ffconcat durations have microsecond precision. Rebuild exact CFR packet
    # timestamps after assembly so fractional FPS cannot accumulate seam drift.
    tick=f'round(N/({fps}*TB))'
    timestamps=f'setts=pts={tick}:dts={tick}:duration=round((N+1)/({fps}*TB))-{tick}'
    try:
        runner.run(['-f','concat','-safe','1','-i',str(manifest),'-map','0:v:0','-c:v','copy','-bsf:v',timestamps,
                    '-tag:v','hvc1','-map_metadata','-1','-t',str(rec['duration']),'-video_track_timescale','600000',str(output)],rec['duration'],rec['index'],'tail_assembly')
    except Cancelled:
        raise
    except ExportError as exc:
        raise IncompatibleSegments(str(exc)) from exc
    if not metal:
        if signature(output).get('codec_name') != 'hevc' or len(packet_sizes(output)) != total_count:
            raise IncompatibleSegments('Unexpected assembled HEVC frame count')
        return
    measurements=[json.loads(line.split('=',1)[1]) for log in logs for line in log.splitlines() if line.startswith('NATIVE_METRICS=')]
    metrics=dict(measurements[0])
    for key in ('wall_seconds','encoder_backpressure_seconds','render_wall_seconds','reader_wait_seconds','append_seconds','finish_seconds','source_frames_rendered','gpu_tasks','gpu_passes'):
        metrics[key]=sum(m[key] for m in measurements)
    metrics['gpu_kernel_seconds']=sum(m['gpu_kernel_seconds'] for m in measurements) if diagnostics else None
    metrics.update(output_frames=total_count, encoded_frames=sum(m['output_frames'] for m in measurements),
        tail_segments=len(plan),tail_strategy='cached_closed_prefixes',frame_reordering=False,
        main_bitrate_kbps=main_bitrate, tail_template_bitrate_kbps=main_bitrate if allocation_fallback else template_rate, tail_packet_bytes=tail_bytes,
        bitrate_allocation_fallback=allocation_fallback)
    return '\n'.join(line for log in logs for line in log.splitlines() if not line.startswith('NATIVE_METRICS='))+'\nNATIVE_METRICS='+json.dumps(metrics)+'\n'


def render_ffmpeg_segments(media, rec, bitrate, output, image, runner, encoder, main_filter):
    """Use the same filters as full export, but encode only short static prefixes."""
    from .core import encoder_args, frame_expression
    from .effects import effects_graph

    fps = rec['fps']
    w, h = rec['dimensions']

    def encode(segment, rate, path, stage):
        if segment['main']:
            inputs = ['-i', media.path]
            filters = [main_filter, '[vmain]null[vjoined]']
        elif image:
            inputs = ['-loop', '1', '-framerate', str(fps), '-i', str(Path(image).resolve())]
            filters = [f'[0:v]scale={w}:{h}:force_original_aspect_ratio=decrease,'
                       f'pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p[vjoined]']
        else:
            inputs = ['-f', 'lavfi', '-i', f'color=c=0x182335:s={w}x{h}:r={fps}']
            filters = ['[0:v]null[vjoined]']
        layer = None
        if segment['overlay'] and segment['opacity']:
            inputs += ['-i', str(Path(segment['overlay']).resolve())]
            layer = 1
        filters += effects_graph(segment, layer, preview=not segment['main'])
        # Convert the pixel range before stamping the same SDR VUI on both
        # clips. A full-range source and the default limited-range slate differ.
        matrix = 'bt709' if media.color_space == 'bt709' else 'bt601'
        filters.append(f'[styled]scale=out_range=tv:out_color_matrix={matrix},'
                       f'setparams=range=tv:color_primaries={media.color_primaries}:'
                       f'color_trc={media.color_transfer}:colorspace={media.color_space}[sdr]')
        if segment['black']:
            expr = frame_expression(segment['black'])
            filters.append(f"[sdr]drawbox=color=black:t=fill:enable='{expr}'[vout]")
        else:
            filters.append('[sdr]null[vout]')
        graph = path.with_suffix('.txt')
        graph.write_text(';\n'.join(filters), encoding='utf-8', newline='\n')
        count = round(segment['duration']*fps)
        options = encoder_args(encoder, rate)
        if encoder == 'libx265':
            options[options.index('-x265-params')+1] += ':info=0'
        return runner.run([*inputs, '-filter_complex_threads', '2', '-/filter_complex', str(graph),
            '-map', '[vout]', '-an', *options, '-bf', '0', '-tag:v', 'hvc1',
            '-map_metadata', '-1', '-fps_mode', 'cfr', '-r', str(fps), '-frames:v', str(count),
            '-video_track_timescale', '600000', str(path)], segment['duration'], rec['index'], stage)

    assemble_segments(rec, bitrate, output, runner, encode)
