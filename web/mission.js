const Mission = (() => {
  const el = id => document.getElementById(id);
  const put = (id, value) => el(id).textContent = value;
  const pad = n => String(n).padStart(2, '0');
  const visible = () => el('mission-modal').classList.contains('show');
  const choices = ['life_position','hud_position','scene_theme','hud_color'];
  for (const id of ['life_position','hud_position']) {
    ['左上','中上','右上','左中','居中','右中','左下','中下','右下'].forEach((label,i)=>{
      el(id).add(new Option(label,'tmb'[Math.floor(i/3)]+'lcr'[i%3]));
    });
  }
  const flags = ['life_enabled','moon','halo','meteors','twinkle','show_frame','show_location','show_utc','show_stamp','weather_enabled','hud_enabled','focus_sound'];
  let cfg = {}, end = 0, left = 1500, rest = false, rounds = 0, paused = false;
  let weatherRequest = 0;
  const duration = () => 60 * (rest ? cfg.rest_minutes : cfg.focus_minutes);
  const alarm = () => window.pywebview?.api?.focus_alarm?.(
    end && cfg.focus_sound ? Math.max(0, (end-Date.now())/1000) : 0);
  function reset() {
    end = 0;
    paused = false;
    left = duration();
    alarm();
    tick();
  }
  function tick() {
    if (end) {
      left = Math.max(0, Math.ceil((end-Date.now())/1000));
      if (!left) {
        end = 0;
        if (!rest) rounds++;
        rest = !rest;
        left = duration();
      }
    }
    const mode = rest ? '休息' : '专注';
    const time = pad(Math.floor(left/60))+':'+pad(left%60);
    put('mission-mini', end ? time : paused ? '已暂停' : rest ? '待休息' : rounds ? '待专注' : '');
    put('focus-quick','◷　番茄钟 · '+(end ? '暂停' : paused ? '继续' : '开始')+mode);
    if (!visible()) return;
    put('clock', time);
    put('phase', '04　/　星际番茄钟　·　'+mode+'　·　本次已完成 '+rounds+' 轮');
    put('start-focus', end ? '暂停' : paused ? '继续' : '开始'+mode);
    el('elapsed').value = 1-left/duration();
    const now = new Date();
    put('utc', now.toISOString().slice(11,19)+' UTC');
    put('tele-sat', [el('sat-info-name'),el('sat-info-color')].map(x=>x.textContent).join('　·　'));
    put('tele-meta', [el('sat-meta'),el('sat-res')].map(x=>x.textContent).filter(Boolean).join('　') || '等待卫星影像');
    const seconds = Math.floor((now-new Date(cfg.birthday+'T00:00:00'))/1000);
    put('earth-days', cfg.birthday ? Math.floor(seconds/86400).toLocaleString()+' 天' : '尚未设置');
    put('earth-time', cfg.birthday ? [Math.floor(seconds/3600)%24, Math.floor(seconds/60)%60, seconds%60].map(pad).join(':') : '请在计时设置中选择出生日期');
  }
  async function weather() {
    const request = ++weatherRequest;
    put('weather-city','03　/　'+(cfg.weather_enabled ? cfg.city_name : '城市天气'));
    put('weather-info','');
    put('weather-time','');
    put('weather-now',cfg.weather_enabled ? '正在查询…' : '未开启');
    if (!cfg.weather_enabled) return;
    let data;
    try { data = await window.pywebview.api.city_weather(); } catch {}
    if (request !== weatherRequest) return;
    put('weather-now', data?.ok ? data.summary : '天气暂不可用');
    put('weather-info',data?.ok ? data.detail : '请检查网络或稍后重新打开');
    put('weather-time',data?.ok ? data.local+' 当地 · Open-Meteo' : '');
  }
  function tab(index) {
    document.querySelectorAll('.pref').forEach((section,i)=>section.hidden = i!==index);
    document.querySelectorAll('[data-pref]').forEach((button,i)=>button.setAttribute('aria-pressed',String(i===index)));
    document.querySelector('#settings-modal .modal-body').scrollTop = 0;
    if (index===7) Positions.preview();
  }
  document.querySelectorAll('[data-pref]').forEach((button,i)=>button.onclick=()=>tab(i));
  el('weather_enabled').onchange = () => {
    el('city-fields').hidden = !el('weather_enabled').checked && !el('city_enabled').checked;
  };
  el('mission-open').onclick = () => {
    el('mission-modal').classList.add('show');
    tick();
    weather();
  };
  for (const [name,index] of [['weather',1],['focus',2]]) {
    el('configure-'+name).onclick = () => {
      el('mission-modal').classList.remove('show');
      el('btn-settings').click();
      tab(index);
    };
  }
  el('start-focus').onclick = () => {
    tick();
    paused = !!end;
    end = paused ? 0 : Date.now()+left*1000;
    alarm();
    tick();
  };
  el('focus-quick').onclick = () => el('start-focus').click();
  el('reset-focus').onclick = reset;
  el('skip-focus').onclick = () => { rest = !rest; reset(); };
  setInterval(()=>{ if (visible() || end) tick(); }, 500);
  setInterval(()=>{ if (visible()) weather(); }, 600000);
  return {
    render(settings) {
      const next = {focus_minutes:25, rest_minutes:5, birthday:'', focus_sound:true, ...settings};
      const changed = next.focus_minutes!==cfg.focus_minutes || next.rest_minutes!==cfg.rest_minutes;
      const soundChanged = next.focus_sound!==cfg.focus_sound;
      cfg = next;
      Positions.load(cfg.layer_positions);
      for (const key of flags) el(key).checked = !!cfg[key];
      for (const key of [...choices,'hud_scale','birthday','focus_minutes','rest_minutes']) el(key).value = cfg[key];
      if (changed) { rest = false; reset(); }
      else if (soundChanged && end) alarm();
    },
    values() {
      const values = {layer_positions:Positions.values(),hud_scale:Number(el('hud_scale').value), birthday:el('birthday').value};
      for (const key of choices) values[key] = el(key).value;
      for (const key of flags) values[key] = el(key).checked;
      for (const key of ['focus_minutes','rest_minutes']) values[key] = Number(el(key).value);
      return values;
    }
  };
})();
