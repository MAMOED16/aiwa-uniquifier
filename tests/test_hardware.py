import platform
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from unicalisator.core import Settings, ExportError, choose_encoder, nvenc_args, run_batch
from unicalisator.hardware import (fit_quality, verify_timing, IncompatibleSegments,
                                   estimate_slate_bytes, measured_quality, representative_offsets, pick_quality, slate_plan, packets)
from unicalisator.nvenc_test import measure


class HardwareTests(unittest.TestCase):
    def test_fast_has_no_cpu_fallback_or_peak_limit(self):
        self.assertEqual(Settings().mode, 'fast')
        with self.assertRaises(ExportError):
            Settings(mode='unknown').validate()
        Settings(mode='quality', encoder='libx265').validate()
        args = nvenc_args(27)
        self.assertEqual(args[args.index('-cq')+1], '27')
        self.assertEqual(args[args.index('-b:v')+1], '0')
        self.assertNotIn('-maxrate:v',args)
        runner = Mock()
        runner.run.side_effect = ExportError('NVENC failed')
        with patch('unicalisator.core.platform.system', return_value='Windows'):
            with self.assertRaises(ExportError):
                choose_encoder(Settings(), runner)
        runner.run.assert_called_once()
        self.assertIn('-cq', runner.run.call_args.args[0])

    def test_quality_scales_and_bounds(self):
        for enc, points, expect in [('hevc_videotoolbox', [(40,200),(60,800)], (10,50,90)),
                                    ('hevc_nvenc', [(32,200),(26,800)], (45,29,15))]:
            self.assertEqual(tuple(fit_quality(enc,t,points) for t in (1,400,100000)),expect)

    def test_nonlinear_rate_curve_uses_only_measured_quality(self):
        # The slope above Q60 can be much steeper than at Q45..60.
        def apple(q):
            return 1043 * (3353/1043)**((q-60)/20) if q >= 60 else 1043 * (1043/586)**((q-60)/15)

        for encoder, measure in [('hevc_videotoolbox', apple),
                                 ('hevc_nvenc', lambda cq: 1100 * 2**((28-cq)/5))]:
            for target in (578, 2068):
                with self.subTest(encoder=encoder, target=target):
                    probes = []
                    selected = measured_quality(encoder, target, measure, probes)
                    self.assertIn((selected, measure(selected)), probes)
                    self.assertLessEqual(len(probes), 4)
                    self.assertEqual(len(probes), len(dict(probes)))
                    self.assertAlmostEqual(measure(selected)/target, 1, delta=.08)

    def test_flat_curve_and_unreachable_budget(self):
        for encoder, lo, hi in [('hevc_videotoolbox',10,90), ('hevc_nvenc',15,45)]:
            for target in (1, 30000):
                probes = []
                selected = measured_quality(encoder, target, lambda q: 800, probes)
                self.assertIn(selected, dict(probes))
                self.assertTrue(all(lo <= q <= hi for q, _ in probes))
                self.assertEqual(len(probes), len(dict(probes)))
                self.assertLessEqual(len(probes), 4)

    def test_window_selection_avoids_easy_scenes(self):
        # A periodic dip coincides with every default window.
        default = representative_offsets(122, 2, 6, [])
        packets = [(t+10, 1 if t%20 in (10,11) else 100) for t in range(122)]
        chosen = representative_offsets(122, 2, 6, packets[::-1])
        self.assertNotEqual(chosen, default)
        self.assertEqual(len(chosen), 6)
        self.assertTrue(all(0 <= t <= 120 for t in chosen))
        self.assertTrue(all(t%20 not in (10,11) for t in chosen))

    def test_incomplete_probe_aborts_before_render(self):
        rec = dict(fps=50, speed=1, black=[0])
        with patch('unicalisator.hardware.source_packets', return_value=[]), \
             patch('unicalisator.hardware.packet_sizes', return_value=[100]), \
             self.assertRaises(ExportError):
            pick_quality(Mock(video_duration=345), rec, 578, 'hevc_videotoolbox', Path('.'), Mock(), [])

    def test_apple_probe_with_measured_low_and_default_rates(self):
        cases = [
            (50, 578, {60:1325, 40:610}, 40),
            (60, 2068, {60:1380, 69:2158}, 69),
        ]
        for fps, budget, rates, expected in cases:
            rec = dict(fps=fps, speed=1, black=[0, 170, 3000])
            probes = []
            def encode(segment, rate, path, stage):
                self.assertEqual(stage, 'quality_probe')
                self.assertEqual(len(segment['samples']), 12)
                self.assertEqual(segment['main'], 24)
                self.assertEqual(segment['black'], [0, 170])
                sizes.return_value = [rates[segment['quality']] * 3000] + [0] * (fps*24-1)

            with self.subTest(fps=fps), patch('unicalisator.hardware.source_packets', return_value=[]), \
                 patch('unicalisator.hardware.packet_sizes') as sizes:
                q = pick_quality(Mock(video_duration=345), rec, budget, 'hevc_videotoolbox',
                                 Path('.'), encode, probes)
                self.assertEqual(q, expected)
                self.assertEqual(probes, list(rates.items()))

    def test_slate_cost_includes_keyframe_of_partial_group(self):
        self.assertEqual(estimate_slate_bytes([100, 2, 1, 1], 9, 4), 308)
        self.assertEqual(estimate_slate_bytes([100, 2], 2, 4), 102)
        with self.assertRaises(ExportError):
            estimate_slate_bytes([100, 2], 9, 4)
        rec = dict(main=200, duration=600, fps=50, overlay='layer.png')
        self.assertEqual(slate_plan(dict(rec, opacity=0))['key_interval'], 8)
        self.assertEqual(slate_plan(dict(rec, opacity=.03))['key_interval'], 32)

    def test_slate_cost_is_charged_to_every_quality_probe(self):
        rec = dict(main=200, duration=600, fps=50, speed=1, black=[0], image='art.png')
        for encoder, correction in [('hevc_videotoolbox', 1.04), ('hevc_nvenc', 1)]:
            plan = slate_plan(rec)
            self.assertEqual(plan['key_interval'], 32)
            probes, samples = [], []
            def encode(segment, rate, path, stage):
                samples.append(segment['quality'])
                if segment['main']:
                    frames = int(segment['main'] * rec['fps'])
                    sizes.return_value = [2500] * frames  # 1000 kbit/s
                else:
                    self.assertEqual(segment['black'], [])
                    self.assertEqual(segment['slate']['packets'], 32)
                    sizes.return_value = [100000] + [0] * 31

            with self.subTest(encoder=encoder), patch('unicalisator.hardware.source_packets', return_value=[]), \
                 patch('unicalisator.hardware.packet_sizes') as sizes:
                pick_quality(Mock(video_duration=200), rec, 1000/correction + 100,
                             encoder, Path('.'), encode, probes, plan)
                self.assertEqual(plan['estimated_bytes'], 2500000)
                self.assertEqual(samples, [q for q, _ in probes for _ in range(2)])
                self.assertAlmostEqual(probes[0][1], 1000 + 100 * correction)

    def test_csv_contains_no_private_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = measure([Path('private.mp4')], Path(tmp), Mock(side_effect=ExportError('private.mp4')))
            self.assertNotIn('private', result.read_text())
            self.assertEqual(result.read_text().count('error'),2)

    def test_windows_nvenc_continuous_stream_and_partial_frame(self):
        from unicalisator.segments import ffmpeg_encoder
        rec = dict(index=1, main=175.02, duration=669.84, fps=50, quality=27)
        plan = slate_plan(rec)
        self.assertEqual(plan['frames'], 8751)
        self.assertEqual(plan['packets'], 990)
        self.assertEqual(plan['end'] - plan['start'] - 989*plan['step'], 192000)
        runner = Mock()
        encode = ffmpeg_encoder(Mock(), rec, runner, 'hevc_nvenc', '', [], 'full.txt', 1)
        encode(dict(rec, slate=plan), 1150, Path('out.mp4'), 'rendering')
        runner.run.assert_called_once()
        args = runner.run.call_args.args[0]
        self.assertEqual(args[args.index('-c:v')+1], 'hevc_nvenc')
        self.assertEqual(args[args.index('-frames:v')+1], '9741')
        self.assertEqual(args[args.index('-fps_mode')+1], 'passthrough')
        self.assertEqual(args[args.index('-cq')+1], '27')
        self.assertEqual(args[args.index('-forced-idr')+1], '1')
        self.assertIn('expr:gte(n,8751)*eq(mod(n-8751,8),0)', args)
        self.assertNotIn('-r', args)

    def test_rejects_missing_seek_point(self):
        plan = slate_plan(dict(main=.04, fps=25, duration=5.04))
        rows = [dict(pts=0, dts=0, duration=24000, flags='K',size=20)]
        rows.extend(dict(pts=t,dts=t,duration=300000,flags='K' if i==0 else '',size=20)
                    for i,t in enumerate(range(plan['start'],plan['end'],plan['step'])))
        stream = dict(time_base='1/600000', duration_ts=plan['end'])
        with patch('unicalisator.hardware.packets', return_value=rows):
            with self.assertRaisesRegex(IncompatibleSegments,'ключевые'):
                verify_timing('x', dict(plan,force_idr=True), stream)
            rows[9]['flags'] = 'K'
            verify_timing('x', dict(plan,force_idr=True), stream)

    def test_timing_uses_video_track_with_reordered_last_packet(self):
        plan = slate_plan(dict(main=.04, fps=25, duration=.86))
        rows = [dict(pts=0, dts=-24000, flags='K',size=10),
                dict(pts=324000,dts=0,flags='',size=10),
                dict(pts=24000,dts=24000,duration=300000,flags='K',size=10)]
        with patch('unicalisator.hardware.packets', return_value=rows):
            for delta in (0, 3, -300):
                verify_timing('x', plan, dict(time_base='1/600000', duration_ts=plan['end']+delta))
            self.assertEqual(plan['bytes'], 20)
            for delta in (601, -601, -192000, 300000):
                with self.assertRaisesRegex(IncompatibleSegments, 'Ожидалось'):
                    verify_timing('x', plan, dict(time_base='1/600000', duration_ts=plan['end']+delta))
            with self.assertRaises(IncompatibleSegments):
                verify_timing('x', plan, dict(time_base='1/600000'))

    def test_timing_rejects_truncated_final_frame_even_within_tolerance(self):
        plan = slate_plan(dict(main=.04, fps=25, duration=.5405))
        rows = [dict(pts=t, dts=t, flags='K', size=10) for t in (0,24000,324000)]
        with patch('unicalisator.hardware.packets', return_value=rows):
            with self.assertRaisesRegex(IncompatibleSegments, 'Ожидалось'):
                verify_timing('x', plan, dict(time_base='1/600000',duration_ts=324000))

    def test_timing_rejects_missing_packet_and_invalid_decode_order(self):
        plan = slate_plan(dict(main=.04, fps=25, duration=.86))
        rows = [dict(pts=t, dts=t, flags='K', size=10) for t in (0,24000,324000)]
        stream = dict(time_base='1/600000', duration_ts=plan['end'])
        with patch('unicalisator.hardware.packets', return_value=rows):
            rows[-1]['dts'] = rows[-2]['dts']
            with self.assertRaisesRegex(IncompatibleSegments, 'декодирования'):
                verify_timing('x', plan, stream)
            rows.pop()
            with self.assertRaisesRegex(IncompatibleSegments, 'время кадров'):
                verify_timing('x', plan, stream)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg required')
class SlateTimingTests(unittest.TestCase):
    def test_short_slate_finishes_at_requested_time(self):
        # Four slate frames. With B pictures, a later PTS can appear
        # before the last packet. Cover both complete and partial endings.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/'clip.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=160x200:r=30:d=3',
                '-f','lavfi','-i','sine=d=3','-c:v','libx264','-c:a','aac',str(src)],check=True)
            for duration in (5, 4.9):
                with self.subTest(duration=duration):
                    cfg = Settings(mode='quality', fps=60, speed_min=1, speed_max=1,
                                   duration_min=duration, duration_max=duration, music=str(src), seed=42)
                    result = run_batch(src, root/'out', cfg)
                    self.assertFalse(result['failed'], result['failed'])
                    data = next(iter(result['reports'].values()))
                    self.assertEqual(data['rate_control']['compact']['packets'], 4)
                    video = next(s for s in data['probe']['streams'] if s['codec_type']=='video')
                    self.assertEqual(video['duration_ts'], round(duration*600000))


@unittest.skipUnless(platform.system()=='Darwin' and shutil.which('xcrun'), 'Apple hardware required')
class CompactTests(unittest.TestCase):
    def test_slate_and_audio_with_reordering_and_fractional_fps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            src=root/'clip.mp4'
            art=root/'art.png'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','testsrc2=s=320x400:r=30:d=2.2',
                '-f','lavfi','-i','sine=d=2.2','-c:v','libx264','-c:a','aac',str(src)],check=True)
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=white:s=320x400',
                '-frames:v','1',str(art)],check=True)
            for mode,fps in [('fast',60),('quality',30),('quality',59.94)]:
                with self.subTest(mode=mode,fps=fps):
                    cfg=Settings(mode=mode, fps=fps, image=str(art), music=str(src), overlay=str(art),
                        speed_min=1,speed_max=1,duration_min=25.2,duration_max=25.2,seed=42)
                    result=run_batch(src,root/mode,cfg)
                    self.assertFalse(result['failed'],result['failed'])
                    path, data=next(iter(result['reports'].items()))
                    self.assertEqual(data['encoder'], 'libx265' if mode=='quality' else 'hevc_videotoolbox')
                    self.assertEqual(data['rate_control']['passes'], 2 if mode=='quality' else 1)
                    self.assertEqual(data['rate_control']['quality'] is None,mode=='quality')
                    phases=[x['stage'] for x in data['stage_timings']]
                    self.assertEqual(phases.count('x265_analysis'), int(mode=='quality'))
                    self.assertEqual(phases.count('rendering'),1)
                    plan=data['rate_control']['compact']
                    self.assertIsNotNone(plan, data['rate_control'])
                    rows = packets(path)
                    tail = sorted((row for row in rows if row['pts'] >= plan['start']), key=lambda r:r['pts'])
                    self.assertEqual(len(tail), 46 if fps != 59.94 else 47)
                    self.assertEqual([p['pts'] for p in tail],list(range(plan['start'],plan['end'],300000)))
                    self.assertTrue(any('K' not in p['flags'] for p in tail))
                    self.assertGreater(plan['bytes'],0)
                    if mode == 'quality':
                        self.assertTrue(all('K' in p['flags'] for p in tail[::plan['key_interval']]))
                    self.assertEqual(data['recipe']['black'],[0])
                    self.assertLess(abs(float(data['probe']['streams'][1]['duration'])-plan['end']/600000),.03)
                    raw=subprocess.check_output(['ffmpeg','-v','error','-ss','19','-i',path,'-frames:v','1',
                        '-vf','scale=1:1','-pix_fmt','gray','-f','rawvideo','-'])
                    self.assertGreater(raw[0],240)
