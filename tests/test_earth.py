import datetime as dt
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PIL import Image

import orbit
import updates
import wallpaper as wp

TLE = """CSS (TIANHE)
1 48274U 21035A   26363.57267632  .00005516  00000+0  71589-4 0  9994
2 48274  41.4679 214.6157 0006294 167.2380 192.8619 15.59514340323687"""


class EarthTests(unittest.TestCase):
    def test_orbit(self):
        date = dt.datetime(2026, 12, 30, tzinfo=orbit.UTC)
        sat, epoch = orbit._parse(TLE, date)
        lat, lon, alt = orbit.position(sat, epoch)
        self.assertLess(abs(lat), .1)
        self.assertTrue(350 < alt < 440)
        self.assertTrue(-180 <= lon <= 180)
        with self.assertRaises(ValueError):
            orbit._parse(TLE, date + dt.timedelta(days=4))
        with self.assertRaises(ValueError):
            orbit._parse(TLE[:-1]+"0", date)

    def test_track_samples(self):
        sat, epoch = orbit._parse(TLE, dt.datetime(2026,12,30,tzinfo=orbit.UTC))
        with patch.object(orbit, "elements", return_value=(sat,epoch)), \
             patch.object(orbit, "position", return_value=[1,2,3]):
            d = orbit.track()
            self.assertEqual(len(d["points"]),181)
            self.assertEqual(d["current"],d["points"][90])

    def test_geostationary(self):
        for sat, origin in wp.ORIGINS.items():
            self.assertEqual(wp.project(sat,0,origin),(.5,.5))
            self.assertIsNone(wp.project(sat,0,origin+180))
        x,y = wp.project("himawari",30.29,120.16)
        self.assertTrue(0 < x < .5 and 0 < y < .5)
        self.assertIsNone(wp.project("goes-19",30.29,120.16))

    def test_stars_and_city(self):
        canvas = Image.new("RGB",(900,500))
        layout = ("fit",0,0,100,True)
        wp.decorate(canvas,500,layout,"himawari",dict(stars=True))
        self.assertIsNone(canvas.crop((300,120,600,380)).getbbox())
        self.assertIsNotNone(canvas.getbbox())
        wp.decorate(canvas,500,layout,"himawari",dict(city_enabled=True,city_lat=0,
                    city_lon=140.7,city_name="Test"))
        self.assertNotEqual(canvas.getpixel((450,250)),(0,0,0))
        self.assertEqual(wp.layout_settings({"desktop_y":136})["desktop_y"],136)

    def test_update_hash(self):
        content = b"test fixture"
        sha = hashlib.sha256(content).hexdigest()
        meta = dict(tag="v1.4.0",size=len(content),digest="sha256:"+sha)
        with tempfile.TemporaryDirectory() as d, patch.object(updates.requests,"get") as get:
            path = Path(d)/"file.exe"
            get.return_value.text = sha+"  "+updates.ASSET
            response = get.return_value.__enter__.return_value
            response.iter_content.return_value = [content]
            updates.download(meta,path,lambda n:None)
            self.assertEqual(path.read_bytes(),content)
            path.unlink()
            response.iter_content.return_value = [b"x"*len(content)]
            with self.assertRaises(ValueError):
                updates.download(meta,path,lambda n:None)

    def test_restart_and_rollback(self):
        with tempfile.TemporaryDirectory() as d, patch.object(updates.subprocess,"Popen") as run:
            target = Path(d)/updates.ASSET
            target.write_bytes(b"original")
            stage = Path(d)/".livingearth-update-test"/updates.ASSET
            stage.parent.mkdir()
            stage.write_bytes(b"updated")
            run.side_effect = OSError()
            with self.assertRaises(OSError):
                updates.replace_and_restart(stage)
            self.assertEqual(target.read_bytes(),b"original")
            run.side_effect = None
            updates.replace_and_restart(stage)
            self.assertEqual(target.read_bytes(),b"updated")
            self.assertEqual(target.with_suffix(".exe.bak").read_bytes(),b"original")

    def test_versions(self):
        self.assertGreater(updates.version("v1.10.0"), updates.version("1.9.1"))
        with self.assertRaises(ValueError):
            updates.version("v1.4.0-beta")
