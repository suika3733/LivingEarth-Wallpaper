import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image

import wallpaper


class WatermarkTests(unittest.TestCase):
    def test_mixed_script_and_timezone(self):
        stamp = "观测 2026-12-29 15:10 (UTC+0800)"
        rows = wallpaper._label_lines("来源: GK2A (韩国)", stamp, 28)
        self.assertEqual(["".join(t for t, _, _ in row) for row in rows],
                         ["GK2A (韩国)", stamp])
        self.assertEqual(len(wallpaper._label_lines("NASA", None, 20)), 1)

    def test_long_label_and_missing_fonts(self):
        with patch.object(wallpaper, "_FONT_DIR", Path("no-fonts")):
            badge = wallpaper._watermark_badge("来源: NASA", "X" * 150, 15, 280)
        self.assertLessEqual(badge.width, 280)
        self.assertGreater(badge.height, 0)

    def test_corner_and_source_unchanged(self):
        with TemporaryDirectory() as tmp, patch.object(wallpaper, "_WATERMARK_DIR", Path(tmp)):
            src = Path(tmp) / "source.png"
            Image.new("RGB", (1280, 720)).save(src)
            original = src.read_bytes()
            out = wallpaper.watermark_image(str(src), "来源: GK2A (韩国)", "观测 15:10")
            with Image.open(out) as image:
                x, y, right, bottom = image.getbbox()
                self.assertGreater(x, 900)
                self.assertLess(bottom, 150)
            self.assertEqual(src.read_bytes(), original)
