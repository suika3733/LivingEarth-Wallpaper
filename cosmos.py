"""Scene artwork and optional live desktop layer for full-disk frames."""
from datetime import datetime, timezone
import logging
import math
import random
import threading
import time

from PIL import Image, ImageDraw

_worker = None
log = logging.getLogger(__name__)


def background(image, cfg, cx, cy, tw, th):
    if not cfg.get("halo"):
        return
    draw = ImageDraw.Draw(image, "RGBA")
    size = max(8, int(min(tw, th, image.height)*.038))
    for n in range(size, 0, -1):
        alpha = round(160*math.exp(-4*n/size))
        draw.ellipse((cx-tw/2-n, cy-th/2-n, cx+tw/2+n, cy+th/2+n),
                     outline=(68, 184, 255, alpha), width=2)


def lunar_disc(diameter, phase):
    # Sun direction in the view plane. Waxing light is on the right.
    rng = random.Random(39)
    moon = Image.new("RGBA", (diameter, diameter))
    sun = math.radians(phase)
    sx, sz = math.sin(sun), -math.cos(sun)
    radius = diameter/2
    pixels = moon.load()
    for j in range(diameter):
        y = (j+.5)/radius-1
        for i in range(diameter):
            x = (i+.5)/radius-1
            if x*x+y*y >= 1:
                continue
            z = math.sqrt(1-x*x-y*y)
            light = max(0, sx*x+sz*z)**.42
            maria = math.sin(11*x+3*y)*math.cos(8*y-2*x)+.4*math.cos(24*x+17*y)
            v = int(19+light*(195+min(0,maria)*50+rng.uniform(-19,19)))
            pixels[i,j] = (v,v+2,v+7,255)
    return moon


def foreground(image, cfg, cx, cy, tw, th):
    w,h = image.size
    d = ImageDraw.Draw(image)
    if cfg.get("moon"):
        from astronomy import MoonPhase, Time
        size = max(24, int(min(w,h)*.145))
        moon = lunar_disc(size, MoonPhase(Time.Now()))
        points = [(int(w*x-size/2),int(h*y-size/2)) for x in (.16,.84) for y in (.23,.7)]
        pos = max(points,key=lambda p: ((p[0]+size/2-cx)/tw)**2+((p[1]+size/2-cy)/th)**2)
        image.paste(moon,pos,moon)
    theme = cfg.get("scene_theme")
    if theme == "port":
        r = int(min(w,h)*.27)
        for ratio,color in [(0,"#08101b"),(.012,"#50657b"),(.017,"#202e40"),
                            (.043,"#0a111c"),(.049,"#7a8c98"),(.052,"#18242d"),(.058,"#090e16")]:
            n = int(h*ratio)
            d.rounded_rectangle((n,n,w-n-1,h-n-1),r-n,outline=color,width=max(2,h//120))
        mask = Image.new("L",image.size,255)
        ImageDraw.Draw(mask).rounded_rectangle((0,0,w-1,h-1),r,fill=0)
        image.paste("#070c14",(0,0,w,h),mask)
        for i in range(1,10):
            x = w*i//10
            for y in (h//32,h-h//32):
                a = max(3,h//180)
                d.ellipse((x-a,y-a,x+a,y+a),fill="#0d1520",outline="#8b9baa")
                d.line((x-a//2,y,x+a//2,y),fill="#5c7690")
    if theme == "base":
        rng = random.Random(81)
        for row,color in [(.84,"#606473"),(.88,"#373e50"),(.92,"#192130")]:
            ridge = [(x,h*(row+.018*math.sin(17*x/w)+rng.uniform(-.012,.012)))
                     for x in range(0,w+24,24)]
            d.polygon(ridge+[(w,h),(0,h)],fill=color)
        for _ in range(w//8):
            x,y = rng.randrange(w),rng.randrange(int(h*.95),h)
            a = rng.randrange(2,13)
            d.ellipse((x-a,y-2,x+a,y+2),fill="#101724",outline="#313b4c")
        x,y,u = int(w*.68),int(h*.91),max(4,h//75)
        for shift,r in [(0,5),(9,3)]:
            m = x+shift*u
            d.pieslice((m-r*u,y-r*u,m+r*u,y+r*u),180,360,fill="#8392a7",outline="#d5e3ee",width=2)
            d.rectangle((m-r*u,y-u,m+r*u,y+u),fill="#263347")
            for k in range(1-r,r,2):
                d.rectangle((m+k*u,y-u//2,m+k*u+u,y),fill="#ffc985")
        d.line((x-7*u,y,x-7*u,y-9*u),fill="#afbed1",width=3)
        d.ellipse((x-7*u-3,y-9*u-3,x-7*u+3,y-9*u+3),fill="#ff6847")


def panels(image, cfg, sat, size, stamp, font_factory):
    w,h = image.size
    px = max(12,round(h/70*cfg.get("hud_scale",100)/100))
    font = font_factory(["msyh.ttc","simhei.ttf","consola.ttf"],px)
    accent = {"cyan":"#77e9ff","mint":"#92ffcf","amber":"#ffc175"}[cfg.get("hud_color","cyan")]
    step = px+9
    offsets = {}

    def panel(lines, pos, dynamic=False):
        width = min(w-16, max(int(font.getlength(line)) for line in lines)+36+(4*px if dynamic else 0))
        height = step*len(lines)+18
        x = round((w-width-16)*"lcr".index(pos[1])/2)+8
        y = round((h-height-2*step)*"tmb".index(pos[0])/2)+step
        if pos in offsets:
            y = offsets[pos]-height-8 if pos[0]=="b" else offsets[pos]+8
        offsets[pos] = y if pos[0]=="b" else y+height

        def paint(target, rows):
            draw = ImageDraw.Draw(target)
            draw.rounded_rectangle((x,y,x+width,y+height),10,fill="#071321",outline="#294052")
            draw.line((x+7,y+10,x+7,y+height-10),fill=accent,width=2)
            for i,line in enumerate(rows):
                draw.text((x+17,y+7+i*step),line,font=font,fill=accent if not i else "#e5edf4")
        paint(image,lines)
        return paint

    if cfg.get("hud_enabled"):
        lines = ["SAT   /   "+sat.upper()]
        if cfg.get("show_utc",True):
            lines[0] += datetime.now(timezone.utc).strftime("     %H:%M UTC")
        if cfg.get("show_frame",True):
            lines.append(f"FRAME   /   {size[0]} × {size[1]} PX")
        if cfg.get("show_stamp",True) and stamp:
            lines.append(stamp[:45])
        if cfg.get("show_location",True) and (cfg.get("city_enabled") or cfg.get("weather_enabled")):
            lines.append(f"{cfg['city_name']}   {cfg['city_lat']:+.2f}°   {cfg['city_lon']:+.2f}°")
        panel(lines,cfg.get("hud_position","bl"))
    if cfg.get("life_enabled") and cfg.get("birthday"):
        born = datetime.fromisoformat(cfg["birthday"]).timestamp()

        def rows():
            days,seconds = divmod(max(0,int(time.time()-born)),86400)
            return ["EARTH   /   地球生命计时",f"{days:,} 天    {seconds//3600:02}:{seconds//60%60:02}:{seconds%60:02}"]
        paint = panel(rows(),cfg.get("life_position","br"),True)
        return lambda target: paint(target,rows())


def stop():
    global _worker
    if _worker:
        event, thread = _worker
        event.set()
        thread.join(timeout=3)
        _worker = None


def start(path, cfg, clock):
    global _worker
    stop()
    event = threading.Event()
    thread = threading.Thread(target=_animate,args=(event,path,cfg,clock),daemon=True)
    _worker = event,thread
    thread.start()


def _animate(event,path,cfg,clock):
    from timelapse_player import Win32Backend
    desktop = Win32Backend()
    try:
        with Image.open(path) as source:
            base = source.convert("RGBA")
        w,h = base.size
        rng = random.Random(726)
        stars = []
        for _ in range(900):
            x,y = rng.randrange(w),rng.randrange(h)
            if max(base.getpixel((x,y))[:3]) < 16:
                stars.append((x,y,rng.random()*7))
        desktop.create()
        last = 0
        origin = time.monotonic()
        while not event.is_set():
            now = time.monotonic()
            t = now-origin
            frame = base.copy()
            d = ImageDraw.Draw(frame)
            if cfg.get("twinkle"):
                for x,y,p in stars:
                    v = int(133+95*math.sin(t*(1+p/6)+p))
                    d.point((x,y),fill=(v*3//4,v,v+20))
            if cfg.get("meteors") and stars and t%9 < 1.6:
                x,y,_ = stars[(int(t//9)*73)%len(stars)]
                for i in range(80):
                    offset = int(h*((t%9-.8)*.26-i*.0015))
                    a,b = x-offset,y+offset//2
                    if 0<=a<w and 0<=b<h and max(base.getpixel((a,b))[:3])<40:
                        v = 250-i*3
                        d.line((a,b,a+2,b-1),fill=(v*3//4,v,v))
            if clock:
                clock(frame)
            desktop.show(frame)
            if now-last>=6:
                desktop.set_bottom()
                last=now
            fps = 12 if cfg.get("meteors") and t%9<1.6 else 4 if cfg.get("twinkle") else 1
            event.wait(max(.02,1/fps-(time.monotonic()-now)))
    except Exception:
        log.exception("Live layer unavailable, retaining static wallpaper")
    finally:
        desktop.close()
