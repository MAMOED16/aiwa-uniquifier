import unittest
from unittest.mock import Mock, patch

from unicalisator.core import Cancelled, ExportError, Settings, choose_encoder, encoder_args


@patch("unicalisator.core.platform.system", return_value="Windows")
class EncoderTests(unittest.TestCase):
    def test_nvenc_uses_hd_frames_and_export_options(self, _):
        for selected in ("auto", "hevc_nvenc"):
            runner = Mock()
            self.assertEqual(choose_encoder(Settings(encoder=selected), runner), "hevc_nvenc")
            runner.run.assert_called_once()
            args = runner.run.call_args.args[0]
            self.assertIn("color=s=1280x720:r=30", args)
            self.assertEqual(args[args.index("-frames:v")+1], "3")
            start = args.index("-c:v")
            options = encoder_args("hevc_nvenc", 1500)
            self.assertEqual(args[start:start+len(options)], options)
            self.assertFalse(runner.emit.call_args.args[0]["fallback_reason"])

    def test_explicit_nvenc_failure_retains_diagnostic(self, _):
        runner = Mock()
        runner.run.side_effect = ExportError("InitializeEncoder failed: Frame dimensions are less than the minimum supported value.")
        with self.assertRaisesRegex(ExportError, "Frame dimensions are less"):
            choose_encoder(Settings(encoder="hevc_nvenc"), runner)
        runner.run.assert_called_once()

    def test_auto_reports_cpu_and_reason(self, _):
        runner = Mock()
        runner.run.side_effect = [ExportError("Driver does not support the required nvenc API version."), ""]
        self.assertEqual(choose_encoder(Settings(), runner), "libx265")
        result = runner.emit.call_args.args[0]
        self.assertEqual(result["encoder"], "libx265")
        self.assertIn("драйвер NVIDIA", result["fallback_reason"])
        self.assertIn("required nvenc API", result["fallback_reason"])

    def test_cancel_never_falls_back(self, _):
        runner = Mock()
        runner.run.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            choose_encoder(Settings(), runner)
        runner.run.assert_called_once()
