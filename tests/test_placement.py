from unittest import TestCase

from alece import placement


class GeometryTests(TestCase):
    def test_closed_axis_aligned_rectangle_both_orders(self):
        for rect in (
            [0, 0, "L", 100, 0, 100, 200, 0, 200, 0, 0],
            [0, 200, "L", 100, 200, 100, 0, 0, 0, 0, 200],
        ):
            placement._rectangle(rect, 2540, 5080)

    def test_rectangle_rejects_self_crossing_and_stale_bounds(self):
        for rect in (
            [0, 0, "L", 100, 200, 100, 0, 0, 200, 0, 0],
            [0, 0, "L", 100, 0, 100, 200, 0, 200, 1, 0],
            [0, 0, "L", 100, 0, 100, 201, 0, 201, 0, 0],
            [0, 0, "L", 100, 0, 100, 200, 0, 200, 0, 200],
            [0, 0, "ARC", 100, 0, 100, 200, 0, 200, 0, 0],
        ):
            with self.assertRaises(ValueError):
                placement._rectangle(rect, 2540, 5080)

    def test_readout_precision_is_local(self):
        self.assertTrue(placement._near(196.85, 5000))
        self.assertFalse(placement._near(196.9, 5000))
        self.assertTrue(placement._near(196.9, 5000, 1.3))
        for v in (True, None, "0", float("nan"), float("inf")):
            self.assertFalse(placement._near(v, 0))
