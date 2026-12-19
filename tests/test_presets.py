import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
try:
    from PySide6.QtCore import QSettings
except ImportError:
    raise unittest.SkipTest('Desktop dependencies are optional')

from unicalisator.desktop import Window, application
from unicalisator.presets import ACTIVE, ITEMS, DEFAULT


class PresetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = application()

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.window = self.open_window()

    def open_window(self):
        window = Window(QSettings(str(self.root / 'user.ini'), QSettings.IniFormat))
        self.addCleanup(window.close)
        return window

    def test_round_trip_and_restart(self):
        w = self.window
        bar = w.presets
        self.assertFalse(bar.dirty)
        self.assertEqual(w.workers.text(), 'Все')
        self.assertEqual(w.settings().workers, 0)
        self.assertIs(w.settings().speech_mono, False)
        self.assertEqual(w.settings().mode,'fast')
        w.mode.setCurrentIndex(1)
        self.assertNotIn('compact_tail', bar.controls)
        w.speech_mono.setCurrentIndex(1)
        w.count.setValue(4)
        w.workers.setValue(7)
        w.resolution.setCurrentIndex(2)
        self.assertEqual((w.size_mb.minimum(), w.size_mb.value(), w.size_mb.maximum()), (10, 100, 200))
        w.size_mb.setValue(10)
        w.fps.setValue(50)
        w.speed.setValue(2)
        self.assertEqual(w.settings().encoder, "libx265")
        w.device.setCurrentIndex(1)
        w.black.setChecked(False)
        w.blur_on.setChecked(True)
        w.blur.setValue(12)
        w.blend.setCurrentIndex(1)
        w.opacity.setValue(22)
        w.dmin.setValue(330)
        w.dmax.setValue(500)
        w.pitch.setValue(6)
        for i, control in enumerate(w.grade.values()):
            control.setValues(-i, i)
        for field in (w.music, w.overlay, w.image):
            field.edit.setText(str(self.root / (field.title + ' тест')))
        w.output.edit.setText(str(self.root / 'export'))
        cfg = w.settings()
        self.assertTrue(bar.dirty)
        with patch.object(bar, 'ask_name', return_value='Мой / Пресет 🎥'):
            bar.save.click()
        self.assertFalse(bar.dirty)
        self.assertFalse(bar.save.isEnabled())
        self.assertNotIn(w.output.text(), w.prefs.value(f'{ITEMS}/{bar.active}'))
        w.close()
        fresh = self.open_window()
        self.assertEqual(fresh.presets.combo.currentText(), 'Мой / Пресет 🎥')
        self.assertEqual(fresh.settings(), replace(cfg, seed=fresh.batch_seed))
        self.assertEqual(fresh.settings().target_mb, 10)
        self.assertIs(fresh.settings().speech_mono, True)
        self.assertEqual(fresh.settings().mode,'quality')
        self.assertTrue(fresh.settings().compact_tail)
        self.assertIsNone(fresh.sample.currentData())
        self.assertTrue(fresh.blur.isEnabled())
        self.assertFalse(fresh.presets.dirty)
        self.assertNotEqual(fresh.output.text(), w.output.text())

    def test_switch_and_discard_keep_queue_and_output(self):
        w = self.window
        b = w.presets
        w.count.setValue(5)
        w.extend.setChecked(False)
        w.dmin.setValue(77)
        w.blur.setValue(4)
        b.store('a', 'Один', b.snapshot())
        w.count.setValue(6)
        b.save.click()
        path = self.root / 'clip.mp4'
        path.touch()
        w.add_paths([path])
        w.output.edit.setText(str(self.root))
        seed = w.batch_seed
        self.assertFalse(b.dirty)
        w.fps.setValue(73)
        self.assertTrue(b.combo.currentText().startswith('*'))
        with patch.object(b, 'confirm', return_value=False):
            b.combo.setCurrentIndex(0)
            b.combo.activated.emit(0)
        self.assertEqual(b.combo.currentData(), 'a')
        self.assertEqual(w.fps.value(), 73)
        with patch.object(b, 'confirm', return_value=True):
            b.select(0)
        self.assertEqual(b.snapshot(), b.defaults)
        self.assertTrue(w.music.isEnabled())
        self.assertEqual(self.open_window().presets.active, '')
        b.select(b.combo.findData('a'))
        self.assertFalse(w.music.isEnabled())
        self.assertEqual((w.dmin.value(), w.blur.value()), (77, 4))
        self.assertEqual(w.count.value(), 6)
        self.assertIn('6', w.start.text())
        self.assertEqual(w.batch_seed, seed)
        self.assertEqual(w.output.text(), str(self.root))
        self.assertEqual(w.paths(), [path.resolve()])
        w.set_editable(False)
        self.assertFalse(b.isEnabled())

    def test_existing_presets_keep_stereo_and_explicit_worker_count(self):
        prefs = self.window.prefs
        prefs.setValue(ACTIVE, 'legacy')
        prefs.setValue(ITEMS + '/legacy', json.dumps(dict(name='Old', values=dict(workers=3, size_mb=50, compact_tail=False))))
        prefs.sync()
        w = self.open_window()
        self.assertEqual((w.workers.value(), w.size_mb.value(), w.settings().speech_mono), (3, 50, False))
        self.assertTrue(w.settings().compact_tail)
        self.assertFalse(w.presets.dirty)
        w.workers.setValue(0)
        w.presets.save.click()
        self.assertEqual(self.open_window().workers.text(), 'Все')

    def test_legacy_encoder_selection(self):
        prefs = self.window.prefs
        prefs.setValue(ACTIVE, 'old')
        for encoder, mode in [('libx265','quality'),('hevc_nvenc','fast'),('auto','fast')]:
            prefs.setValue(ITEMS + '/old', json.dumps(dict(name='Old', values=dict(encoder=encoder))))
            prefs.sync()
            w = self.open_window()
            self.assertEqual(w.settings().mode, mode)
            self.assertFalse(w.presets.dirty)

    def test_copy_rename_revert_delete(self):
        w = self.window
        b = w.presets
        b.store('a', 'Один', b.snapshot())
        w.fps.setValue(45)
        with patch.object(b, 'ask_name', return_value='Копия'):
            b.more.menu().actions()[0].trigger()
        self.assertEqual(len(b.items), 3)
        w.fps.setValue(65)
        with patch.object(b, 'ask_name', return_value='Второй'):
            b.rename_action.trigger()
        self.assertTrue(b.dirty)
        b.revert_action.trigger()
        self.assertEqual(w.fps.value(), 45)
        self.assertEqual(self.open_window().presets.combo.currentText(), 'Второй')
        with patch.object(b, 'confirm', return_value=True):
            b.delete_action.trigger()
        fresh = self.open_window().presets
        self.assertEqual(set(fresh.items), {'', 'a'})
        self.assertEqual(fresh.combo.currentText(), DEFAULT)
        self.assertFalse(fresh.delete_action.isEnabled())
        self.assertEqual(fresh.items['a'][1], fresh.defaults)

    def test_invalid_entries_do_not_break_startup(self):
        prefs = self.window.prefs
        prefs.setValue(ACTIVE, 'broken')
        prefs.setValue(ITEMS + '/broken', '{')
        for key, data in enumerate([{'fps': 10000}, {'resolution': '720'}, {'contrast': [2, -1]},
                                    {'black': 1}, {'fps': 52}]):
            prefs.setValue(f'{ITEMS}/{key}', json.dumps({'name': 'Example', 'values': data}))
        prefs.sync()
        b = self.open_window().presets
        self.assertEqual(set(b.items), {'', '4'})
        self.assertEqual(b.active, '')
        b.select(1)
        self.assertEqual(b.snapshot(), dict(b.defaults, fps=52))
