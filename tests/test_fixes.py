"""离线回归测试：使用临时目录、模拟网络和虚拟桌面后端。"""
import io
import os
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image

import archive
import backend
import backfill
import config
import export
import main
import timelapse_player as tl
from providers import geostationary as geo, sdo
from scheduler import RefreshLoop


class Fixes(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = root = Path(temp.name)
        images, frames = root / "cache", root / "frames"
        for p in (
            patch.multiple(config, APP_DIR=root, CONFIG_FILE=root / "cfg.json",
                           TIMELAPSE_DIR=frames, EXPORT_DIR=root / "out",
                           IMAGE_CACHE_DIR=images, WALLPAPER_DIR=root / "wp"),
            patch.object(archive, "TIMELAPSE_DIR", frames),
            patch.object(backend, "TIMELAPSE_DIR", frames),
            patch.object(backend, "IMAGE_CACHE_DIR", images),
            patch.object(backfill, "TIMELAPSE_DIR", frames),
            patch.object(geo, "SATELLITE_CACHE_DIR", images / "satellite"),
            patch.object(sdo, "SDO_CACHE_DIR", images / "sdo"),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.frame = root / "himawari_natural_color_1_20260824064000.jpg"
        Image.new("RGB", (256, 256), "white").save(self.frame)

    def test_config_survives_stale_backend_and_concurrent_saves(self):
        api = main.Api()
        api.set_archive_sat("himawari", True)
        api.set_sat_size(2200)
        workers = [threading.Thread(target=config.update_config, kwargs={f"k{i}": i})
                   for i in range(8)]
        for t in workers:
            t.start()
        for t in workers:
            t.join()
        cfg = config.load_config()
        self.assertEqual(archive.get_archive_sats(), ["himawari"])
        self.assertEqual(cfg["satellite_size"], 2200)
        self.assertEqual([cfg[f"k{i}"] for i in range(8)], list(range(8)))

    def test_watermark_preferences_survive_restart_and_refresh(self):
        app = backend.RealEarthBackend()
        self.assertEqual(app.get_settings()["watermark_size"], 65)
        options = {"watermark_size": 45, "watermark_x": 12, "watermark_y": 97}
        self.assertTrue(app.save_settings(options)["ok"])
        app = backend.RealEarthBackend()
        for key, value in options.items():
            self.assertEqual(app.get_settings()[key], value)
        with patch.object(backend, "fetch_satellite_image", return_value=str(self.frame)), \
             patch("wallpaper.set_wallpaper", return_value=True) as apply, \
             patch("wallpaper.watermark_image", return_value="rendered.jpg") as mark:
            app.fetch_satellite()
            self.assertTrue(app.set_sat_wallpaper()["ok"])
            self.assertEqual(mark.call_args.kwargs["settings"], options)
            self.assertEqual(apply.call_args.kwargs["style"], "center")
            app.save_settings({"watermark_size": 80})
            app._refresh("sat")
            self.assertEqual(mark.call_count, 2)
            self.assertEqual(mark.call_args.kwargs["settings"], {**options, "watermark_size": 80})
            app.save_settings({"watermark": False})
            app._refresh("sat")
            self.assertEqual(mark.call_count, 2)
            self.assertEqual(apply.call_count, 3)
            self.assertEqual(apply.call_args.args[0], str(self.frame))
            self.assertEqual(app.get_settings()["watermark_y"], 97)

    def test_watermark_invalid_config(self):
        app = backend.RealEarthBackend()
        app.save_settings({"watermark_size": None, "watermark_x": -1, "watermark_y": 220})
        self.assertEqual(config.watermark_settings(config.load_config()),
                         {"watermark_size": 65, "watermark_x": 0, "watermark_y": 100})
        app.save_settings({"watermark_size": 500})
        self.assertEqual(app.get_settings()["watermark_size"], 150)
        app.save_settings({"watermark_size": 0})
        self.assertEqual(app.get_settings()["watermark_size"], 40)

    def test_failed_write_preserves_config(self):
        config.update_config(satellite_size=540)
        with patch("storage.os.replace", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                config.update_config(satellite_size=2200)
        self.assertEqual(config.load_config()["satellite_size"], 540)

    @patch("providers.geostationary.time.sleep")
    def test_missing_tiles_never_cached_or_overwritten(self, sleep):
        def tile(url):
            if "001_001" in url:
                raise OSError("timeout")
            return Image.new("RGB", (688, 688), "white")
        with patch.object(geo, "_download_tile", side_effect=tile) as get:
            self.assertIsNone(geo.fetch_satellite_image(time_code=20260824064000))
            self.assertEqual(get.call_count, 7)
            self.assertFalse(list(geo.SATELLITE_CACHE_DIR.rglob("*.jpg")))
        with patch.object(geo, "_download_tile", side_effect=lambda u: tile("ok")):
            p = geo.fetch_satellite_image(time_code=20260824064000)
        self.assertTrue(Path(p).is_file())
        original = Path(p).read_bytes()
        with patch.object(geo, "_download_tile", side_effect=tile):
            self.assertIsNone(geo.fetch_satellite_image(time_code=20260824064000, force=True))
        self.assertEqual(Path(p).read_bytes(), original)

    def test_source_time_and_selection_invalidation(self):
        app = backend.RealEarthBackend()
        with patch.object(backend, "fetch_satellite_image", return_value=str(self.frame)), \
             patch("wallpaper.set_wallpaper", return_value=True) as wallpaper, \
             patch("wallpaper.watermark_image", return_value=str(self.frame)) as watermark:
            result = app.fetch_satellite()
            expected = datetime(2026, 8, 24, 6, 40, tzinfo=timezone.utc).astimezone()
            self.assertIn(expected.strftime("%Y-%m-%d %H:%M"), result["meta"])
            self.assertTrue(app.set_sat_wallpaper()["ok"])
            self.assertIn(expected.strftime("%H:%M"), watermark.call_args.kwargs["right_text"])
            for change, value in [(app.set_satellite, "gk2a"), (app.set_sat_size, 540),
                                  (app.set_sat_color, "geocolor")]:
                app.fetch_satellite()
                change(value)
                self.assertFalse(app.set_sat_wallpaper()["ok"])
            wallpaper.assert_called_once()

    def test_late_download_ignored(self):
        app = backend.RealEarthBackend()
        def change(**kw):
            app.set_satellite("gk2a")
            return str(self.frame)
        with patch.object(backend, "fetch_satellite_image", side_effect=change):
            self.assertFalse(app.fetch_satellite()["ok"])
            self.assertFalse(app.set_sat_wallpaper()["ok"])

    def test_pinned_source_global_switch_and_restart(self):
        app = backend.RealEarthBackend()
        with patch.object(backend, "fetch_satellite_image", return_value=str(self.frame)) as get, \
             patch("wallpaper.set_wallpaper", return_value=True) as wp, \
             patch("wallpaper.watermark_image", return_value=str(self.frame)):
            app.set_source("satellite")
            app._refresh("sat")
            wp.assert_not_called()
            app.set_sat_wallpaper()
            app.set_satellite("gk2a")
            app = backend.RealEarthBackend()
            app.set_source("apod")
            app._refresh("sat")
            self.assertEqual(wp.call_count, 2)
            self.assertEqual(get.call_args.kwargs["satellite"], "himawari")
            app.save_settings({"auto_update": False})
            app._refresh("sat")
            self.assertEqual(wp.call_count, 2)
            app.save_settings({"auto_update": True})
            app.toggle_sat_auto_refresh()
            app._refresh("sat")
            self.assertEqual(wp.call_count, 2)

    def test_manual_sdo_cache_expiry_and_failure(self):
        app = backend.RealEarthBackend()
        resp = Mock(content=self.frame.read_bytes())
        with patch.object(sdo.requests, "get", return_value=resp) as get:
            self.assertTrue(app.fetch_sdo()["ok"])
            self.assertTrue(app.fetch_sdo()["ok"])
            app._refresh("sdo")
            self.assertEqual(get.call_count, 2)
            p = Path(app.sdo_image_path)
            os.utime(p, (0, 0))
            app._refresh("sdo")
            self.assertEqual(get.call_count, 3)
            get.side_effect = OSError()
            before = p.read_bytes()
            self.assertFalse(app.fetch_sdo()["ok"])
            self.assertEqual(p.read_bytes(), before)

    def test_gk2a_backup_and_recovery(self):
        now = datetime.now(timezone.utc)
        def code(minutes):
            return int((now - timedelta(minutes=minutes)).strftime("%Y%m%d%H%M%S"))
        def fetch():
            return geo.fetch_satellite_image("gk2a", "natural_color", 2200, allow_backup=True)
        with patch.object(geo, "_get_time_code") as index, \
             patch.object(geo, "_fetch_and_compose", side_effect=lambda sat, *a, **kw: sat) as get:
            def ages(primary, backup):
                def lookup(sat, color):
                    age = primary if sat == "gk2a" else backup
                    if age is None:
                        raise OSError("offline")
                    return code(age), ""
                index.side_effect = lookup
            ages(140, 30)
            self.assertEqual(fetch(), "himawari")
            self.assertEqual(get.call_args.args[1:3], ("natural_color", 2))
            ages(25, 15)
            self.assertEqual(fetch(), "himawari")
            ages(15, 15)
            self.assertEqual(fetch(), "gk2a")
            ages(90, 120)
            self.assertEqual(fetch(), "gk2a")
            ages(None, 24)
            self.assertEqual(fetch(), "himawari")
            ages(140, 30)
            get.side_effect = [None, "primary"]
            self.assertEqual(fetch(), "primary")
            get.side_effect = lambda sat, *a, **kw: sat
            self.assertEqual(geo.fetch_satellite_image("gk2a", allow_backup=False), "gk2a")
            self.assertEqual(geo.fetch_satellite_image("gk2a", time_code=code(140),
                                                      allow_backup=True), "gk2a")

    @patch("providers.geostationary.time.sleep")
    def test_temporary_patch_and_repair(self, _sleep):
        complete = geo.SATELLITE_CACHE_DIR / "complete"
        complete.mkdir(parents=True, exist_ok=True)
        old = complete / "himawari_natural_color_2_20261229235000.jpg"
        previous = Image.new("RGB", (64,64), "green")
        previous.paste("red", (32,16,48,32))
        previous.save(old, quality=99)
        missing = {"001_002.png"}

        def tile(url):
            if url.split("/")[-1] in missing:
                raise OSError("offline")
            return Image.new("RGB", (16,16), "blue")

        code = 20261230000000
        with patch.dict(geo.SATELLITE_SIZES, himawari=16), \
             patch.object(geo, "_get_time_code", return_value=(code,"")), \
             patch.object(geo, "_download_tile", side_effect=tile):
            partial = geo.fetch_satellite_image("himawari",target_size=50)
            self.assertEqual(geo.patch_info(partial)[0],1)
            self.assertEqual(Path(partial).parent.name,"partial")
            self.assertEqual(geo.observation_time(partial), geo.observation_time("a_20261230000000.jpg"))
            with Image.open(partial) as image:
                self.assertGreater(image.getpixel((40,24))[0],220)
                self.assertGreater(image.getpixel((24,24))[2],220)
            self.assertEqual(list(complete.iterdir()), [old])
            self.assertIsNone(geo.fetch_satellite_image("himawari",target_size=50,time_code=code))
            missing.clear()
            repaired = geo.fetch_satellite_image("himawari",target_size=50)
            self.assertIsNone(geo.patch_info(repaired))
            self.assertEqual(Path(repaired).parent,complete)
            with Image.open(repaired) as image:
                self.assertGreater(image.getpixel((40,24))[2],220)

    def test_patch_rejects_wrong_source_and_stale(self):
        complete = geo.SATELLITE_CACHE_DIR / "complete"
        complete.mkdir(parents=True, exist_ok=True)
        target = complete / "gk2a_natural_color_2_20261230010000.jpg"
        canvas = Image.new("RGB",(64,64))
        for stem in ("gk2a_geocolor_2_20261230005000","himawari_natural_color_2_20261230005000",
                     "gk2a_natural_color_2_20261230002000","gk2a_natural_color_2_20261230011000"):
            canvas.save(complete/(stem+".jpg"))
        self.assertIsNone(geo._patch_missing(canvas,target,[(1,1)],16))

    def test_partial_not_archived(self):
        app = backend.RealEarthBackend()
        path = self.root/"himawari_natural_color_2_patch12-20261230003000_20261230004000.jpg"
        Image.new("RGB",(64,64),"blue").save(path)
        with patch.object(backend,"fetch_satellite_image",return_value=str(path)), \
             patch.object(backend,"archive_frame") as archive_call:
            result = app.fetch_satellite()
            self.assertTrue(result["patched"])
            self.assertIn("2 块沿用",result["meta"])
            archive_call.assert_not_called()

    def test_index_failover_and_stale(self):
        with patch.object(geo, "_index", side_effect=[OSError("timeout"), {20250101003000}]) as lookup:
            self.assertEqual(geo._times("himawari", "natural_color"), {20250101003000})
            self.assertEqual(lookup.call_args.args[0], geo.SLIDER)
        with patch.object(geo, "_index", side_effect=[{20250101000000},{20250101001000}]):
            self.assertEqual(geo._get_time_code("himawari", "natural_color")[0], 20250101001000)

    @patch("providers.geostationary.time.sleep")
    def test_alternate_tile_and_cache(self, sleep):
        data = io.BytesIO()
        Image.new("RGB", (688,688), "blue").save(data,"PNG")
        response = Mock(content=data.getvalue())
        with patch("requests.get", side_effect=[OSError("timeout"),response]) as get:
            path = geo.fetch_satellite_image("himawari",target_size=540,time_code=20250101000000)
            self.assertTrue(Path(path).exists())
            self.assertTrue(get.call_args.args[0].startswith(geo.SLIDER))
            with geo._download_tile(get.call_args.args[0]) as im:
                self.assertEqual(im.size,(688,688))
            self.assertEqual(get.call_count,2)

    def test_balance_and_full_disk_fallback(self):
        now = datetime.now(timezone.utc)
        def code(age):
            return int((now-timedelta(minutes=age)).strftime("%Y%m%d%H%M%S"))
        with patch.object(geo,"_get_time_code",return_value=(code(25),"")) as index, \
             patch.object(geo,"_jma_latest",return_value=(code(15),None)), \
             patch.object(geo,"_jma_image",return_value="quick"), \
             patch.object(geo,"_fetch_and_compose",side_effect=[None,"complete"]) as compose:
            self.assertEqual(geo.fetch_satellite_image("gk2a",target_size=2200,route="asia-balanced"),"complete")
            self.assertEqual([c.args[2] for c in compose.call_args_list],[2,1])
            self.assertEqual(compose.call_args_list[0].args[3],compose.call_args_list[1].args[3])
            index.return_value = (code(45),"")
            self.assertEqual(geo.fetch_satellite_image("gk2a",route="asia-balanced"),"quick")
        app = backend.RealEarthBackend()
        self.assertEqual(app.select_source("asia-balanced")["provider"], "亚太均衡")
        self.assertTrue(geo.reduced_frame("himawari_natural_color_1_20250101000000.jpg",
                        {"route":"asia-hd","target_size":2200}))

    def test_source_selection_persistence_and_pin(self):
        app = backend.RealEarthBackend()
        info = app.select_source("jma:tre")
        self.assertEqual((info["pixels"], info["color_label"]), (601, "真彩增强"))
        self.assertEqual(backend.RealEarthBackend().satellite_route, "jma:tre")
        with patch.object(backend, "fetch_satellite_image", return_value=str(self.frame)) as fetch, \
             patch.object(backend, "apply_wallpaper", return_value=True):
            self.assertTrue(app.fetch_satellite()["ok"])
            self.assertEqual(fetch.call_args.kwargs["route"], "jma:tre")
            self.assertTrue(app.set_sat_wallpaper()["ok"])
        app.set_satellite("goes-18")
        self.assertEqual(app.satellite_route, "auto")
        self.assertEqual(app.config["wallpaper_options"]["route"], "jma:tre")
        self.assertEqual(app.select_source("noaa:goes-19")["color"], "geocolor")
        self.assertEqual(app.set_sat_size(2200)["pixels"], 5424)
        self.assertEqual(app.set_sat_color("natural_color")["route"], "auto")
        with self.assertRaises(ValueError):
            app.select_source("other")

    def test_slider_products(self):
        self.assertEqual(set(geo.CATALOG), set(geo.SATELLITE_SIZES))
        for sat in geo.CATALOG:
            for color in geo.COLOR_MODES:
                self.assertIn(geo.product_id(sat, color), geo.CATALOG[sat][1])
        for m in range(1,17):
            self.assertIn(f"band_m{m:02}", geo.CATALOG["jpss"][1])
        self.assertIn("jpss---southern_hemisphere/cira_geocolor/",
                      geo._build_url("jpss-south", 0, "geocolor", 20261230000000))
        self.assertEqual(geo.SATELLITE_SIZES["meteosat-12"], 696)

    def test_overlay_common_time_and_alpha(self):
        layers = [["geocolor",100],["blowing_snow_rgb",50],["cloud_mask_cira_clavr-x",0]]
        def slots(sat, product):
            return {20261230000000,20261230001000} if product == "geocolor" else {20261230000000}
        def tile(url):
            color = (255,0,0,255) if "/geocolor/" in url else (0,0,255,128)
            return Image.new("RGBA",(688,688),color)
        with patch.object(geo,"_times",side_effect=slots) as idx, patch.object(geo,"_download_tile",side_effect=tile):
            path = geo.fetch_satellite_image("himawari",target_size=540,layers=layers)
            self.assertTrue(path.endswith("_20261230000000.jpg"))
            self.assertEqual(idx.call_count,2)
            with Image.open(path) as img:
                r,g,b = img.getpixel((20,20))
                self.assertTrue(185 < r < 200 and 55 < b < 73)
            idx.side_effect = [{20261230000000},{20261230001000}]
            with self.assertRaisesRegex(ValueError,"共同"):
                geo.fetch_satellite_image("himawari",layers=layers)

    def test_layer_persistence(self):
        app = backend.RealEarthBackend()
        app.set_satellite("jpss")
        layers = [["cira_geocolor",100],["band_m01",45]]
        app.set_layers("jpss",layers)
        self.assertEqual(backend.RealEarthBackend()._options("sat")["layers"],layers)
        with self.assertRaises(ValueError):
            app.set_layers("jpss", [["bad",100]])
        with self.assertRaises(ValueError):
            app.set_layers("jpss", [["band_m01",100],["band_m02",101]])
        app.set_satellite("meteosat-12")
        self.assertNotIn("layers",app._options("sat"))

    def test_source_inspection(self):
        def lookup(sat, color):
            if sat == "gk2a":
                raise OSError("offline")
            return 20250101100000, ""
        with patch.object(geo, "_get_time_code", side_effect=lookup), \
             patch.object(geo, "_noaa_latest", return_value=(20250101101000, None)), \
             patch.object(geo, "_jma_latest", return_value=(20250101102000, None)), \
             patch.object(geo, "_download_tile") as tile:
            rows = geo.inspect_sources(1080)
            self.assertEqual(len(rows), 27)
            self.assertEqual(rows[0]["provider"], "JMA")
            self.assertEqual(sum(bool(r["epoch"]) for r in rows), 25)
            self.assertIsNone(rows[-1]["epoch"])
            tile.assert_not_called()

    def test_locked_route_and_asia_modes(self):
        with patch.object(geo, "_get_time_code", side_effect=lambda sat, color:
                          (20250101001000 if sat == "himawari" else 20250101002000, None)) as idx, \
             patch.object(geo, "_jma_latest", return_value=(20250101003000, None)), \
             patch.object(geo, "_jma_image", return_value="quick") as quick, \
             patch.object(geo, "_fetch_and_compose", side_effect=lambda sat,*a,**k:sat):
            self.assertEqual(geo.fetch_satellite_image(route="jma:b13"), "quick")
            quick.assert_called_once_with(20250101003000, "b13")
            idx.assert_not_called()
            self.assertEqual(geo.fetch_satellite_image(route="asia-hd"), "gk2a")
            self.assertEqual(geo.fetch_satellite_image(route="asia-fast"), "quick")
            self.assertEqual(geo.fetch_satellite_image(route="cira:himawari:natural_color"), "himawari")
            quick.side_effect = OSError("no image")
            self.assertIsNone(geo.fetch_satellite_image(route="jma:tre"))

    def test_goes_migration(self):
        config.save_config(dict(satellite_id="goes-16", wallpaper_options={"satellite":"goes-16"},
                                timelapse_archive_sats=["goes-16", "goes-19"]))
        migrated = config.load_config()
        self.assertEqual(migrated["satellite_id"], "goes-19")
        self.assertEqual(migrated["wallpaper_options"]["satellite"], "goes-19")
        self.assertEqual(migrated["timelapse_archive_sats"], ["goes-19"])

    def test_noaa_index_and_image(self):
        with patch.object(geo.urllib.request, "urlopen") as request:
            reply = request.return_value.__enter__.return_value
            reply.read.return_value = (
                b'<a href="20243662350_GOES19-ABI-FD-GEOCOLOR-678x678.jpg">'
                b'<a href="20250010000_GOES19-ABI-FD-GEOCOLOR-5424x5424.jpg">'
                b'<a href="20250010000_GOES18-ABI-FD-GEOCOLOR-678x678.jpg">')
            code = geo._noaa_latest("goes-19", 540)[0]
            self.assertEqual(code, 20241231235000)
            data = io.BytesIO()
            Image.new("RGB", (678, 678)).save(data, "JPEG")
            reply.read.return_value = data.getvalue()
            path = geo._noaa_image("goes-19", 540, code, False)
            self.assertIn("20243662350_GOES19", request.call_args.args[0])
            self.assertEqual(geo.satellite_frame_info(path, "goes-19")[2], "NOAA STAR")
            with self.assertRaises(ValueError):
                geo._noaa_image("goes-19", 1080, code, False)

    def test_goes_routing(self):
        with patch.object(geo, "_get_time_code", return_value=(20250101003021, "")), \
             patch.object(geo, "_noaa_latest", return_value=(20250101004000, None)) as latest, \
             patch.object(geo, "_noaa_image", return_value="noaa") as direct, \
             patch.object(geo, "_fetch_and_compose", return_value="cira"):
            self.assertEqual(geo.fetch_satellite_image("goes-18", "geocolor"), "noaa")
            direct.side_effect = OSError("broken image")
            self.assertEqual(geo.fetch_satellite_image("goes-19", "geocolor"), "cira")
            latest.reset_mock()
            geo.fetch_satellite_image("goes-19", "natural_color")
            geo.fetch_satellite_image("goes-19", "geocolor", time_code=20250101003021)
            latest.assert_not_called()

    def test_jma_products(self):
        data = io.BytesIO()
        Image.new("RGB", (601, 601)).save(data, "JPEG")
        with patch.object(geo, "_jma_request", return_value=data.getvalue()):
            paths = {geo._jma_image(20250101002000, p) for p in geo.JMA_PRODUCTS}
            self.assertEqual(len(paths), 3)
            for path in paths:
                self.assertEqual(geo.satellite_frame_info(path, "gk2a")[2], "JMA")

    def test_jma_midnight(self):
        slot = datetime(2025, 1, 1, 0, 5, tzinfo=timezone.utc)
        with patch.object(geo.urllib.request, "urlopen") as request:
            response = request.return_value.__enter__.return_value
            response.headers = {"Last-Modified": "Tue, 31 Dec 2024 00:02:00 GMT"}
            with self.assertRaises(ValueError):
                geo._jma_latest(slot)
            response.headers = {"Last-Modified": "Wed, 01 Jan 2025 00:02:00 GMT"}
            self.assertEqual(geo._jma_latest(slot)[0], 20241231235000)

    def test_jma_priority(self):
        with patch.object(geo, "_get_time_code", return_value=(20250101003000, "")), \
             patch.object(geo, "_jma_latest") as latest, \
             patch.object(geo, "_jma_image", return_value="quick") as quick, \
             patch.object(geo, "_fetch_and_compose", return_value="hd"):
            latest.return_value = (20250101003000, "")
            self.assertEqual(geo.fetch_satellite_image(quicklook=True), "hd")
            latest.return_value = (20250101004000, "")
            self.assertEqual(geo.fetch_satellite_image(quicklook=True), "quick")
            quick.side_effect = OSError("bad frame")
            self.assertEqual(geo.fetch_satellite_image(quicklook=True), "hd")
            latest.reset_mock()
            geo.fetch_satellite_image(color="geocolor", quicklook=True)
            geo.fetch_satellite_image(time_code=20250101003000, quicklook=True)
            latest.assert_not_called()

    def test_backup_label_pinning_and_duplicates(self):
        app = backend.RealEarthBackend()
        app.set_satellite("gk2a")
        with patch.object(backend, "fetch_satellite_image", return_value=str(self.frame)), \
             patch.object(backend, "archive_frame") as archive_call, \
             patch.object(backend, "apply_wallpaper", return_value=True) as apply:
            self.assertIn("备用", app.fetch_satellite()["title"])
            archive_call.assert_called_with("himawari", str(self.frame))
            self.assertTrue(app.set_sat_wallpaper()["ok"])
            self.assertEqual(app.config["wallpaper_options"]["satellite"], "gk2a")
            app._refresh("sat")
            apply.assert_called_once()
            self.assertIn("备用", apply.call_args.kwargs["left_text"])

    def test_refresh_finishes_after_error(self):
        app = backend.RealEarthBackend()
        app._window = Mock()
        with patch.object(backend, "fetch_satellite_image", return_value=None):
            app._refresh("sat")
        app._window.evaluate_js.assert_called_with("window.onSatRefreshing(false)")

    def test_backfill_local_day(self):
        start = datetime(2026, 8, 23, tzinfo=timezone.utc)
        codes = [int((start + timedelta(minutes=i * 10)).strftime("%Y%m%d%H%M%S"))
                 for i in range(432)]
        task = {"cancel": False}
        with patch.object(backfill, "_load_remote_times", return_value=codes + codes) as times, \
             patch.object(backfill, "fetch_satellite_image", return_value=str(self.frame)) as get, \
             patch.object(backfill, "archive_frame", return_value={"ok": True, "is_new": True}), \
             patch.object(backfill.time, "sleep"):
            backfill.backfill("himawari", "2026-08-24", "2026-08-24", task=task)
        times.assert_called_once()
        self.assertEqual(task["total"], 144)
        self.assertEqual(get.call_count, 144)
        for call in get.call_args_list:
            self.assertEqual(archive.utc_to_local(call.kwargs["time_code"])[0], "2026-08-24")

    def test_no_false_success_on_archive_failure(self):
        code = 20260824064000
        day = archive.utc_to_local(code)[0]
        with patch.object(backfill, "_load_remote_times", return_value=[code]), \
             patch.object(backfill, "fetch_satellite_image", return_value=str(self.frame)), \
             patch.object(backfill, "archive_frame", return_value={"ok": False}):
            with self.assertRaisesRegex(RuntimeError, "新增 0 / 已有 0 / 失败 1"):
                backfill.backfill("himawari", day, day)

    def test_player_geometry_and_memory(self):
        p = tl.TimelapsePlayer(cache_mb=1)
        p._source = SimpleNamespace(dir=self.root)
        p._backend = SimpleNamespace(_w=800, _h=450)
        im = p._load_frame(self.frame.name)
        self.assertEqual(im.convert("L").getbbox(), (175, 0, 625, 450))
        self.assertFalse(p._cache)

    def test_stop_paused_and_scan_interval(self):
        fake = Mock(_w=320, _h=180)
        player = tl.TimelapsePlayer(fps=30, low_fps=30)
        with patch.object(tl, "Win32Backend", return_value=fake), \
             patch.object(tl.FrameSource, "list", return_value=[self.frame.name]) as scan, \
             patch.object(player, "_load_frame", return_value=None):
            player.start("himawari")
            thread = player._thread
            time.sleep(.15)
            player.pause()
            time.sleep(.08)
            player.stop()
            self.assertFalse(thread.is_alive())
            self.assertGreaterEqual(fake.show.call_count, 2)
            self.assertEqual(scan.call_count, 1)
            fake.close.assert_called_once()

    def test_clock_singleton(self):
        clock = RefreshLoop(Mock(), Mock())
        clock.start()
        first = clock.thread
        clock.start()
        self.assertIs(first, clock.thread)
        clock.stop()
        first.join(1)
        self.assertFalse(clock.running)

    def test_autostart_error_reported(self):
        app = backend.RealEarthBackend()
        with patch.object(backend, "set_startup", side_effect=OSError("denied")):
            self.assertFalse(app.save_settings({"auto_start": True})["ok"])
        self.assertFalse(config.load_config()["auto_start"])

    def test_media_export(self):
        self.assertEqual(main.smoke_test(), config.APP_VERSION)

    def test_canceled_export_preserves_previous_file(self):
        out = self.root / "test.mp4"
        out.write_bytes(b"before")
        with patch.object(export, "_collect_frames", return_value=[str(self.frame)]):
            with self.assertRaisesRegex(RuntimeError, "已取消"):
                export.export_timelapse("sat", "a", "b", fmt="mp4", out_path=out,
                                        task={"cancel": True})
        self.assertEqual(out.read_bytes(), b"before")
