"""Regression tests for strict chronological optimizer split boundaries."""
import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).with_name("TSL_HISTORICAL_ENGINE_OPTIMIZER.py")
SPEC = importlib.util.spec_from_file_location("historical_optimizer", SCRIPT)
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class RollingOriginBoundaryTests(unittest.TestCase):
    def test_every_target_stays_inside_its_split(self):
        horizon = 3
        splits = [(512, 1200), (1200, 1500), (1500, 1900)]
        origins = [MODULE.rolling_origins(start, end, 12, horizon) for start, end in splits]
        for (start, end), points in zip(splits, origins):
            self.assertGreaterEqual(len(points), 10)
            self.assertTrue(all(point >= start for point in points))
            self.assertTrue(all(point + horizon <= end for point in points))

    def test_adjacent_splits_never_share_target_bars(self):
        train = MODULE.rolling_origins(512, 1000, 12, 3)
        validation = MODULE.rolling_origins(1000, 1200, 12, 3)
        test = MODULE.rolling_origins(1200, 1500, 12, 3)
        self.assertLess(max(train) + 2, 1000)
        self.assertGreaterEqual(min(validation), 1000)
        self.assertLess(max(validation) + 2, 1200)
        self.assertGreaterEqual(min(test), 1200)

    def test_too_short_split_returns_no_origins(self):
        self.assertEqual(MODULE.rolling_origins(100, 102, 12, 3), [])

    def test_single_origin_is_valid(self):
        self.assertEqual(MODULE.rolling_origins(512, 520, 1, 3), [512])


if __name__ == "__main__":
    unittest.main()
