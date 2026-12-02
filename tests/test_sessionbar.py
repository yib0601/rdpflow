from __future__ import annotations

import unittest

from rdpflow.sessionbar_geometry import (
    BAR_HEIGHT,
    BAR_MARGIN_INNER,
    BAR_WIDTH,
    HOVER_STRIP_HEIGHT,
    bar_position,
    pointer_over_bar,
)


class BarPositionTests(unittest.TestCase):
    def test_centers_in_wide_session(self):
        self.assertEqual(bar_position((100, 50, 1000, 800)), (100 + (1000 - BAR_WIDTH) // 2, 50 + BAR_MARGIN_INNER))

    def test_clamps_left_when_session_narrower_than_bar(self):
        # 窗口比条还窄时贴左边，不让 left 跑到窗口外面变负数。
        left, top = bar_position((100, 50, 200, 800))
        self.assertEqual(left, 100)
        self.assertEqual(top, 50 + BAR_MARGIN_INNER)

    def test_tracks_window_offset(self):
        left, top = bar_position((0, 0, 1920, 1080))
        self.assertEqual(left, (1920 - BAR_WIDTH) // 2)
        self.assertEqual(top, BAR_MARGIN_INNER)


class PointerOverBarTests(unittest.TestCase):
    def setUp(self):
        self.geometry = (100, 50, 1000, 800)
        self.left, self.top = bar_position(self.geometry)

    def test_pointer_in_top_strip_shows_bar(self):
        self.assertTrue(pointer_over_bar((600, 50 + 5), self.geometry, self.left, self.top))
        self.assertTrue(pointer_over_bar((600, 50 + HOVER_STRIP_HEIGHT - 1), self.geometry, self.left, self.top))

    def test_pointer_below_strip_outside_bar_hides(self):
        # 热区和条本体的并集到 top+BAR_HEIGHT 为止；再往下才是"该收起"的区域。
        self.assertFalse(pointer_over_bar((600, self.top + BAR_HEIGHT + 20), self.geometry, self.left, self.top))

    def test_pointer_on_bar_body_keeps_it_visible(self):
        # 条比热区高；鼠标挪到条下半部分的按钮上时不能收回去。
        self.assertTrue(pointer_over_bar((self.left + 10, self.top + BAR_HEIGHT - 1), self.geometry, self.left, self.top))

    def test_pointer_outside_session_window_hides(self):
        self.assertFalse(pointer_over_bar((50, 55), self.geometry, self.left, self.top))

    def test_no_pointer_or_no_window_hides(self):
        self.assertFalse(pointer_over_bar(None, self.geometry, self.left, self.top))
        self.assertFalse(pointer_over_bar((600, 55), None, self.left, self.top))


if __name__ == "__main__":
    unittest.main()
