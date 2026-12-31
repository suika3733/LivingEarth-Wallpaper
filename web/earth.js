(() => {
  const get = id => document.getElementById(id);
  const api = () => window.pywebview.api;
  get("city_enabled").onchange = e => get("city-fields").hidden = !e.target.checked && !get("weather_enabled").checked;
  get("stars").onchange = e => get("wp-preview").classList.toggle("star-sample", e.target.checked);
  const list = get("city-list"), msg = get("city-msg");
  let results = [];
  get("city_name").oninput = () => {
    list.hidden = true;
    get("city_lat").value = get("city_lon").value = "";
    msg.textContent = "输入坐标，或将城市名发送到 Open-Meteo 查询。";
  };
  get("city-find").onclick = async () => {
    const q = get("city_name").value.trim();
    if (q.length < 2) { msg.textContent = "请至少输入两个字符"; return; }
    get("city-find").disabled = true;
    list.hidden = true;
    msg.textContent = "查询中…";
    try {
      results = await api().search_city(q);
      if (q !== get("city_name").value.trim()) return;
      if (!results.length) { msg.textContent = "查询失败或未找到城市，请手填坐标"; return; }
      list.replaceChildren(new Option("请选择匹配的城市", ""));
      results.forEach((r,i) => list.add(new Option(r.name+" · "+r.region, String(i))));
      list.hidden = false;
      msg.textContent = "坐标来自 Open-Meteo / GeoNames，可手动调整。";
      if (results.length === 1) { list.value = "0"; list.onchange(); }
    } finally { get("city-find").disabled = false; }
  };
  list.onchange = () => {
    const r = results[list.value];
    if (!r) return;
    get("city_name").value = r.name;
    get("city_lat").value = r.lat;
    get("city_lon").value = r.lon;
  };

  function drawMap(data) {
    const ctx = get("station-map").getContext("2d");
    ctx.fillStyle = "#071425";
    ctx.fillRect(0,0,1440,720);
    ctx.fillStyle = "#214561";
    for (const ring of window.landShapes) {
      ctx.beginPath();
      for (const [lon,lat] of ring) ctx.lineTo(720+4*lon,360-4*lat);
      ctx.closePath();
      ctx.fill();
    }
    ctx.strokeStyle = "#7199ba38";
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let x=0;x<=1440;x+=120) { ctx.moveTo(x,0); ctx.lineTo(x,720); }
    for (let y=0;y<=720;y+=120) { ctx.moveTo(0,y); ctx.lineTo(1440,y); }
    ctx.stroke();
    if (!data.ok) return;
    const xy = ([lat,lon]) => [720+4*lon,360-4*lat];
    ctx.lineWidth = 4;
    let prev;
    data.points.forEach((point,i) => {
      const p = xy(point);
      if (prev && (i<=90 || i%2)) {
        ctx.strokeStyle = i<=90 ? "#58dcff" : "#ffda82";
        let delta = p[0]-prev[0];
        const shift = Math.abs(delta)>720 ? Math.sign(delta)*1440 : 0;
        ctx.beginPath();
        ctx.moveTo(...prev); ctx.lineTo(p[0]-shift,p[1]);
        if (shift) { ctx.moveTo(prev[0]+shift,prev[1]); ctx.lineTo(...p); }
        ctx.stroke();
      }
      prev = p;
    });
    const [x,y] = xy(data.current);
    for (const [radius,color] of [[27,"#ffcc5740"],[14,"#041421"],[10,"#ffdc78"]]) {
      ctx.beginPath();ctx.arc(x,y,radius,0,Math.PI*2);ctx.fillStyle=color;ctx.fill();
    }
  }

  let busy = false, timer;
  async function refreshStation() {
    if (busy || !get("station-modal").classList.contains("show")) return;
    busy = true;
    clearTimeout(timer);
    try {
      const d = await api().track_station();
      drawMap(d);
      get("orbit-time").textContent = d.ok ? "本地时间 "+d.time+" · 轨道历元 "+d.epoch : "";
      if (!d.ok) { get("station-message").textContent = d.msg; return; }
      const [lat,lon,alt] = d.current;
      const coord = (v,a,b) => (v<0?b:a)+Math.abs(v).toFixed(2)+"°";
      get("station-message").textContent = coord(lat,"北纬","南纬")+"　"+coord(lon,"东经","西经")+"　高度 "+alt+" km";
    } catch {
      get("station-message").textContent = "暂时无法获取天宫轨迹";
      drawMap({ok:false});
    } finally {
      busy = false;
      timer = setTimeout(refreshStation,15000);
    }
  }
  get("station-open").onclick = () => {
    get("station-modal").classList.add("show");
    refreshStation();
  };

  const status = get("release-message"), notes = get("release-notes");
  const install = get("release-install"), bar = get("release-bar");
  let updating = false, tag;
  window.updateProgress = value => {
    if (value < 0) {
      bar.removeAttribute("value");
      status.textContent = "正在下载更新…";
      return;
    }
    bar.value = value;
    status.textContent = value<100 ? "正在下载 "+value+"%" : "正在校验并自检，请稍候…";
  };
  const retry = get("release-retry");
  retry.onclick = () => get("release-open").click();
  get("release-page").onclick = async () => {
    if (!(await api().open_releases()).ok) notes.textContent = "请在浏览器访问 github.com/suika3733/LivingEarth-Wallpaper/releases/latest";
  };
  get("release-open").onclick = async () => {
    get("release-modal").classList.add("show");
    if (updating) return;
    updating = true;
    retry.disabled = true;
    status.textContent = "正在检查正式版…";
    notes.textContent = "";
    install.hidden = bar.hidden = true;
    try {
      const result = await api().check_release();
      if (!result.ok) { status.textContent = result.msg; notes.textContent = "请重新检查，或打开正式版页面手动下载。"; return; }
      tag = result.tag;
      status.textContent = result.available ? "发现 "+tag+(result.size ? " · "+(result.size/1048576).toFixed(1)+" MB" : "") : "当前已是最新版本 v"+result.current;
      notes.textContent = result.notes;
      install.hidden = !result.available;
    } catch { status.textContent = "检查失败，请稍后重试"; }
    finally { updating = false; retry.disabled = false; }
  };
  install.onclick = async () => {
    if (updating || !window.confirm("安装 "+tag+" 后程序将退出并重启。请先完成导出并保存设置。")) return;
    updating = true;
    retry.disabled = true;
    install.hidden = true; bar.hidden = false;
    window.updateProgress(0);
    try {
      const result = await api().install_release(tag);
      if (!result.ok) throw new Error(result.msg);
    } catch (error) {
      status.textContent = error.message || "更新失败，请重试";
      bar.hidden = true; install.hidden = false;
    } finally { updating = false; retry.disabled = false; }
  };
})();
