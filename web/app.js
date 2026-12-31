/* ============================================================
   LivingEarth — 前端逻辑 (Web 视图)
   通过 window.pywebview.api 与 Python 后端通信
   ============================================================ */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  // 注意: 页面加载时 window.pywebview 尚未注入 (before_load 在 app.js 之后触发),
  // 因此绝不能在这里缓存 api 引用, 必须在调用时动态获取。
  function api() {
    return window.pywebview ? window.pywebview.api : null;
  }

  const ACCENTS = {
    apod: ["#7C5CFC", "rgba(124,92,252,0.25)"],
    satellite: ["#00B4D8", "rgba(0,180,216,0.25)"],
    sdo: ["#FF8C00", "rgba(255,140,0,0.25)"],
    timelapse: ["#22C55E", "rgba(34,197,94,0.25)"],
  };

  let state = { source: "apod", tl: null };

  // ----------------------------------------------------------
  // 渲染
  // ----------------------------------------------------------
  function setAccent(src) {
    const [a, g] = ACCENTS[src] || ACCENTS.apod;
    document.documentElement.style.setProperty("--seg-accent", a);
    document.documentElement.style.setProperty("--seg-glow", g);
  }

  function setPreview(source, d) {
    const img = $(source + "-img");
    const ph = $(source + "-placeholder");
    if (d && d.image) {
      img.src = d.image;
      img.classList.add("show");
      ph.classList.remove("show");
    } else {
      img.classList.remove("show");
      ph.classList.add("show");
    }
  }

  function setOverlay(source, d) {
    const ov = $(source + "-overlay");
    if (d && (d.image || !d.placeholder)) {
      $(source + "-title").textContent = d.title || "";
      $(source + "-meta").textContent = d.info || d.meta || "";
      ov.classList.add("show");
    } else {
      ov.classList.remove("show");
    }
  }

  function renderApod(d) {
    if (!d) return;
    setPreview("apod", d);
    setOverlay("apod", d);
    $("apod-res").textContent = d.has_image ? (d.date || "") : "";
    $("apod-page").textContent = (d.idx || 0) + " / " + (d.total || 0);
    if (d.placeholder) {
      $("apod-title").textContent = "";
      $("apod-meta").textContent = "";
    }
  }

  function renderCategories(cats) {
    const list = $("apod-cat-list");
    list.innerHTML = "";
    cats.forEach((c) => {
      const item = document.createElement("div");
      item.className = "cat-item" + (c.selected ? " active" : "");
      item.dataset.key = c.key;
      item.innerHTML =
        '<span class="cat-name">' + c.name + "</span>" +
        '<span class="cat-count">' + c.count + "</span>";
      item.onclick = () => onCatClick(c.key);
      list.appendChild(item);
    });
  }

  function renderSatellites(list, info) {
    const menu = $("sat-menu");
    menu.innerHTML = "";
    list.forEach((s) => {
      const opt = document.createElement("div");
      opt.className = "dropdown-option" + (s.selected ? " active" : "");
      opt.dataset.id = s.id;
      opt.innerHTML =
        '<span class="dd-dot" style="background:' + s.color + '"></span>' +
        "<span>" + s.name + "</span>";
      opt.onclick = () => onSatSelect(s.id);
      menu.appendChild(opt);
    });
    if (info) {
      state.satInfo = info;
      $("sources-mode").textContent = info.provider;
      $("sat-trigger-label").textContent = info.name;
      $("sat-info-name").textContent = info.name;
      $("sat-info-agency").textContent = info.agency;
      $("sat-info-region").textContent = info.region;
      $("sat-info-color").textContent = info.color_label;
      $("sat-info-color").title = info.color_label;
      $("sat-cadence").textContent = info.cadence;
      $("layer-count").textContent = info.layers?.length ? info.layers.length + " 层 ›" : "Overlay ＋";
      syncSeg("sat-color-seg", info.layers?.length ? "" : info.color);
      $("sat-pixels").textContent = info.pixels + " × " + info.pixels;
    }
  }

  function renderSdoBands(list) {
    const bl = $("sdo-band-list");
    bl.innerHTML = "";
    list.forEach((b) => {
      const item = document.createElement("div");
      item.className = "band-item" + (b.selected ? " active" : "");
      item.dataset.key = b.key;
      item.innerHTML =
        '<span class="band-wavelength">' + (b.wavelength || b.key) + "</span>" +
        "<span>" + b.name + "</span>";
      item.onclick = () => onBandClick(b.key);
      bl.appendChild(item);
    });
  }

  function renderStatus(st) {
    if (!st) return;
    const el = $("st-mode");
    el.textContent = st.status_text || "";
    el.classList.remove("ok", "error");
    $("st-clock").textContent = st.scheduler_running ? "调度器运行中" : "调度器已停止";
    $("st-dot").style.opacity = st.scheduler_running ? "1" : "0.3";
    $("st-cache").textContent = "缓存: " + st.cache_count + " 张";
    $("st-disk").textContent = "磁盘占用: " + st.disk_mb + " MB";
  }

  function setStatus(text, ok) {
    const el = $("st-mode");
    el.textContent = text;
    el.classList.remove("ok", "error");
    if (ok === true) el.classList.add("ok");
    else if (ok === false) el.classList.add("error");
  }

  function setAutoUI(source, on) {
    const btn = $(source + "-auto");
    const dot = $(source + "-dot");
    btn.textContent = "自动刷新: " + (on ? "开" : "关");
    btn.classList.toggle("off", !on);
    if (on) dot.classList.add("on");
    else dot.classList.remove("on");
  }

  function renderAll(st) {
    $("app-version").textContent = "v" + st.version;
    state.source = st.source;
    setAccent(st.source);
    renderCategories(st.categories);
    renderApod(st.apod);
    renderSatellites(st.satellites, st.sat_info);
    renderSdoBands(st.sdo_bands);
    renderStatus(st.status);
    setAutoUI("sat", st.sat_auto);
    setAutoUI("sdo", st.sdo_auto);
    // 时间流逝
    state.tlSats = st.satellites || [];
    renderTimelapse(st.timelapse);
    // 同步分段控件高亮

    syncSeg("sat-size-seg", String(st.sat_info && st.sat_info.size));
    state.screen = st.screen_size;
    if (st.settings) renderSettings(st.settings);
  }

  function renderSettings(settings) {
    state.settings = settings;
    Mission.render(settings);
    for (const id of ["stars","tiangong","city_enabled"]) $(id).checked = !!settings[id];
    for (const id of ["city_name","city_lat","city_lon"]) $(id).value = settings[id] ?? "";
    $("city-fields").hidden = !settings.city_enabled && !settings.weather_enabled;
    $("city-list").hidden = true;
    $("wp-preview").classList.toggle("star-sample", !!settings.stars);
    syncSeg("set-style-seg", settings.wallpaper_style);
    $("set-apikey").value = settings.api_key || "";
    setSwitch("set-auto-update", settings.auto_update);
    setSwitch("set-hd", settings.hd);
    $("set-jma-product").value = settings.jma_product || "trm";
    setSwitch("set-jma", !!settings.jma_quicklook);
    setSwitch("set-gk2a-backup", settings.gk2a_backup !== false);
    setSwitch("set-auto-start", settings.auto_start);
    setSwitch("set-watermark", settings.watermark);
    // 壁纸位置与大小
    state.relative = !!settings.desktop_layout_v2;
    state.legacy = !state.relative && [settings.wallpaper_pos_x, settings.wallpaper_pos_y,
      settings.wallpaper_scale].some(v => v != null && v !== 50);
    $("set-pos-x").value = settings.desktop_x ?? 0;
    $("set-pos-y").value = settings.desktop_y ?? 0;
    $("set-scale").value = settings.desktop_zoom ?? 100;
    updateWpPreview();
    $("wm-size").value = settings.watermark_size ?? 65;
    $("wm-x").value = settings.watermark_x ?? 100;
    $("wm-y").value = settings.watermark_y ?? 0;
    updateWatermarkPreview();
  }

  function updateWatermarkPreview() {
    $("wm-settings").hidden = $("set-watermark").dataset.on !== "true";
    const [size, x, y] = ["wm-size", "wm-x", "wm-y"].map(id => {
      $(id + "-val").textContent = $(id).value + "%";
      return Number($(id).value);
    });
    const badge = $("wm-badge");
    badge.style.fontSize = (size * .12) + "px";
    badge.style.left = x + "%";
    badge.style.top = y + "%";
    badge.style.transform = "translate(-" + x + "%, -" + y + "%)";
    document.querySelectorAll(".wm-anchors button").forEach(button => {
      const selected = Number(button.dataset.x) === x && Number(button.dataset.y) === y;
      button.setAttribute("aria-pressed", String(selected));
    });
  }

  function bindWatermarkControls() {
    const move = (x, y) => {
      $("wm-x").value = x;
      $("wm-y").value = y;
      updateWatermarkPreview();
    };
    ["wm-size", "wm-x", "wm-y"].forEach(id => { $(id).oninput = updateWatermarkPreview; });
    $("wm-reset").onclick = () => {
      $("wm-size").value = 65;
      move(100, 0);
    };
    document.querySelectorAll(".wm-anchors button").forEach(button => {
      button.onclick = () => move(button.dataset.x, button.dataset.y);
    });
    const area = $("wm-area");
    let dx, dy;
    const drag = e => {
      if (!area.hasPointerCapture(e.pointerId)) return;
      const rect = area.getBoundingClientRect();
      const badge = $("wm-badge").getBoundingClientRect();
      const percent = (d, span) => Math.round(100 * d / Math.max(1, span));
      move(percent(e.clientX - rect.left - dx, rect.width - badge.width),
           percent(e.clientY - rect.top - dy, rect.height - badge.height));
    };
    area.onpointerdown = e => {
      if (!e.isPrimary || e.button !== 0) return;
      const badge = $("wm-badge").getBoundingClientRect();
      const inside = $("wm-badge").contains(e.target);
      dx = inside ? e.clientX - badge.left : badge.width / 2;
      dy = inside ? e.clientY - badge.top : badge.height / 2;
      area.setPointerCapture(e.pointerId);
      drag(e);
    };
    area.onpointermove = drag;
  }

  function syncSeg(id, val) {
    const seg = $(id);
    if (!seg) return;
    seg.querySelectorAll(".seg-item").forEach((it) => {
      it.classList.toggle("active", it.dataset.val === String(val));
    });
  }

  function setSwitch(id, on) {
    const sw = $(id);
    if (sw) sw.dataset.on = on ? "true" : "false";
  }

  // 更新壁纸位置预览框（实时反映滑块值）
  function updateWpPreview() {
    const box = $("wp-preview"), img = $("wp-preview-img");
    const mode = activeVal("set-style-seg") || "fill";
    const fixed = mode === "center" || mode === "tile";
    $("layout-controls").hidden = fixed;
    $("wp-center").disabled = fixed;
    box.style.cursor = fixed ? "default" : "grab";
    const [w, h] = state.screen || [1920, 1080];
    box.style.aspectRatio = w + " / " + h;
    const key = {satellite:"sat", timelapse:"tl-frame"}[state.source] || state.source;
    const source = $(key + "-img");
    const ready = source && source.naturalWidth && source.naturalHeight;
    const ratio = ready ? source.naturalWidth / source.naturalHeight : 1;
    const [x, y, zoom] = ["set-pos-x", "set-pos-y", "set-scale"].map(id => {
      const value = Number($(id).value);
      $(id + "-val").textContent = value + "%";
      return value;
    });
    const factor = (mode === "fit" ? Math.min : Math.max)(w / ratio, h);
    img.style.width = (mode === "stretch" ? zoom : zoom * factor * ratio / w) + "%";
    img.style.height = (mode === "stretch" ? zoom : zoom * factor / h) + "%";
    img.style.left = (50 + x) + "%";
    img.style.top = (50 + y) + "%";
    img.classList.toggle("sample", !ready);
    img.style.backgroundImage = ready ? 'url("' + source.src + '")' : "";
    box.hidden = fixed || state.legacy;
    $("layout-note").textContent = state.legacy
      ? "正在保留旧版位置。点击重置或调整布局即可使用新版预览。"
      : fixed ? "原图居中和平铺使用固定布局。选「适应」「填充」或「拉伸」可自由调整。"
      : (ready ? "当前图片" : "示意图") + " · 拖动画面移动，滚轮缩放。适应显示全图，填充铺满屏幕。";
  }

  function changeLayout() {
    state.relative = true;
    state.legacy = false;
    updateWpPreview();
  }

  function bindLayout() {
    const box = $("wp-preview");
    let drag;
    $("wp-center").onclick = () => {
      $("set-pos-x").value = $("set-pos-y").value = 0;
      changeLayout();
    };
    document.querySelectorAll("[data-scene]").forEach(button => button.onclick = () => {
      syncSeg("set-style-seg", "fit");
      const [zoom,x,y] = button.dataset.scene.split(",");
      $("set-scale").value = zoom;
      $("set-pos-x").value = x;
      $("set-pos-y").value = y;
      changeLayout();
    });
    $("wp-reset").onclick = () => {
      syncSeg("set-style-seg", "fit");
      $("set-scale").value = 100;
      $("wp-center").onclick();
    };
    box.onpointerdown = e => {
      if (!e.isPrimary || e.button !== 0) return;
      box.setPointerCapture(e.pointerId);
      drag = [e.clientX, e.clientY, Number($("set-pos-x").value), Number($("set-pos-y").value)];
    };
    box.onpointermove = e => {
      if (!drag || !box.hasPointerCapture(e.pointerId)) return;
      const [x,y,px,py] = drag;
      $("set-pos-x").value = Math.round(px + 100 * (e.clientX - x) / box.clientWidth);
      $("set-pos-y").value = Math.round(py + 100 * (e.clientY - y) / box.clientHeight);
      changeLayout();
    };
    box.addEventListener("wheel", e => {
      if (!e.deltaY || e.ctrlKey) return;
      e.preventDefault();
      $("set-scale").value = Number($("set-scale").value) - Math.sign(e.deltaY) * 5;
      changeLayout();
    }, {passive:false});
  }

  // ----------------------------------------------------------
  // 时间流逝
  // ----------------------------------------------------------
  function tlInitState() {
    if (!state.tl) {
      state.tl = {
        sat: null, date: null, frames: [], idx: 0,
        playing: false, timer: null, thumbCache: {}, _obs: null,
        taskId: null, taskTimer: null,
      };
    }
    return state.tl;
  }

  async function renderTimelapse(ov) {
    const tl = tlInitState();
    if (!ov) return;
    renderArchiveList(ov.archive_sats || []);
    renderTlSatMenu((ov.sats || []).some(s => s.id === "goes-16" && s.frames));
    $("tl-stat-frames").textContent = (ov.total_frames || 0) + " 帧";
    $("tl-stat-mb").textContent = (ov.total_mb || 0) + " MB";
    if (ov.cache_path) {
      const cp = $("tl-cache-path");
      cp.textContent = ov.cache_path;
      cp.title = ov.cache_path;
    }
    updateLiveUI(ov.live);
    const sats = ov.sats || [];
    let preferred = tl.sat;
    if (!preferred || !sats.some((s) => s.id === preferred)) {
      // 优先选择总帧数最多的归档卫星，保证首次点击「开始动态壁纸」就能看到动态效果
      let bestSat = null, bestFrames = -1;
      for (const s of sats) {
        if (s.archived && s.frames > bestFrames) {
          bestFrames = s.frames;
          bestSat = s.id;
        }
      }
      preferred = bestSat || (ov.archive_sats || [])[0] || (sats.length ? sats[0].id : null);
      tl.sat = preferred;
    }
    if (!preferred) {
      $("tl-day-list").innerHTML = '<div class="tl-empty">勾选「归档卫星」并获取影像后<br>这里将按天累积存档</div>';
      return;
    }
    $("tl-sat-label").textContent = satName(preferred);
    await refreshTlDays(preferred, tl.date);
  }

  function satName(id) {
    const s = (state.tlSats || []).find((x) => x.id === id);
    return s ? s.name : id;
  }

  function renderArchiveList(archived) {
    const list = $("tl-archive-list");
    list.innerHTML = "";
    (state.tlSats || []).forEach((s) => {
      const on = archived.includes(s.id);
      const item = document.createElement("div");
      item.className = "tl-archive-item" + (on ? " active" : "");
      item.dataset.id = s.id;
      item.innerHTML =
        '<span class="tl-archive-check">&#10003;</span>' +
        '<span class="tl-archive-name">' + s.name + "</span>";
      item.onclick = () => onArchiveToggle(s.id, item);
      list.appendChild(item);
    });
    if (!(state.tlSats || []).length) {
      list.innerHTML = '<div class="tl-empty">暂无卫星数据</div>';
    }
  }

  async function onArchiveToggle(id, item) {
    const on = !item.classList.contains("active");
    const r = await api().set_archive_sat(id, on);
    if (r && r.ok) {
      item.classList.toggle("active", on);
      const tl = tlInitState();
      if (on && !tl.sat) {
        tl.sat = id;
        $("tl-sat-label").textContent = satName(id);
        await refreshTlDays(id, null);
      }
    }
  }

  function renderTlSatMenu(hasLegacy) {
    const menu = $("tl-sat-menu");
    menu.innerHTML = "";
    const choices = [...(state.tlSats || [])];
    if (hasLegacy) choices.push({id: "goes-16", name: "GOES-16（历史）", color: "#8ba5be"});
    choices.forEach((s) => {
      const opt = document.createElement("div");
      opt.className = "dropdown-option";
      opt.dataset.id = s.id;
      opt.innerHTML =
        '<span class="dd-dot" style="background:' + s.color + '"></span>' +
        "<span>" + s.name + "</span>";
      opt.onclick = () => onTlSatSelect(s.id);
      menu.appendChild(opt);
    });
  }

  async function onTlSatSelect(id) {
    const tl = tlInitState();
    tl.sat = id;
    $("tl-sat-label").textContent = satName(id);
    $("tl-sat-dropdown").classList.remove("open");
    tlStopPreview();
    await refreshTlDays(id, null);
  }

  async function refreshTlDays(sat, keepDate) {
    const tl = tlInitState();
    const list = $("tl-day-list");
    list.innerHTML = '<div class="tl-empty">加载日期…</div>';
    try {
      const d = await api().get_timelapse_days(sat);
      if (tl.sat !== sat) return;
      const days = (d.days || []).reverse(); // 最新在前
      if (!days.length) {
        tl.frames = [];
        tl.date = null;
        list.innerHTML = '<div class="tl-empty">暂无归档<br>勾选归档卫星后自动累积<br>或使用「历史回填」补数据</div>';
        $("tl-thumb-strip").innerHTML = "";
        clearTlPreview();
        return;
      }
      list.innerHTML = "";
      let selected;
      if (keepDate && days.some((dd) => dd.date === keepDate)) {
        selected = keepDate;
      } else {
        // 默认选择帧数最多的日期，确保动态壁纸效果最明显
        let bestDay = days[0];
        for (let i = 1; i < days.length; i++) {
          if (days[i].frames > bestDay.frames) bestDay = days[i];
        }
        selected = bestDay.date;
      }
      days.forEach((dd) => {
        const item = document.createElement("div");
        item.className = "tl-day-item";
        item.dataset.date = dd.date;
        item.innerHTML =
          dd.date +
          '<span class="tl-day-meta">' + dd.frames + " 帧 · " + dd.size_mb + " MB</span>";
        item.onclick = () => onTlDaySelect(sat, dd.date);
        item.classList.toggle("active", dd.date === selected);
        list.appendChild(item);
      });
      tl.date = selected;
      await loadFrames(sat, selected);
    } catch (e) {
      list.innerHTML = '<div class="tl-empty">日期加载失败</div>';
    }
  }

  async function onTlDaySelect(sat, date) {
    const tl = tlInitState();
    tl.date = date;
    document.querySelectorAll("#tl-day-list .tl-day-item").forEach((it) =>
      it.classList.toggle("active", it.dataset.date === date)
    );
    tlStopPreview();
    await loadFrames(sat, date);
  }

  async function loadFrames(sat, date) {
    const tl = tlInitState();
    tlStopPreview();
    tl.thumbCache = {};
    showLoading("tl");
    try {
      const d = await api().get_timelapse_frames(sat, date);
      if (tl.sat !== sat || tl.date !== date) return;
      tl.frames = d.frames || [];
      tl.idx = 0;
      renderThumbStrip();
      if (tl.frames.length) {
        $("tl-play-ctl").classList.add("show");
        await showFrame(tl.frames[0].time);
        updatePlayInfo();
      } else {
        clearTlPreview();
      }
    } catch (e) {
      setStatus("帧序列加载失败", false);
    } finally {
      hideLoading("tl");
    }
  }

  function renderThumbStrip() {
    const tl = tlInitState();
    const strip = $("tl-thumb-strip");
    strip.innerHTML = "";
    if (!tl.frames.length) return;
    tl.frames.forEach((f, i) => {
      const img = document.createElement("img");
      img.className = "tl-thumb" + (i === tl.idx ? " active" : "");
      img.dataset.idx = i;
      img.dataset.time = f.time;
      img.title = fmtTime(f.time);
      img.onclick = () => onThumbClick(i);
      strip.appendChild(img);
    });
    if (tl._obs) tl._obs.disconnect();
    if (!tl._obs) {
      tl._obs = new IntersectionObserver((entries) => {
        entries.forEach((en) => {
          if (en.isIntersecting) loadThumb(en.target);
        });
      }, { root: $("tl-thumb-strip"), rootMargin: "200px" });
    }
    strip.querySelectorAll(".tl-thumb").forEach((el) => tl._obs.observe(el));
  }

  function loadThumb(img) {
    const tl = tlInitState();
    const t = img.dataset.time;
    if (img.src || tl.thumbCache[t]) return;
    tl.thumbCache[t] = true;
    api()
      .get_timelapse_frame_image(tl.sat, tl.date, t, true)
      .then((d) => {
        if (d && d.ok) img.src = d.image;
      })
      .catch(() => {});
  }

  // RAMMB time_code 是 UTC（卫星标称时刻），转本地时区显示
  function tcToLocal(tc) {
    tc = String(tc || "");
    if (tc.length < 14) return { date: "", time: tc };
    const y = +tc.slice(0, 4), mo = +tc.slice(4, 6) - 1, d = +tc.slice(6, 8);
    const h = +tc.slice(8, 10), mi = +tc.slice(10, 12), s = +tc.slice(12, 14);
    const dt = new Date(Date.UTC(y, mo, d, h, mi, s));
    const pad = (n) => String(n).padStart(2, "0");
    return {
      date: dt.getFullYear() + "-" + pad(dt.getMonth() + 1) + "-" + pad(dt.getDate()),
      time: pad(dt.getHours()) + ":" + pad(dt.getMinutes()),
    };
  }

  function fmtTime(tc) {
    return tcToLocal(tc).time;
  }

  async function showFrame(time) {
    const tl = tlInitState();
    const ticket = tl.ticket = (tl.ticket || 0) + 1;
    const d = await api().get_timelapse_frame_image(tl.sat, tl.date, time);
    if (ticket !== tl.ticket) return;
    if (!d || !d.ok) return;
    const loc = tcToLocal(time);
    $("tl-frame-img").src = d.image;
    $("tl-frame-img").classList.add("show");
    $("tl-placeholder").classList.remove("show");
    $("tl-overlay").classList.add("show");
    $("tl-title").textContent = satName(tl.sat);
    $("tl-meta").textContent = tl.date + "  " + loc.time + " (本地)";
    $("tl-res").textContent = loc.date + " " + loc.time + " · 本地拍摄时间";
    const cur = tl.frames.findIndex((f) => f.time === time);
    if (cur >= 0) {
      tl.idx = cur;
      document.querySelectorAll(".tl-thumb").forEach((el, i) =>
        el.classList.toggle("active", i === cur)
      );
    }
  }

  function tlPlay() {
    const tl = tlInitState();
    if (!tl.frames.length) return;
    tl.playing = true;
    $("tl-play-btn").innerHTML = "&#10074;&#10074; 暂停";
    tl.timer = setInterval(async () => {
      if (!tl.playing || tl.pending) return;
      const n = tl.frames.length;
      if (!n) return;
      tl.idx = (tl.idx + 1) % n;
      tl.pending = true;
      try {
        await showFrame(tl.frames[tl.idx].time);
        updatePlayInfo();
      } catch {
        tlStopPreview();
        setStatus("帧读取失败", false);
      } finally {
        tl.pending = false;
      }
    }, 250); // 预览 4fps（受帧 base64 传输限制）
  }

  function tlStopPreview() {
    const tl = tlInitState();
    tl.ticket = (tl.ticket || 0) + 1;
    tl.playing = false;
    if (tl.timer) {
      clearInterval(tl.timer);
      tl.timer = null;
    }
    const btn = $("tl-play-btn");
    if (btn) {
      btn.innerHTML = '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5v14l11-7z"/></svg>播放';
    }
  }

  function updatePlayInfo() {
    const tl = tlInitState();
    $("tl-play-info").textContent = (tl.idx + 1) + " / " + tl.frames.length;
  }

  function tlStep(delta) {
    const tl = tlInitState();
    if (!tl.frames.length) return;
    tlStopPreview();
    tl.idx = (tl.idx + delta + tl.frames.length) % tl.frames.length;
    document.querySelectorAll(".tl-thumb").forEach((el, j) =>
      el.classList.toggle("active", j === tl.idx)
    );
    showFrame(tl.frames[tl.idx].time);
    updatePlayInfo();
  }

  async function onThumbClick(i) {
    const tl = tlInitState();
    tlStopPreview();
    tl.idx = i;
    document.querySelectorAll(".tl-thumb").forEach((el, j) =>
      el.classList.toggle("active", j === i)
    );
    await showFrame(tl.frames[i].time);
    updatePlayInfo();
  }

  function clearTlPreview() {
    $("tl-frame-img").classList.remove("show");
    $("tl-placeholder").classList.add("show");
    $("tl-overlay").classList.remove("show");
    $("tl-play-ctl").classList.remove("show");
  }

  // ---- 动态壁纸 ----
  async function onLiveStart() {
    const tl = tlInitState();
    if (!tl.sat || !tl.date || !tl.frames.length) {
      setStatus("请选择有归档帧的日期", false);
      return;
    }
    const d = await api().start_live_wallpaper(tl.sat, tl.date || null);
    if (d && d.ok) {
      updateLiveUI(d.live);
      setStatus(d.tray.ok ? "动态壁纸已启动 · 单击系统托盘图标恢复窗口"
                          : "动态壁纸已启动 · " + d.tray.msg, d.tray.ok);
    } else {
      setStatus((d && d.msg) || "动态壁纸启动失败", false);
    }
  }

  async function onLiveStop() {
    const d = await api().stop_live_wallpaper();
    if (d && d.ok) updateLiveUI(d.live);
  }

  async function onLivePause() {
    const d = await api().toggle_live_pause();
    if (d && d.ok) updateLiveUI(d.live);
  }

  function updateLiveUI(live) {
    const running = live && live.running;
    $("tl-live-start").style.display = running ? "none" : "";
    $("tl-live-stop").style.display = running ? "" : "none";
    $("tl-live-pause").style.display = running ? "" : "none";
    $("tl-live-text").textContent = running
      ? satName(live.sat) + " · " + (live.date || "") + " · " + (live.frames || 0) + " 帧"
      : "未运行";
    $("tl-live-dot").classList.toggle("on", running);
    $("tl-stat-live").textContent = running ? "运行中" : "未运行";
    $("tl-live-pause").textContent = running && live.paused ? "恢复" : "暂停";
  }

  // ---- 回填 / 导出 / 删除 ----
  async function onBackfill() {
    const tl = tlInitState();
    if (!tl.sat) {
      setStatus("请先选择卫星", false);
      return;
    }
    const start = $("tl-backfill-start").value;
    const end = $("tl-backfill-end").value;
    if (!start || !end || start > end) {
      setStatus("请选择正确的回填日期范围", false);
      return;
    }
    const d = await api().submit_backfill(tl.sat, start, end);
    if (d && d.ok) {
      setStatus("回填任务已提交 · 断点续传，可随时重跑", true);
      startTaskPoll(d.task_id);
    } else {
      setStatus((d && d.msg) || "回填提交失败", false);
    }
  }

  async function onExport(fmt) {
    const tl = tlInitState();
    if (!tl.sat || !tl.date) {
      setStatus("请先选择卫星与日期", false);
      return;
    }
    // 先弹出系统保存对话框选择导出路径
    const ext = fmt === "mp4" ? "mp4" : "gif";
    const dlg = await api().choose_export_path(
      tl.sat + "_" + tl.date + "." + ext, fmt);
    if (!dlg) return;
    if (!dlg.ok) {
      if (!dlg.canceled) setStatus(dlg.msg || "导出取消", false);
      return;
    }
    const d = await api().submit_export(tl.sat, tl.date, tl.date, fmt, 10, 1, dlg.path);
    if (d && d.ok) {
      setStatus(fmt.toUpperCase() + " 导出任务已提交 · 保存至所选路径", true);
      startTaskPoll(d.task_id);
    } else {
      setStatus((d && d.msg) || "导出提交失败", false);
    }
  }

  async function onDeleteDay() {
    const tl = tlInitState();
    if (!tl.sat || !tl.date) {
      setStatus("请先选择日期", false);
      return;
    }
    if (!window.confirm("确认删除 " + tl.date + " 的全部 " + tl.frames.length + " 帧？此操作不可恢复。"))
      return;
    const d = await api().delete_timelapse_days(tl.sat, [tl.date]);
    if (d && d.ok) {
      setStatus("已删除 " + d.deleted + " 帧", true);
      const ov = await api().get_timelapse_overview();
      renderTimelapse(ov);
    }
  }

  // ---- 任务进度轮询 ----
  function startTaskPoll(tid) {
    const tl = tlInitState();
    if (tl.taskTimer) clearInterval(tl.taskTimer);
    tl.taskId = tid;
    $("tl-task-box").style.display = "";
    $("tl-task-fill").style.width = "0%";
    $("tl-task-msg").textContent = "提交中…";
    tl.taskTimer = setInterval(async () => {
      const p = await api().get_task_progress(tid);
      if (!p || !p.found) {
        stopTaskPoll("任务不存在");
        return;
      }
      $("tl-task-fill").style.width = (p.pct || 0) + "%";
      $("tl-task-msg").textContent = p.msg || p.status;
      if (p.running) return;
      const tl2 = tlInitState();
      const done = p.status === "done";
      const msg = p.msg || (done ? "任务完成" : "任务已结束");
      stopTaskPoll(msg);
      if (done) {
        setStatus("任务完成: " + msg, true);
        if (tl2.sat) refreshTlDays(tl2.sat, tl2.date);
      } else if (p.status === "canceled") {
        setStatus("任务已取消", true);
      } else if (p.status === "error") {
        setStatus("任务失败: " + (p.error || ""), false);
      }
    }, 1000);
  }

  function stopTaskPoll(msg) {
    const tl = tlInitState();
    if (tl.taskTimer) {
      clearInterval(tl.taskTimer);
      tl.taskTimer = null;
    }
    $("tl-task-box").style.display = "none";
    if (msg) $("tl-task-msg").textContent = msg;
  }

  async function onTaskCancel() {
    const tl = tlInitState();
    if (tl.taskId) await api().cancel_task(tl.taskId);
    setStatus("已请求取消任务", false);
  }

  // ----------------------------------------------------------
  // 面板切换
  // ----------------------------------------------------------
  function switchSource(source) {
    document.querySelectorAll(".nav-item").forEach((n) =>
      n.classList.toggle("active", n.dataset.source === source)
    );
    document.querySelectorAll(".panel").forEach((p) =>
      p.classList.toggle("active", p.dataset.source === source)
    );
    state.source = source;
    setAccent(source);
    if (api()) api().set_source(source).then((r) => {
      if (r && r.status) $("st-mode").textContent = r.status;
    });
  }

  // ----------------------------------------------------------
  // loading
  // ----------------------------------------------------------
  function showLoading(source) {
    const l = $(source + "-loading");
    if (l) l.classList.add("show");
  }
  function hideLoading(source) {
    const l = $(source + "-loading");
    if (l) l.classList.remove("show");
  }

  // ----------------------------------------------------------
  // 交互
  // ----------------------------------------------------------
  async function onCatClick(key) {
    const d = await api().select_category(key);
    renderApod(d);
    document.querySelectorAll("#apod-cat-list .cat-item").forEach((it) =>
      it.classList.toggle("active", it.dataset.key === key)
    );
  }

  let sourceRows = [], scanTimer, scanning = false, choosing = false;

  function drawSources() {
    const region = $("sources-region").value;
    const order = $("sources-order").value || "epoch";
    const rows = sourceRows.filter(r => !region || region === r.region);
    rows.sort((a,b) => Number(!!a.error) - Number(!!b.error) ||
      (order === "ms" ? a.ms - b.ms : b[order] - a[order]));
    const body = $("sources-rows");
    body.replaceChildren();
    for (const item of rows) {
      const tr = body.insertRow();
      const cell = value => {
        const td = tr.insertCell();
        td.textContent = value;
        return td;
      };
      const small = document.createElement("small");
      small.textContent = item.provider + " · " + item.region;
      cell(item.name).append(small);
      cell(item.label);
      cell(item.pixels + " px");
      cell(item.observed || "—");
      const age = Math.max(0, Math.floor((Date.now()/1000 - item.epoch)/60));
      const delay = cell(item.error || (item.epoch ? age + " 分钟" : "待检测"));
      delay.className = item.error ? "failed" : !item.epoch ? "" : age >= (item.region === "JPSS" ? 180 : 60) ? "late" : "fresh";
      cell(item.ms == null ? "—" : item.ms + " ms");
      const button = document.createElement("button");
      const active = state.satInfo.route === item.id;
      tr.classList.toggle("chosen", active);
      button.textContent = active ? "已锁定" : "锁定";
      button.disabled = active;
      button.onclick = () => chooseSource(item.id);
      cell("").append(button);
    }
  }

  async function checkSources() {
    if (scanning || !$("sources-modal").classList.contains("show")) return;
    clearTimeout(scanTimer);
    scanning = true;
    $("sources-refresh").disabled = true;
    const msg = $("sources-report");
    msg.textContent = "正在检测时间列表…";
    try {
      const result = await api().source_status();
      if (result.busy || result.size !== state.satInfo.size) {
        msg.textContent = "请重新检测";
        return;
      }
      sourceRows = result.rows;
      drawSources();
      msg.textContent = result.checked + " · " + sourceRows.filter(r => r.epoch).length +
        "/" + sourceRows.length + " 可查询";
    } catch (e) {
      msg.textContent = "检测失败，请重试";
    } finally {
      scanning = false;
      $("sources-refresh").disabled = false;
      if ($("sources-modal").classList.contains("show"))
        scanTimer = setTimeout(checkSources, 60000);
    }
  }

  async function chooseSource(id) {
    if (choosing) return;
    choosing = true;
    try {
      const info = await api().select_source(id);
      renderSatellites(await api().get_satellites(), info);
      syncSeg("sat-color-seg", info.color);
      setPreview("sat", null);
      setOverlay("sat", null);
      closeModal("sources-modal");
      $("sat-fetch").click();
    } catch (e) {
      $("sources-report").textContent = "切换失败，请重试";
    } finally {
      choosing = false;
    }
  }

  let editing, stack;
  function drawStack() {
    const holder = $("layer-list");
    holder.replaceChildren();
    const aliases = {geocolor:"地球色", cira_geocolor:"地球色", natural_color:"自然色",
      eumetsat_natural_color:"自然色", blowing_snow_rgb:"吹雪", "cloud_mask_cira_clavr-x":"云掩膜",
      day_night_band:"昼夜波段", near_constant_contrast:"近恒定对比度"};
    const entries = Object.entries(editing.products);
    stack.forEach((row,i) => {
      const panel = document.createElement("div");
      panel.className = "layer-line";
      panel.innerHTML = '<div class="layer-actions"><strong></strong><input type="search" class="text-input" placeholder="搜索名称、波段或产品代码"></div><select></select>';
      const title = i ? "叠加层 " + i : "底图";
      panel.querySelector("strong").textContent = title;
      const select = panel.querySelector("select"), search = panel.querySelector("input");
      select.setAttribute("aria-label",title);
      search.setAttribute("aria-label","搜索"+title);
      function fill() {
        const q = search.value.trim().toLowerCase();
        select.replaceChildren();
        let group;
        for (const [key,[name,category]] of entries) {
          const label = aliases[key] ? aliases[key]+" · "+name : name;
          if (q && !(label+" "+key+" "+category).toLowerCase().includes(q)) continue;
          if (!group || group.label !== category) {
            group = document.createElement("optgroup");
            group.label = category;
            select.append(group);
          }
          group.append(new Option(label, key));
        }
        select.value = row[0];
        if (select.selectedIndex < 0) {
          select.prepend(new Option(select.options.length ? "选择匹配产品" : "未找到匹配项",""));
          select.value = "";
        }
      }
      search.oninput = fill;
      select.onchange = () => { if (select.value) row[0] = select.value; };
      fill();
      if (i) {
        const controls = document.createElement("div");
        controls.className = "layer-actions";
        controls.innerHTML = '<span>不透明度</span><input type="range" min="0" max="100" class="range" aria-label="不透明度"><output></output><button class="btn btn-toggle">移除</button>';
        const range = controls.querySelector("input");
        range.value = row[1];
        range.oninput = () => {
          row[1] = Number(range.value);
          controls.querySelector("output").textContent = row[1]+"%";
        };
        range.oninput();
        controls.querySelector("button").onclick = () => { stack.splice(i,1); drawStack(); };
        panel.append(controls);
      }
      holder.append(panel);
    });
    $("layer-add").disabled = stack.length >= 3;
  }

  function bindLayers() {
    $("layers-open").onclick = () => {
      editing = state.satInfo;
      stack = editing.layers.length ? editing.layers.map(r=>r.slice()) : [[editing.base_product,100]];
      $("layer-context").textContent = editing.name+" · CIRA · "+Object.keys(editing.products).length+" 个产品";
      $("layer-demo").hidden = !["geocolor","blowing_snow_rgb","cloud_mask_cira_clavr-x"].every(k=>editing.products[k]);
      drawStack();
      openModal("layers-modal");
    };
    $("layer-add").onclick = () => {
      if (stack.length >= 3) return;
      const keys = Object.keys(editing.products);
      const key = ["blowing_snow_rgb","cloud_mask_cira_clavr-x",...keys].find(k=>keys.includes(k) && !stack.some(r=>r[0]===k));
      stack.push([key,50]);
      drawStack();
    };
    $("layer-demo").onclick = () => {
      stack = [["geocolor",100],["blowing_snow_rgb",50],["cloud_mask_cira_clavr-x",50]];
      drawStack();
    };
    async function apply(layers) {
      if (layers.length && Array.from(document.querySelectorAll("#layer-list select")).some(s=>!s.value)) {
        setStatus("请先选择匹配的图层产品",false);
        $("layer-context").textContent = "请先选择匹配的产品，或清空搜索框";
        return;
      }
      let info;
      try { info = await api().set_layers(editing.id,layers); }
      catch { $("layer-context").textContent = "无法应用，请重新选择卫星和产品"; return; }
      renderSatellites(await api().get_satellites(),info);
      closeModal("layers-modal");
      setPreview("sat",null);
      setOverlay("sat",null);
      await $("sat-fetch").onclick();
    }
    $("layer-clear").onclick = () => apply([]);
    $("layer-apply").onclick = () => apply(stack);
  }

  async function onSatSelect(id) {
    const info = await api().set_satellite(id);
    setPreview("sat", null);
    setOverlay("sat", null);
    renderSatellites(await api().get_satellites(), info);
    $("sat-dropdown").classList.remove("open");
  }

  async function onBandClick(key) {
    const info = await api().set_sdo_band(key);
    setPreview("sdo", null);
    setOverlay("sdo", null);
    document.querySelectorAll("#sdo-band-list .band-item").forEach((it) =>
      it.classList.toggle("active", it.dataset.key === key)
    );
    // 选中波段后自动获取
    showLoading("sdo");
    try {
      const d = await api().fetch_sdo();
      if (d.ok) {
        setPreview("sdo", d);
        setOverlay("sdo", { title: d.title, info: d.meta, image: d.image });
        setStatus(d.status, true);
      } else {
        setStatus(d.msg || "获取失败", false);
      }
    } catch (e) {
      setStatus("网络异常，请检查连接", false);
    } finally {
      hideLoading("sdo");
    }
  }

  // ----------------------------------------------------------
  // 事件绑定
  // ----------------------------------------------------------
  function bind() {
    // 导航
    document.querySelectorAll(".nav-item").forEach((n) =>
      (n.onclick = () => switchSource(n.dataset.source))
    );

    // 窗口控制
    async function minimizeToTray() {
      if (!api()) return;
      try {
        const result = await api().minimize();
        if (!result.ok) setStatus(result.msg, false);
      } catch {
        setStatus("无法收至系统托盘，请重试", false);
      }
    }
    $("btn-min").onclick = minimizeToTray;
    $("btn-max").onclick = () => api() && api().toggle_maximize();
    $("btn-close").onclick = () => openModal("close-modal");

    // 侧边栏
    $("btn-settings").onclick = () => {
      if (state.settings) renderSettings(state.settings);
      openModal("settings-modal");
    };
    $("btn-website").onclick = async () => {
      try {
        if ((await api().open_website()).ok) return;
      } catch {
        // 浏览器未关联或窗口桥接尚未就绪。
      }
      setStatus("无法打开默认浏览器，请访问 https://realearth.online/", false);
    };
    $("btn-help").onclick = () => openModal("help-modal");

    // APOD
    $("apod-prev").onclick = async () => renderApod(await api().prev_image());
    $("apod-next").onclick = async () => renderApod(await api().next_image());
    $("apod-set").onclick = () => doWallpaper("set_apod_wallpaper");
    $("apod-update").onclick = async () => {
      showLoading("apod");
      try {
        const d = await api().update_now();
        if (d.ok) {
          renderApod(d.apod);
          renderCategories(d.categories);
        } else {
          setStatus(d.msg || "更新失败", false);
        }
      } catch (e) {
        setStatus("网络异常，请检查连接", false);
      } finally {
        hideLoading("apod");
      }
    };
    $("btn-fetch-history").onclick = async () => {
      const days = window.prompt("获取最近多少天的 APOD 图片？(1-365)", "10");
      if (!days) return;
      const n = parseInt(days, 10) || 10;
      showLoading("apod");
      try {
        const d = await api().fetch_apod(n);
        if (d.ok) {
          renderApod(d.apod);
          renderCategories(d.categories);
          setStatus("已获取 " + d.count + " 张图片", true);
        } else {
          setStatus(d.msg || "获取失败", false);
        }
      } catch (e) {
        setStatus("网络异常，请检查连接", false);
      } finally {
        hideLoading("apod");
      }
    };

    bindLayers();
    $("sources-open").onclick = () => {
      const info = state.satInfo;
      sourceRows = info.catalog;
      $("src-hd").classList.toggle("selected", info.route === "asia-hd");
      $("src-balanced").classList.toggle("selected", info.route === "asia-balanced");
      $("src-fast").classList.toggle("selected", info.route === "asia-fast");
      $("sources-current").textContent = info.route.startsWith("asia-")
        ? info.provider + " · " + info.color_label + " · 按观测时间择新"
        : info.route === "auto"
        ? "自动择新 · " + info.name + " · 按设置比较兼容来源"
        : "已锁定 · " + info.provider + " · " + info.name + " · " + info.color_label;
      if (info.layers?.length) $("sources-current").textContent = "自定义图层 · 锁定其他来源将退出图层模式";
      $("sources-auto").disabled = info.route === "auto" && !info.layers?.length;
      openModal("sources-modal");
      drawSources();
      checkSources();
    };
    $("sources-refresh").onclick = checkSources;
    $("sources-order").onchange = $("sources-region").onchange = drawSources;
    $("src-hd").onclick = () => chooseSource("asia-hd");
    $("src-balanced").onclick = () => chooseSource("asia-balanced");
    $("src-fast").onclick = () => chooseSource("asia-fast");
    $("sources-auto").onclick = () => chooseSource("auto");

    // 卫星下拉
    $("sat-trigger").onclick = () =>
      $("sat-dropdown").classList.toggle("open");
    // 颜色/分辨率分段
    async function changeSatOption(request) {
      setPreview("sat", null);
      setOverlay("sat", null);
      const info = await request;
      renderSatellites(await api().get_satellites(), info);
    }
    bindSeg("sat-color-seg", (v) => changeSatOption(api().set_sat_color(v)));
    bindSeg("sat-size-seg", (v) => changeSatOption(api().set_sat_size(v)));
    $("sat-fetch").onclick = async () => {
      showLoading("sat");
      try {
        const d = await api().fetch_satellite();
        if (d.ok) {
          setPreview("sat", d);
          setOverlay("sat", { title: d.title, info: d.meta, image: d.image });
          setStatus(d.status, true);
        } else {
          setStatus(d.msg || "获取失败", false);
        }
      } catch (e) {
        setStatus("网络异常，请检查连接", false);
      } finally {
        hideLoading("sat");
      }
    };
    $("sat-set").onclick = () => doWallpaper("set_sat_wallpaper");
    $("sat-auto").onclick = async () => {
      const r = await api().toggle_sat_auto_refresh();
      setAutoUI("sat", r.on);
    };

    // SDO
    $("sdo-fetch").onclick = async () => {
      showLoading("sdo");
      try {
        const d = await api().fetch_sdo();
        if (d.ok) {
          setPreview("sdo", d);
          setOverlay("sdo", { title: d.title, info: d.meta, image: d.image });
          setStatus(d.status, true);
        } else {
          setStatus(d.msg || "获取失败", false);
        }
      } catch (e) {
        setStatus("网络异常，请检查连接", false);
      } finally {
        hideLoading("sdo");
      }
    };
    $("sdo-set").onclick = () => doWallpaper("set_sdo_wallpaper");
    $("sdo-auto").onclick = async () => {
      const r = await api().toggle_sdo_auto_refresh();
      setAutoUI("sdo", r.on);
    };

    // 时间流逝
    $("tl-sat-trigger").onclick = () =>
      $("tl-sat-dropdown").classList.toggle("open");
    $("tl-play-btn").onclick = () =>
      tlInitState().playing ? tlStopPreview() : tlPlay();
    $("tl-play-prev").onclick = () => tlStep(-1);
    $("tl-play-next").onclick = () => tlStep(1);
    $("tl-live-start").onclick = onLiveStart;
    $("tl-live-stop").onclick = onLiveStop;
    $("tl-live-pause").onclick = onLivePause;
    $("tl-backfill-btn").onclick = onBackfill;
    $("tl-export-gif").onclick = () => onExport("gif");
    $("tl-export-mp4").onclick = () => onExport("mp4");
    $("tl-delete-day").onclick = onDeleteDay;
    $("tl-open-cache").onclick = async () => {
      try {
        const r = await api().open_timelapse_cache();
        if (r && r.ok === false) setStatus(r.msg || "打开缓存目录失败", false);
      } catch (e) {
        setStatus("打开缓存目录失败: " + e, false);
      }
    };
    $("tl-open-export").onclick = async () => {
      try {
        const r = await api().open_timelapse_export();
        if (r && r.ok === false) setStatus(r.msg || "打开导出目录失败", false);
      } catch (e) {
        setStatus("打开导出目录失败: " + e, false);
      }
    };
    $("tl-task-cancel").onclick = onTaskCancel;
    // 回填日期默认值: 今天 与 前天
    {
      const today = new Date();
      const pad = (n) => String(n).padStart(2, "0");
      const fmt = (d) => d.getFullYear() + "-" + pad(d.getMonth() + 1) + "-" + pad(d.getDate());
      const ago = new Date(today);
      ago.setDate(today.getDate() - 2);
      $("tl-backfill-end").value = fmt(today);
      $("tl-backfill-start").value = fmt(ago);
    }

    // 设置
    bindSeg("set-style-seg", changeLayout);
    bindLayout();
    bindWatermarkControls();
    $("set-apply-earth").onclick = async () => {
      if (!await $("set-save").onclick()) return;
      if (state.source !== "satellite") switchSource("satellite");
      if (!$("sat-img").classList.contains("show")) await $("sat-fetch").onclick();
      if ($("sat-img").classList.contains("show")) await doWallpaper("set_sat_wallpaper");
    };
    $("set-save").onclick = async () => {
      const style = activeVal("set-style-seg") || "fill";
      const s = {
        stars: $("stars").checked, tiangong: $("tiangong").checked,
        ...Mission.values(),
        city_enabled: $("city_enabled").checked, city_name: $("city_name").value,
        city_lat: $("city_lat").value, city_lon: $("city_lon").value,
        api_key: $("set-apikey").value,
        wallpaper_style: style,
        desktop_layout_v2: state.relative,
        desktop_x: Number($("set-pos-x").value),
        desktop_y: Number($("set-pos-y").value),
        desktop_zoom: Number($("set-scale").value),
        auto_update: $("set-auto-update").dataset.on === "true",
        hd: $("set-hd").dataset.on === "true",
        jma_product: $("set-jma-product").value,
        jma_quicklook: $("set-jma").dataset.on === "true",
        gk2a_backup: $("set-gk2a-backup").dataset.on === "true",
        watermark: $("set-watermark").dataset.on === "true",
        watermark_size: Number($("wm-size").value),
        watermark_x: Number($("wm-x").value),
        watermark_y: Number($("wm-y").value),
        auto_start: $("set-auto-start").dataset.on === "true",
      };
      if (s.life_enabled && !s.birthday) {
        window.alert("请在「计时与 HUD」填写出生日期，或关闭壁纸生命计时。");
        return false;
      }
      const r = await api().save_settings(s);
      if (r.ok) {
        state.settings = { ...state.settings, ...s };
        Mission.render(state.settings);
        closeModal("settings-modal");
        return true;
      }
      else window.alert(r.msg || "设置保存失败");
    };
    // 设置开关
    ["set-auto-update", "set-gk2a-backup", "set-jma", "set-hd", "set-auto-start", "set-watermark"].forEach((id) => {
      $(id).onclick = () => {
        setSwitch(id, $(id).dataset.on !== "true");
        if (id === "set-watermark") updateWatermarkPreview();
      };
    });
    // 壁纸位置滑块实时预览
    ["set-pos-x", "set-pos-y", "set-scale"].forEach((id) => {
      $(id).oninput = changeLayout;
    });

    // 关闭对话框
    $("close-min").onclick = async () => {
      closeModal("close-modal");
      await minimizeToTray();
    };
    $("close-quit").onclick = async () => {
      closeModal("close-modal");
      if (api()) await api().quit_app();
    };

    // 模态框关闭 (X / 遮罩 / 取消按钮)
    document.querySelectorAll("[data-close]").forEach((b) => {
      b.onclick = () => b.closest(".modal-overlay").classList.remove("show");
    });
    document.querySelectorAll(".modal-overlay").forEach((ov) => {
      ov.onclick = (e) => {
        if (e.target === ov) ov.classList.remove("show");
      };
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape")
        document.querySelectorAll(".modal-overlay.show").forEach((m) =>
          m.classList.remove("show")
        );
    });

    // 关闭下拉 (点击外部)
    document.addEventListener("click", (e) => {
      if (!e.target.closest("#sat-dropdown"))
        $("sat-dropdown").classList.remove("open");
      if (!e.target.closest("#tl-sat-dropdown"))
        $("tl-sat-dropdown").classList.remove("open");
    });
  }

  function bindSeg(id, cb) {
    const seg = $(id);
    if (!seg) return;
    seg.querySelectorAll(".seg-item").forEach((it) => {
      it.onclick = () => {
        seg.querySelectorAll(".seg-item").forEach((x) =>
          x.classList.remove("active")
        );
        it.classList.add("active");
        if (cb) cb(it.dataset.val);
      };
    });
  }

  function activeVal(id) {
    const seg = $(id);
    if (!seg) return null;
    const a = seg.querySelector(".seg-item.active");
    return a ? a.dataset.val : null;
  }

  async function doWallpaper(method) {
    const r = await api()[method]();
    if (r && r.msg) setStatus(r.msg, r.ok);
  }

  function openModal(id) {
    $(id).classList.add("show");
  }
  function closeModal(id) {
    $(id).classList.remove("show");
  }

  // ----------------------------------------------------------
  // Python 反向推送回调 (由 evaluate_js 调用)
  // ----------------------------------------------------------
  window.updateCountdown = (source, text) => {
    const t = $(source + "-cd-time");
    if (t) t.textContent = text;
    const dot = $(source + "-dot");
    if (dot) dot.classList.add("on");
  };
  window.onSatRefreshing = (b) => {
    if (b) showLoading("sat");
    else hideLoading("sat");
  };
  window.onSatRefreshed = (d) => {
    if (!d) return;
    setPreview("sat", d);
    setOverlay("sat", { title: d.title, info: d.meta, image: d.image });
  };
  window.onSdoRefreshing = (b) => {
    if (b) showLoading("sdo");
    else hideLoading("sdo");
  };
  window.onSdoRefreshed = (d) => {
    if (!d) return;
    setPreview("sdo", d);
    setOverlay("sdo", { title: d.title, info: d.meta, image: d.image });
  };
  window.onStatus = (text, ok) => setStatus(text, ok);
  window.onAutoFetchDone = (count) => {
    if (api()) api().get_initial_state().then(renderAll);
  };
  window.onAutoFetchFail = () => {
    setStatus("⚠ NASA API 暂时不可用，请稍后手动获取", false);
  };

  // ----------------------------------------------------------
  // 启动
  // ----------------------------------------------------------
  function start() {
    bind();
    let initialized = false;
    function doInit() {
      if (initialized) return;
      if (!window.pywebview || !window.pywebview.api) {
        console.warn("pywebview api 不可用 (非桌面环境)");
        return;
      }
      initialized = true;
      return api().init()
        .then((st) => { renderAll(st); })
        .catch((e) => { setStatus('初始化失败: ' + (e.message || e), false); });
    }
    window.addEventListener('pywebviewready', doInit, { once: true });
    // 若事件已派发，立即补执行
    if (window.pywebview && window.pywebview.api && window.pywebview.api.init) {
      doInit();
    }
  }

  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", start);
  else start();
})();
