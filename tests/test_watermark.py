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

    @patch("wallpaper._work_area", return_value=(0, 0, 1280, 670))
    @patch("wallpaper._get_screen_size", return_value=(1280, 720))
    def test_size_and_anchors_after_layout(self, screen, area):
        with TemporaryDirectory() as tmp, patch.object(wallpaper, "_WATERMARK_DIR", Path(tmp)):
            src = Path(tmp) / "square.png"
            Image.new("RGB", (400, 400)).save(src)

            def bounds(size=None, x=100, y=0, style="fill", scale=50):
                settings = {"watermark_x": x, "watermark_y": y}
                if size is not None:
                    settings["watermark_size"] = size
                path = wallpaper.watermark_image(str(src), "GK2A (韩国)", "观测 15:10",
                                                 settings=settings, desktop=(style, 50, 50, scale))
                with Image.open(path) as image:
                    self.assertEqual(image.size, (1280, 720))
                    return image.convert("L").point(lambda v: 255 if v > 50 else 0).getbbox()

            widths = []
            for size in (40, None, 100, 150):
                left, top, right, bottom = bounds(size)
                self.assertGreater(left, 900)
                self.assertLess(bottom, 140)
                widths.append(right - left)
            self.assertTrue(all(a < b for a, b in zip(widths, widths[1:])))
            for style in ("fill", "center", "tile", "fit", "stretch"):
                with self.subTest(style=style):
                    left, top, right, bottom = bounds(x=0, y=100, style=style)
                    self.assertLess(right, 300)
                    self.assertGreater(top, 540)
                    self.assertLess(bottom, 670)
            left, top, right, bottom = bounds(x=50, y=50, scale=90)
            self.assertAlmostEqual((left + right) / 2, 640, delta=10)
            self.assertAlmostEqual((top + bottom) / 2, 335, delta=10)

    def test_wallpaper_styles_and_custom_offset(self):
        source = Image.new("RGB", (3, 3), "red")
        source.putpixel((0, 0), (0, 255, 0))
        tile = wallpaper._desktop_canvas(source, (11, 8), "tile", 50, 50, 50)
        for x in range(11):
            for y in range(8):
                self.assertEqual(tile.getpixel((x, y)), source.getpixel((x % 3, y % 3)))
        custom = wallpaper._desktop_canvas(source, (11, 8), "fill", 100, 0, 50)
        self.assertEqual(custom.getpixel((8, 0)), (0, 255, 0))
        self.assertEqual(custom.getpixel((0, 0)), (0, 0, 0))
        fit = wallpaper._desktop_canvas(source, (11, 8), "fit", 50, 50, 50)
        self.assertEqual(fit.getpixel((0, 0)), (0, 0, 0))
        self.assertEqual(fit.getpixel((6, 6)), (255, 0, 0))

    def test_relative_pan_and_zoom(self):
        src = Image.new("RGB", (100, 100), "white")
        def bounds(x, y, zoom, mode="fit"):
            return wallpaper._desktop_canvas(src, (200, 100), mode, x, y, zoom, True).getbbox()
        self.assertEqual(bounds(0, 0, 100), (50, 0, 150, 100))
        self.assertEqual(bounds(0, 0, 100, "fill"), (0, 0, 200, 100))
        self.assertEqual(bounds(10, 10, 50), (95, 35, 145, 85))
        self.assertEqual(bounds(25, 0, 200), (50, 0, 200, 100))
        self.assertEqual(bounds(-25, 0, 200), (0, 0, 150, 100))
        self.assertEqual(wallpaper.layout_settings({"desktop_zoom": 0})["desktop_zoom"], 20)

    def test_relative_layout_without_watermark(self):
        with TemporaryDirectory() as tmp, patch.object(wallpaper, "_COMPOSED_DIR", Path(tmp)), \
             patch.object(wallpaper, "_get_screen_size", return_value=(320, 180)), \
             patch.object(wallpaper, "set_wallpaper", return_value=True) as apply:
            src = Path(tmp) / "src.png"
            Image.new("RGB", (50, 50), "white").save(src)
            cfg = dict(watermark=False, desktop_layout_v2=True, desktop_zoom=50, wallpaper_style="fit")
            wallpaper.apply_wallpaper(src, "demo", cfg, left_text="", right_text="", output_key="demo")
            with Image.open(apply.call_args.args[0]) as out:
                self.assertEqual(out.size, (320, 180))
                self.assertLess(out.getpixel((90, 90))[0], 10)
                self.assertGreater(out.getpixel((160, 90))[0], 245)
