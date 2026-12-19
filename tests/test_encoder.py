import unittest
from unittest.mock import Mock, patch

from unicalisator.core import Cancelled, ExportError, Settings, choose_encoder, nvenc_args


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
            options = nvenc_args(28)
            self.assertEqual(args[start:start+len(options)], options)
            self.assertIn("-cq", args)

    def test_explicit_nvenc_failure_retains_diagnostic(self, _):
        runner = Mock()
        runner.run.side_effect = ExportError("InitializeEncoder failed: Frame dimensions are less than the minimum supported value.")
        with self.assertRaisesRegex(ExportError, "Frame dimensions are less"):
            choose_encoder(Settings(encoder="hevc_nvenc"), runner)
        runner.run.assert_called_once()

    def test_auto_keeps_fast_hardware_only(self, _):
        runner = Mock()
        runner.run.side_effect = ExportError("Driver does not support the required nvenc API version.")
        with self.assertRaisesRegex(ExportError,"драйвер NVIDIA"):
            choose_encoder(Settings(), runner)
        runner.run.assert_called_once()
        self.assertIn("required nvenc API",runner.emit.call_args.args[0]["error"])

    def test_quality_uses_cpu_on_windows(self, _):
        runner = Mock()
        self.assertEqual(choose_encoder(Settings(mode='quality'),runner),'libx265')
        self.assertNotIn('hevc_nvenc',runner.run.call_args.args[0])

    def test_cancel_never_falls_back(self, _):
        runner = Mock()
        runner.run.side_effect = Cancelled()
        with self.assertRaises(Cancelled):
            choose_encoder(Settings(), runner)
        runner.run.assert_called_once()
