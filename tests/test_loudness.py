import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from unicalisator.core import (
    ExportError, Runner, Settings, loudness_json, normalize_filter, run_batch,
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

    def test_silence(self):
        silent = dict(self.report, input_i="-inf", input_tp="-inf", target_offset="inf")
        self.assertEqual(normalize_filter(loudness_json(json.dumps(silent)), -16), "anull")

    def test_missing_or_invalid_measurements(self):
        for log in ("", "no report", '{"input_i":', '{"input_i":"-21"}',
                    json.dumps(dict(self.report, input_tp="invalid"))):
            with self.subTest(log=log), self.assertRaisesRegex(ExportError, "Проверка пиков"):
                loudness_json(log, "Проверка пиков")

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
    def test_export_with_windows_logs(self):
        run = Runner.run
        measurements = []

        def windows_log(runner, args, duration=0, index=0, stage="processing"):
            log = run(runner, args, duration, index, stage)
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
