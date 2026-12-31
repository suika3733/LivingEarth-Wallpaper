const Positions = (() => {
  const el = id => document.getElementById(id);
  const stage = el('layer-stage'), choice = el('layer-choice');
  const controls = ['x','y','size'].map(id=>el('layer-'+id));
  const defaults = {city:[54,42,100],station:[35,30,100],moon:[12,20,100]};
  const enable = {city:'city_enabled',station:'tiangong',moon:'moon',hud:'hud_enabled',life:'life_enabled'};
  const nodes = {};
  let points = {}, drag;
  const clamp = n => Math.min(100,Math.max(0,Math.round(n)));
  function point(key) {
    if (key==='wm') return ['x','y','size'].map(k=>Number(el('wm-'+k).value));
    if (points[key]) return points[key];
    if (defaults[key]) return defaults[key];
    const pos = el(key+'_position').value;
    return [50*'lcr'.indexOf(pos[1]),50*'tmb'.indexOf(pos[0]),Number(el('hud_scale').value)];
  }
  function enabled(key) {
    if (key==='wm') return el('set-watermark').dataset.on==='true';
    return el(enable[key]).checked || (key==='city' && el('weather_enabled').checked);
  }
  function draw() {
    const key=choice.value, active=point(key);
    const shared = key==='life'||key==='hud';
    controls[2].min=key==='wm'?40:shared?65:50;
    controls[2].max=key==='wm'||shared?150:180;
    controls.forEach((input,i)=>{
      input.value=active[i];
      el(input.id+'-out').textContent=active[i]+'%';
    });
    el('layer-mode').textContent=(points[key]||key==='wm'?'手动定位':'预设 / 自动位置')+
      (enabled(key)?'':' · 当前未开启')+(shared?' · 两个面板共用缩放':'');
    for (const [id,node] of Object.entries(nodes)) {
      const [x,y,z]=point(id);
      node.hidden=id!==key && !enabled(id);
      node.classList.toggle('moving',key===id);
      Object.assign(node.style,{left:x+'%',top:y+'%',transform:'translate(-'+x+'%,-'+y+'%)',fontSize:(10*z/100)+'px'});
      if(id==='moon') node.style.width=Math.min(stage.clientWidth,stage.clientHeight)*.125*z/100+'px';
    }
  }
  function update(x,y,z) {
    const key=choice.value;
    if(key==='wm') {
      ['x','y','size'].forEach((n,i)=>el('wm-'+n).value=[x,y,z][i]);
      el('wm-x').dispatchEvent(new Event('input'));
    } else {
      points[key]=[x,y,z];
      if(key==='life'||key==='hud') {
        el('hud_scale').value=z;
        for(const k of ['life','hud']) if(points[k]) points[k][2]=z;
      }
    }
    draw();
  }
  for(const opt of choice.options) {
    const node=document.createElement('span');
    node.dataset.layer=opt.value;
    node.textContent=opt.value==='moon'?'':opt.text;
    node.className='stage-item';
    nodes[opt.value]=node;
    stage.append(node);
  }
  for(const k of ['hud','life']) el(k+'_position').onchange=()=>delete points[k];
  el('hud_scale').oninput=()=>{
    for(const k of ['hud','life']) if(points[k]) points[k][2]=Number(el('hud_scale').value);
  };
  choice.onchange=draw;
  controls.forEach(input=>input.oninput=()=>update(...controls.map(c=>Number(c.value))));
  el('layer-center').onclick=()=>update(50,50,point(choice.value)[2]);
  el('layer-reset').onclick=()=>{
    if(choice.value==='wm') el('wm-reset').click();
    else delete points[choice.value];
    draw();
  };
  stage.onpointerdown=e=>{
    if(e.button!==0) return;
    const key=e.target.dataset.layer||choice.value;
    choice.value=key;
    draw();
    const rect=nodes[key].getBoundingClientRect(), box=stage.getBoundingClientRect();
    drag=[e.target.dataset.layer?e.clientX-rect.left:rect.width/2,
          e.target.dataset.layer?e.clientY-rect.top:rect.height/2,rect,box];
    stage.setPointerCapture(e.pointerId);
    if(!e.target.dataset.layer) stage.onpointermove(e);
  };
  stage.onpointermove=e=>{
    if(!drag||!stage.hasPointerCapture(e.pointerId)) return;
    const [dx,dy,r,b]=drag;
    update(clamp(100*(e.clientX-b.left-dx)/Math.max(1,b.width-r.width)),
           clamp(100*(e.clientY-b.top-dy)/Math.max(1,b.height-r.height)),point(choice.value)[2]);
  };
  stage.onlostpointercapture=()=>drag=null;
  stage.onwheel=e=>{
    e.preventDefault();
    controls[2].value=Number(controls[2].value)-Math.sign(e.deltaY)*5;
    controls[2].oninput();
  };
  function preview() {
    stage.style.aspectRatio=el('wp-preview').style.aspectRatio;
    el('layer-earth').style.cssText=el('wp-preview-img').style.cssText;
    const theme=el('scene_theme').value;
    el('layer-art').hidden=theme==='none';
    if(theme!=='none') el('layer-art').src=theme+'.png';
    draw();
  }
  return {load:p=>points=structuredClone(p||{}),values:()=>structuredClone(points),preview};
})();
