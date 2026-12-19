"""Rate control and compact static slates for both export modes."""
from bisect import bisect_left
import json
import math
import subprocess

from .core import ExportError, PROCESS_FLAGS, binary
from .segments import IncompatibleSegments, packet_sizes


def fit_quality(encoder, target, measurements):
    # Interpolate log bitrate. Higher Q means better on Apple, lower CQ on NVIDIA.
    apple = encoder == 'hevc_videotoolbox'
    low, high = (10, 90) if apple else (15, 45)
    (a, ra), (b, rb) = measurements
    if rb <= ra * 1.05:
        return min(measurements, key=lambda pair: abs(pair[1] - target))[0]
    guess = a + (b - a) * math.log(target / ra) / math.log(rb / ra)
    return max(low, min(high, round(guess)))


def representative_offsets(duration, length, count, packets):
    """Spread windows over time, avoiding a phase biased towards easy or busy scenes."""
    def windows(phase):
        return [(duration-length) * (i+phase) / count for i in range(count)]

    offsets = windows(.5)
    if not packets:
        return offsets
    rows = sorted(packets)
    times = [t-rows[0][0] for t, _ in rows]
    total = [0]
    for _, size in rows:
        total.append(total[-1]+size)
    expected = total[-1] * count * length / duration
    if expected <= 0:
        return offsets

    def error(starts):
        sampled = sum(total[bisect_left(times, t+length)] - total[bisect_left(times, t)]
                      for t in starts)
        return abs(sampled / expected - 1)

    if error(offsets) <= .03:
        return offsets
    return min((windows(i/20) for i in range(2, 19)), key=error)


def source_packets(media):
    # Packet timestamps and byte counts only. Never decode the whole source for a probe.
    try:
        p = subprocess.run([binary('ffprobe'), '-v', 'error', '-select_streams', str(media.video_index),
            '-show_entries', 'packet=pts_time,size', '-of', 'csv=p=0', media.path],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            creationflags=PROCESS_FLAGS, timeout=30, check=True)
        return [(float(t), int(size)) for t, size, *_ in
                (line.split(',') for line in p.stdout.splitlines() if line.strip())]
    except (ValueError, OSError, subprocess.SubprocessError):
        return []  # Missing timestamps or slow storage: use evenly spaced windows.


def measured_quality(encoder, rate, measure, results):
    """Probe near the budget. Never send an untested extrapolation to the full encode."""
    apple = encoder == 'hevc_videotoolbox'
    low, high, q, slope = (10, 90, 60, .05) if apple else (15, 45, 28, -.115)
    def error(point):
        return abs(math.log(point[1] / rate))

    for _ in range(4):
        actual = measure(q)
        if actual <= 0:
            raise ExportError('Не удалось измерить битрейт фрагмента.')
        results.append((q, actual))
        best = min(results, key=error)
        if error(best) <= .05:
            break
        below = [point for point in results if point[1] < rate]
        above = [point for point in results if point[1] >= rate]
        if below and above:
            pair = [max(below, key=lambda p:p[1]), min(above, key=lambda p:p[1])]
            if abs(pair[0][0]-pair[1][0]) <= 1:
                break
            guess = fit_quality(encoder, rate, pair)
            left, right = sorted(p[0] for p in pair)
            guess = min(right-1, max(left+1, guess))
        else:
            # Apple Q is flatter at low qualities. This slope only seeds
            # the search, subsequent estimates use observed rates.
            initial_slope = .04 if apple and best[1] > rate else slope
            guess = round(best[0] + math.log(rate / best[1]) / initial_slope)
            if len(results) >= 2:
                a, b = sorted(sorted(results, key=error)[:2], key=lambda p:p[1])
                if b[1] > a[1]*1.05 and (b[0]-a[0])*slope > 0:
                    guess = fit_quality(encoder, rate, (a,b))
            direction = 1 if (rate-best[1])*slope > 0 else -1
            edge = max(results) if direction > 0 else min(results)
            if (guess-edge[0])*direction <= 0:
                guess = edge[0]+direction
        q = max(low, min(high, guess))
        if any(point[0] == q for point in results):
            break
    return min(results, key=error)[0]


def estimate_slate_bytes(sizes, count, interval):
    """Project complete groups and the actual prefix of the last group."""
    if len(sizes) != min(count, interval) or not sizes:
        raise ExportError('Неполный фрагмент для оценки размера заставки.')
    groups, remainder = divmod(count, interval)
    return groups * sum(sizes) + sum(sizes[:remainder])


def measure_slate(rec, plan, q, rate, folder, encode):
    # The same image, scaling, overlay, quality and GOP as the final stream.
    count = min(plan['packets'], plan['key_interval'])
    sample = dict(rec, main=0, duration=count / 2, black=[], blur=0, quality=q)
    sample['slate'] = slate_plan(sample)
    output = folder / f'slate-{q}.mp4'
    encode(sample, rate, output, 'quality_probe')
    return estimate_slate_bytes(packet_sizes(output), plan['packets'], plan['key_interval'])


def pick_quality(media, rec, rate, encoder, folder, encode, results, plan=None):
    fps = rec['fps']
    apple = encoder == 'hevc_videotoolbox'
    # Windows opens one decoder per window. The Apple reader only needs one.
    count = min(12 if apple else 5, max(3, int(media.video_duration / 10)))
    length = min(2 if apple else 4, media.video_duration / (4*count))
    frames = int(length * fps / rec['speed'])
    artwork = plan and plan['artwork']
    if frames < fps and not artwork:
        return 55 if apple else 28
    if frames < fps:
        count = 1
        frames = max(1, int(media.video_duration * fps / rec['speed'] / 2))
    length = frames * rec['speed'] / fps
    offsets = representative_offsets(media.video_duration, length, count, source_packets(media))
    duration = frames * count / fps
    sample = dict(rec, main=duration, duration=duration, samples=offsets,
                  sample_length=length, black=[n for n in rec['black'] if n < frames * count])

    correction = 1.04 if apple and count == 12 else 1
    estimates = {}

    def measure(q):
        output = folder / f'probe-{q}.mp4'
        encode(dict(sample, quality=q), rate, output, 'quality_probe')
        sizes = packet_sizes(output)
        if len(sizes) != frames * count:
            raise ExportError('Неполный фрагмент для подбора качества.')
        main_kbps = sum(sizes) * 8 / duration / 1000
        if artwork:
            estimates[q] = measure_slate(rec, plan, q, rate, folder, encode)
            # Charge slate bytes against the same total as the main video.
            # Express them as an equivalent rate over the main clip only.
            return main_kbps + correction * estimates[q] * .008 / rec['main']
        return main_kbps

    # Short Apple windows contain extra cuts. On full-length encodes the
    # same Q measured 4-6% lower. Keep this correction out of NVENC.
    quality = measured_quality(encoder, rate * correction, measure, results)
    if estimates:
        plan['estimated_bytes'] = estimates[quality]
    return quality


def packets(path):
    result = subprocess.run([binary('ffprobe'), '-v', 'error', '-select_streams', 'v:0',
        '-show_entries', 'packet=pts,dts,duration,flags,size', '-of', 'json', str(path)],
        capture_output=True, encoding='utf-8', errors='replace', creationflags=PROCESS_FLAGS, timeout=60)
    if result.returncode:
        raise IncompatibleSegments(result.stderr)
    return json.loads(result.stdout)['packets']


def slate_plan(rec):
    # Use the same integer presentation grid in FFmpeg, Metal and validation.
    scale = 600000
    step = scale // 2
    fps = rec['fps']
    frames = round(rec['main'] * fps)
    start = round(frames * scale / fps)
    end = round(rec['duration'] * scale)
    count = (end - start + step - 1) // step
    # Each random access point repeats the entire picture. For detailed
    # artwork keep a maximum of 32 frames between seek points at 2 fps.
    artwork = bool(rec.get('image') or (rec.get('overlay') and rec.get('opacity')))
    interval = 32 if artwork else 8
    return dict(scale=scale, fps=fps, frames=frames, start=start, step=step, key_interval=interval,
                end=end, packets=count, tail_fps=2, artwork=artwork)


def slate_mux_args(plan):
    """End the MP4 decode timeline and its presentation edit at the same time."""
    last = plan['frames'] + plan['packets'] - 1
    end, scale = plan['end'], plan['scale']
    # With B pictures the final packet in decode order may be displayed
    # before another packet. Preserve every PTS. Move only the final DTS
    # forward if its decode duration would extend the MP4 presentation edit.
    dts = 'max(DTS,PTS+STARTDTS)'
    # The last displayed picture may arrive earlier in the bitstream.
    # Give it the exact remaining presentation time even for very short tails.
    last_pts = plan['start'] + (plan['packets'] - 1) * plan['step']
    timing = (f"setts=pts=PTS:dts='if(eq(N,{last}),{dts},DTS)':"
              f"duration='if(eq(N,{last}),{end}+STARTDTS-{dts},"
              f"if(gte(PTS,{last_pts-2}),{end}-PTS,DURATION))'")
    return ['-bsf:v', timing, '-video_track_timescale', str(scale),
            '-movie_timescale', str(scale)]


def verify_timing(path, plan, stream):
    scale, fps, frames, step, end = (plan[k] for k in ('scale','fps','frames','step','end'))
    rows = packets(path)
    start = round(frames * scale / fps)
    expected = [round(n * scale / fps) for n in range(frames)]
    expected.extend(range(start, end, step))
    pts = sorted(p['pts'] for p in rows)
    if step != scale // 2 or len(pts) != len(expected) or any(
            abs(a-b) > 2 for a,b in zip(pts, expected)):
        raise IncompatibleSegments('Неверное время кадров при сборке заставки 2 FPS.')
    if any(p['dts'] >= q['dts'] for p,q in zip(rows,rows[1:])):
        raise IncompatibleSegments('Нарушен порядок декодирования кадров.')
    # Use the video track's own duration, not the audio/movie duration or
    # a reconstruction from the final packet returned by a particular demuxer.
    if stream.get('time_base') != f'1/{scale}' or stream.get('duration_ts') is None:
        raise IncompatibleSegments('Не удалось прочитать шкалу времени или длительность видеодорожки.')
    duration = int(stream['duration_ts'])
    tolerance = scale // 1000  # at most one millisecond of container rounding
    if abs(duration - end) > tolerance or duration <= pts[-1] or duration - pts[-1] > step + tolerance:
        raise IncompatibleSegments(
            f'Неверная длительность видеодорожки с заставкой. Ожидалось {end/scale:.6f} с, '
            f'получено {duration/scale:.6f} с. Последний кадр {pts[-1]/scale:.6f} с, '
            f'FPS {fps}, кадров {len(rows)}, DTS {rows[0]["dts"]}…{rows[-1]["dts"]}, '
            f'длительность пакета {rows[-1].get("duration", "нет данных")}.')
    slate = [p for p in rows if p['pts'] >= start-2]
    keys = sorted(p['pts'] for p in slate if 'K' in p['flags'])
    if plan.get('force_idr'):
        required = range(start, end, plan['key_interval'] * step)
        if not set(required).issubset(keys):
            raise IncompatibleSegments('На заставке отсутствуют ключевые кадры для перемотки.')
    plan.update(bytes=sum(int(p['size']) for p in slate), keyframes=len(keys))


def encode_video(media, rec, encoder, kbps, output, runner, encode, plan):
    main_rate = kbps
    if plan:
        plan['force_idr'] = encoder != 'hevc_videotoolbox'
        tail = rec['duration'] - rec['main']
        ceiling = max(kbps, min(30000, round(math.prod(rec['dimensions'])*rec['fps']*.125/1000)))
        main_rate = min(ceiling, max(kbps, int((kbps*rec['duration'] - tail) / rec['main'])))
    quality = None
    measurements = []
    mode = 'quality' if encoder == 'libx265' else 'fast'
    if mode == 'fast':
        folder = output.parent / 'segments'
        folder.mkdir(exist_ok=True)
        quality = pick_quality(media, rec, main_rate, encoder, folder, encode, measurements, plan)
    info = dict(mode=mode, passes=2 if mode == 'quality' else 1, quality=quality,
                target_kbps=main_rate, measurements=measurements, compact=plan)
    runner.emit(dict(stage='rate_control', index=rec['index'], **info))
    settings = dict(rec, quality=quality, slate=plan)
    return encode(settings, main_rate, output, 'rendering'), info
