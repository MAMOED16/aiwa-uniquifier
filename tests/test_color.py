from dataclasses import replace
import unittest

from unicalisator.core import Settings, color_values, ExportError


class ColorTests(unittest.TestCase):
    def test_ranges_are_independent_and_fixed_values_stay_fixed(self):
        cfg=Settings(seed=42,contrast=(-10,10),brightness=[3,3],warmth=(2,4))
        values=[color_values(cfg,n) for n in range(12)]
        self.assertGreater(len({v['contrast'] for v in values}),1)
        for v in values:
            self.assertTrue(.99<=v['contrast']<=1.01)
            self.assertAlmostEqual(v['brightness'],.001)
            self.assertAlmostEqual(v['red']+v['blue'],2)
        locked=color_values(replace(cfg,contrast=1,brightness=-1),1)
        self.assertAlmostEqual(locked['contrast'],1.001)
        self.assertAlmostEqual(locked['brightness'],-1/3000)
        self.assertEqual(color_values(replace(cfg,color=False),1),
                         dict(contrast=1,brightness=0,saturation=1,gamma=1,red=1,blue=1))

    def test_invalid_range_is_rejected_before_export(self):
        for value in ((3,-2),(-31,0),[0],(1,31)):
            with self.assertRaises(ExportError):
                Settings(contrast=value).validate()
