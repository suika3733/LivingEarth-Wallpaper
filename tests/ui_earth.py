"""Isolated headless Edge smoke test with a local backend and offline fixtures."""
import os
import sys
from pathlib import Path
import tempfile
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def run():
    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge", headless=True)
        os.environ["USERPROFILE"] = os.environ["HOME"] = tmp
        import backend
        app = backend.RealEarthBackend()
        page = browser.new_page(viewport={"width": 1060, "height": 720})
        page.set_default_timeout(8000)
        errors = []
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        points = [[30, (i*2+170+180)%360-180, 400] for i in range(181)]
        checks = iter([dict(ok=False, msg="连接超时"),
                       dict(ok=True, available=False, current=backend.APP_VERSION, notes="test"),
                       dict(ok=True, available=True, tag="v9.0.1", size=None, notes="GitHub")])
        for name, fn in {
            "set_source": app.set_source, "set_satellite": app.set_satellite,
            "get_satellites": app.get_satellites, "set_layers": app.set_layers,
            "fetch_satellite": lambda: dict(ok=False, msg="offline fixture"),
            "city_weather": lambda: dict(ok=True, summary="晴  21°C", detail="湿度 40%", local="12:00"),
            "focus_alarm": lambda seconds: None,
            "init": app.get_initial_state, "save_settings": app.save_settings,
            "check_release": lambda: next(checks),
            "track_station": lambda: dict(ok=True, current=points[90], points=points,
                                           time="10:00", epoch="01-01 09:00"),
            "search_city": lambda q: [dict(name=q, lat=30.29, lon=120.16, region="浙江")]
        }.items():
            page.expose_function("test_"+name, fn)
        page.add_init_script("window.pywebview={api:new Proxy({}, {get: (_,k)=>window['test_'+k]})}")
        page.goto(Path("web/index.html").resolve().as_uri())
        page.wait_for_function("document.getElementById('app-version').textContent.startsWith('v')")
        page.click('.nav-item[data-source="satellite"]')
        page.click("#layers-open")
        page.click("#layer-demo")
        assert page.locator("#layer-list select").count() == 3
        page.click("#layer-apply")
        page.wait_for_selector("#layers-modal", state="hidden")
        assert app.satellite_layers[-1] == ["cloud_mask_cira_clavr-x", 50]
        page.click("#sat-trigger")
        page.click('#sat-menu [data-id="jpss"]')
        page.wait_for_function("document.getElementById('sat-trigger-label').textContent.includes('JPSS')")
        page.click("#layers-open")
        page.click("#layer-add")
        page.locator("#layer-list input[type=search]").last.fill("band_m01")
        page.locator("#layer-list select").last.select_option("band_m01")
        page.click("#layer-apply")
        page.wait_for_selector("#layers-modal", state="hidden")
        assert app.satellite_layers[-1] == ["band_m01", 50]
        page.click("#btn-settings")
        page.click('[data-scene="300,0,136"]')
        page.check("#stars")
        page.click('[data-pref="1"]')
        page.check("#city_enabled")
        page.fill("#city_name", "杭州")
        page.click("#city-find")
        page.wait_for_function("document.getElementById('city_lat').value==='30.29'")
        page.check("#weather_enabled")
        page.click('[data-pref="2"]')
        page.fill("#birthday", "2000-01-01")
        page.fill("#focus_minutes", "15")
        page.check("#hud_enabled")
        page.check("#life_enabled")
        page.select_option("#life_position", "tl")
        page.click('[data-pref="5"]')
        page.select_option("#scene_theme", "base")
        page.check("#moon")
        page.check("#twinkle")
        page.click('[data-pref="7"]')
        page.select_option("#layer-choice", "life")
        page.click("#layer-center")
        page.select_option("#layer-choice", "moon")
        stage = page.locator("#layer-stage")
        stage.scroll_into_view_if_needed()
        node = page.locator('[data-layer="moon"]').bounding_box()
        page.mouse.move(node["x"]+node["width"]/2,node["y"]+node["height"]/2)
        page.mouse.down()
        page.mouse.move(node["x"]+100,node["y"]+40,steps=5)
        page.mouse.up()
        assert int(page.input_value("#layer-x")) > 12
        page.click("#set-save")
        page.wait_for_selector("#settings-modal", state="hidden")
        assert app.config["desktop_y"] == 136 and app.config["stars"]
        assert app.config["hud_enabled"] and app.config["weather_enabled"]
        assert app.config["life_position"] == "tl" and app.config["scene_theme"] == "base"
        assert app.config["moon"] and app.config["twinkle"]
        assert app.config["layer_positions"]["life"] == [50,50,100]
        assert app.config["layer_positions"]["moon"][0] > 12
        page.click("#btn-settings")
        page.click('[data-pref="7"]')
        assert int(page.input_value("#layer-x")) == app.config["layer_positions"]["moon"][0]
        page.keyboard.press("Escape")
        page.click("#focus-quick")
        assert "暂停" in page.inner_text("#focus-quick")
        page.click("#focus-quick")
        page.click("#mission-open")
        page.click("#reset-focus")
        page.wait_for_function("document.getElementById('weather-now').textContent.includes('21°C')")
        assert "天" in page.inner_text("#earth-days")
        assert page.inner_text("#clock") == "15:00"
        page.click("#start-focus")
        assert page.inner_text("#start-focus") == "暂停"
        page.click("#start-focus")
        assert page.inner_text("#start-focus") == "继续"
        page.click("#reset-focus")
        page.click("#skip-focus")
        assert page.inner_text("#clock") == "05:00"
        page.keyboard.press("Escape")
        page.click("#release-open")
        page.get_by_text("连接超时", exact=True).wait_for()
        page.click("#release-retry")
        page.get_by_text("当前已是最新版本", exact=False).wait_for()
        page.click("#release-retry")
        page.get_by_text("发现 v9.0.1", exact=True).wait_for()
        assert page.is_visible("#release-install")
        page.keyboard.press("Escape")
        page.click("#station-open")
        page.wait_for_function("document.getElementById('station-message').textContent.includes('400 km')")
        assert page.evaluate("window.landShapes.length > 50")
        assert not errors, errors
        browser.close()


if __name__ == "__main__":
    run()
