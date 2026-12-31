import unittest
from unittest.mock import patch
import requests
import mission


class MissionTests(unittest.TestCase):
    def test_limits(self):
        mission.validate(dict(mission.DEFAULTS, birthday="2000-02-29"))
        for bad in (dict(birthday="9999-01-01"), dict(birthday="2025-02-29"),
                    dict(focus_minutes=0), dict(rest_minutes=61), dict(focus_minutes=1.5)):
            with self.assertRaises(ValueError):
                mission.validate(dict(mission.DEFAULTS, **bad))

    @patch("mission.requests.get")
    def test_weather(self, get):
        mission._cache.clear()
        cfg = dict(city_lat=0, city_lon=0)
        self.assertFalse(mission.weather(cfg)["ok"])
        get.assert_not_called()
        cfg["weather_enabled"] = True
        get.return_value.json.return_value = {"current": dict(temperature_2m=15,
            relative_humidity_2m=60, wind_speed_10m=5, weather_code=2, time="2026-12-31T10:00")}
        self.assertEqual(mission.weather(cfg)["summary"], "多云  15.0°C")
        self.assertTrue(mission.weather(cfg)["ok"])
        get.assert_called_once()
        get.side_effect = requests.Timeout()
        self.assertFalse(mission.weather(dict(cfg, city_lon=10))["ok"])
        self.assertEqual(get.call_count, 2)

    def test_moon_and_themes(self):
        from PIL import Image
        import cosmos
        new, full = [cosmos.lunar_disc(60, phase) for phase in (0, 180)]
        self.assertLess(new.getpixel((30,30))[0], full.getpixel((30,30))[0])
        for theme in ("base", "port"):
            im = Image.new("RGB", (800, 600))
            cosmos.foreground(im, dict(moon=True, scene_theme=theme),400,300,500,500)
            self.assertTrue(im.getbbox())
