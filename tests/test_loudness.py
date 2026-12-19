import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unicalisator.core import (
    ExportError, Runner, Settings, checked_audio, loudness_json, normalize_filter, run_batch,
)


class LoudnessTests(unittest.TestCase):
    report = dict(input_i="-21.75", input_tp="-18.06", input_lra="0.00",
                  input_thresh="-31.75", target_offset="0.05")

    def test_line_endings_and_surrounding_messages(self):
        for newline in ("\r\n", "\n", "\r", " "):
            with self.subTest(newline=repr(newline)):
                data = json.dumps(self.report, indent=2).replace("\n", newline)
                log = '[Parsed_loudnorm_0] ' + data + '\r\nFinished {"frames":1} {end}'
                self.assertEqual(loudness_json(log), self.report)

    @patch("unicalisator.core.encode_audio", return_value=Path("track.m4a"))
    def test_peak_overshoot_retries_only_pcm_to_aac(self, encode):
        runner = Runner(None, lambda _: None)
        loud = json.dumps(dict(self.report, input_tp="-0.82"))
        safe = json.dumps(dict(self.report, input_tp="-1.95"))
        with patch.object(runner, "run", side_effect=[loud, loud, safe, safe]):
            _, _, levels = checked_audio("original.wav", None, dict(main=2, duration=2, index=1), True, runner)
        self.assertEqual(levels["input_tp"], "-1.95")
        self.assertEqual(encode.call_count, 2)
        self.assertEqual(encode.call_args.args[0], "original.wav")
        self.assertAlmostEqual(encode.call_args.args[-1], -1.18)

    def test_silence(self):
        silent = dict(self.report, input_i="-inf", input_tp="-inf", target_offset="inf")
        self.assertEqual(normalize_filter(loudness_json(json.dumps(silent)), -16), "anull")

    def test_missing_or_invalid_measurements(self):
        for log in ("", "no report", '{"input_i":', '{"input_i":"-21"}',
                    json.dumps(dict(self.report, input_tp="invalid"))):
            with self.subTest(log=log), self.assertRaisesRegex(ExportError, "Проверка пиков"):
                loudness_json(log, "Проверка пиков")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_mono_rates_and_continuous_audio_across_join(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/'voice.mp4'
            subprocess.run(['ffmpeg','-v','error','-f','lavfi','-i','color=s=160x200:r=30:d=4.1',
                            '-f','lavfi','-i','sine=frequency=500:d=4.1','-ac','2',
                            '-c:v','libx264','-c:a','aac',str(src)],check=True)
            cfg = Settings(encoder='libx265',speech_mono=True,speed_min=1,speed_max=1,
                           music=str(src),duration_min=10,duration_max=10,cache_tail=False)
            result = run_batch(src,root/'out',cfg)
            self.assertFalse(result['failed'],result['failed'])
            name = result['completed'][0]
            packets = json.loads(subprocess.check_output(['ffprobe','-v','error','-select_streams','a:0',
                '-show_entries','packet=pts,duration,size','-of','json',name]))['packets']
            for previous, current in zip(packets, packets[1:]):
                self.assertEqual(previous['pts']+1024,current['pts'])
            def rate(start, end):
                return sum(int(p['size']) for p in packets if start*48000 <= p['pts'] < end*48000)*.008/(end-start)
            self.assertTrue(50 < rate(0,4) < 78)
            self.assertTrue(22 < rate(5,9) < 44)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_export_with_windows_logs(self):
        run = Runner.run
        measurements = []

        def windows_log(runner, args, duration=0, index=0, stage="processing", **kwargs):
            log = run(runner, args, duration, index, stage, **kwargs)
            if stage in ("audio_analysis", "audio_check", "peak_check"):
                measurements.append(stage)
                return log.replace("\r\n", "\n").replace("\n", "\r\n")
            return log

        with tempfile.TemporaryDirectory() as tmp, patch.object(Runner, "run", windows_log):
            root = Path(tmp)
            source = root / "Тест звука.mp4"
            subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=160x200:d=2",
                            "-f", "lavfi", "-i", "sine=d=2", "-c:v", "libx264", "-c:a", "aac",
                            str(source)], check=True)
            cfg = Settings(encoder="libx265", extend=False, speed_min=1, speed_max=1, seed=42)
            result = run_batch(source, root / "out", cfg)
            self.assertFalse(result["failed"], result["failed"])
            self.assertEqual(measurements, ["audio_analysis", "audio_check", "peak_check"])
            report = result["reports"][result["completed"][0]]
            self.assertAlmostEqual(float(report["audio_measurements"]["input_i"]),
                                   report["recipe"]["loudness"], delta=1)
            self.assertLessEqual(float(report["whole_audio_measurements"]["input_tp"]), -1)
