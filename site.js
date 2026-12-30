"use strict";
const $ = selector => document.querySelector(selector);
const sky = $("canvas");
function stars() {
  const w = sky.width = sky.clientWidth, h = sky.height = sky.clientHeight;
  const ctx = sky.getContext("2d");
  let seed = 182;
  const rand = () => (seed = seed * 16807 % 2147483647) / 2147483647;
  for (let i=0; i<w*h/2100; i++) {
    const r = rand() ** 4 * 1.3 + .5;
    ctx.fillStyle = "rgba(190,217,255," + (rand()*.64+.14) + ")";
    ctx.fillRect(rand()*w,rand()*h,r,r);
  }
}
stars();
window.addEventListener("resize", stars);
const video = $("video"), play = $("#play"), time = $("#time");
const minutes = [0,10,20,30,40,50,60,70,80,90,100,110,120,130,140,150,170,190,200,210,230,240,250,270,280,300,320,330,340,360,420,430,450,470,480,510,520,530,560,570,580,600,610,620,640,670,680,690,700,710,720,730,750,760,770,780,790,800,810,830,840,850,860,870,890,900,920,930,940,950,960,970,980,990,1000,1010,1020,1030,1040,1050,1060,1070,1100,1110,1130,1140,1180,1190,1230,1240,1260,1300,1310,1350,1370,1390,1410,1420,1430];
let frame = 23;
let pending = true;
function update(i) {
  frame = i;
  const m = minutes[i];
  const label = [Math.floor(m/60),m%60].map(n=>String(n).padStart(2,"0")).join(":");
  $("output").textContent = label;
  time.value = m;
  time.setAttribute("aria-valuetext", label + " UTC");
  time.style.setProperty("--pos",m/14.3+"%");
}
function seek() {
  if (!video.readyState) {
    pending = true;
    if (video.networkState !== 2) video.load();
    return;
  }
  pending = false;
  video.currentTime = (frame+.1)/7;
}
video.onloadedmetadata = seek;
video.onseeked = () => video.classList.add("showing");
video.ontimeupdate = () => {
  if (!pending && !video.seeking && !video.paused)
    update(Math.min(98, Math.floor(video.currentTime*7)));
};
function icon() {
  const paused = video.paused;
  play.title = paused ? "播放回放" : "暂停回放";
  play.setAttribute("aria-label", play.title);
  play.querySelector("path").setAttribute("d",paused?"M6 3v18l15-9Z":"M5 3h5v18H5zM14 3h5v18h-5z");
}
video.onplay = video.onpause = icon;
video.onended = () => { update(98); icon(); };
function failed() {
  video.classList.remove("showing");
  update(23);
  icon();
  play.title = "回放加载失败，点击重试";
  $(".caption").firstChild.textContent = "加载失败，点击播放重试";
}
video.onerror = failed;
play.onclick = () => {
  if (!video.paused) return video.pause();
  $(".caption").firstChild.textContent = "向日葵卫星 · 昼夜回放";
  if (video.error) video.load();
  if (frame===98) update(0);
  seek();
  video.play().catch(e => { if(e.name!=="AbortError") failed(); });
};
time.oninput = () => {
  video.pause();
  const target = +time.value;
  update(minutes.reduce((a,m,i)=>Math.abs(m-target)<Math.abs(minutes[a]-target)?i:a,0));
  seek();
};
time.onkeydown = e => {
  if (!["ArrowLeft","ArrowRight","ArrowDown","ArrowUp"].includes(e.key)) return;
  e.preventDefault();
  video.pause();
  update(Math.max(0, Math.min(98,frame + (["ArrowLeft","ArrowDown"].includes(e.key)?-1:1))));
  seek();
};
update(frame);
const buttons = document.querySelectorAll(".modes button");
for (const b of buttons) b.onclick = () => {
  for (const other of buttons) other.setAttribute("aria-pressed", String(other===b));
  $("#screen").src = b.dataset.img;
  $("#screen").alt = b.firstChild.textContent+"功能界面";
};
$("#copy-wechat").onclick = async () => {
  const id = $("#wechat-id");
  const status = $("#copy-status");
  try {
    await navigator.clipboard.writeText(id.textContent);
    status.textContent = "微信号已复制";
  } catch {
    const range = document.createRange();
    range.selectNodeContents(id);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    status.textContent = "已选中微信号，请手动复制";
  }
};

// Keep the baked-in release label when GitHub is unreachable or rate-limited.
async function syncRelease() {
  try {
    const response = await fetch("https://api.github.com/repos/suika3733/LivingEarth-Wallpaper/releases/latest", {referrerPolicy:"no-referrer"});
    if (!response.ok) return;
    const {tag_name, draft, prerelease, assets} = await response.json();
    if (draft || prerelease || !/^v\d+\.\d+\.\d+$/.test(tag_name) ||
        !assets.some(a => a.name === "LivingEarth-Wallpaper.exe" && a.state === "uploaded")) return;
    document.querySelectorAll(".release-version").forEach(el => el.textContent = tag_name);
  } catch { /* The download links always target the latest Windows build. */ }
}
syncRelease();

async function syncDownloads() {
  const base = "https://api.github.com/repos/suika3733/LivingEarth-Wallpaper/releases";
  let total = 0, found = false;
  try {
    for (let page = 1; ; page++) {
      const response = await fetch(base + "?per_page=100&page=" + page, {referrerPolicy:"no-referrer"});
      if (!response.ok) return;
      const releases = await response.json();
      if (!Array.isArray(releases)) return;
      for (const release of releases) {
        if (release.draft || release.prerelease) continue;
        for (const asset of release.assets) {
          if (asset.name !== "LivingEarth-Wallpaper.exe" || asset.state !== "uploaded") continue;
          if (!Number.isSafeInteger(asset.download_count) || asset.download_count < 0) return;
          total += asset.download_count;
          found = true;
        }
      }
      if (releases.length < 100) break;
    }
    if (found) {
      $("#download-total").textContent = total.toLocaleString("zh-CN");
      $("#download-asof").hidden = true;
    }
  } catch { /* Keep the dated snapshot if a page is unavailable. */ }
}
syncDownloads();
