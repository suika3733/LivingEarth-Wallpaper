"""Scene artwork and optional live desktop layer for full-disk frames."""
from datetime import datetime, timezone
import logging
import math
import random
import threading
import time

from pathlib import Path
from statistics import median
from PIL import Image, ImageDraw, ImageFilter, ImageChops

_worker = None
log = logging.getLogger(__name__)


ASSETS = Path(__file__).resolve().parent / "web"


def background(image, cfg, cx, cy, tw, th):
    """Estimate the visible limb from sunlit rays, then scatter local light."""
    if not cfg.get("halo"):
        return
    w, h = image.size
    radii = []
    for i in range(120):
        angle = i*math.pi/60
        dx, dy = tw*.5*math.cos(angle), th*.5*math.sin(angle)
        for step in range(500, 449, -1):
            x, y = round(cx+dx*step/500), round(cy+dy*step/500)
            if not (0 <= x < w and 0 <= y < h):
                break
            if max(image.getpixel((x,y))) > 36:
                radii.append(step/500)
                break
    radius = median(radii) if radii else .99
    rx, ry = tw*radius/2, th*radius/2
    scale = max(1, min(rx,ry)*.004)
    limb = Image.new("L",image.size)
    ImageDraw.Draw(limb).ellipse((cx-rx,cy-ry,cx+rx,cy+ry),outline=255,width=max(1,round(scale)))
    if limb.getbbox() is None:
        return
    light = image.convert("L").filter(ImageFilter.GaussianBlur(6*scale))
    light = light.point(lambda v: min(255, 15+v*2.8))
    scatter = Image.new("RGB",image.size)
    for blur, color in ((4.5,(29,88,208)),(1.35,(46,148,255)),(.55,(146,210,255))):
        mask = limb.filter(ImageFilter.GaussianBlur(scale*blur))
        mask = ImageChops.multiply(mask,light)
        layer = Image.new("RGB",image.size)
        layer.paste(color,(0,0,w,h),mask)
        scatter = ImageChops.screen(scatter,layer)
    image.paste(ImageChops.screen(image,scatter))


def lunar_disc(diameter, phase):
    """Apply the calculated solar direction to the near-side texture."""
    with Image.open(ASSETS/"moon.png") as src:
        bounds = src.getchannel("A").point(lambda a: 255 if a>128 else 0).getbbox()
        moon = src.crop(bounds).resize((diameter,diameter),Image.Resampling.LANCZOS)
    sx,sz = math.sin(math.radians(phase)), -math.cos(math.radians(phase))
    radius = diameter/2
    pixels = moon.load()
    for j in range(diameter):
        y = (j+.5)/radius-1
        for i in range(diameter):
            x = (i+.5)/radius-1
            z = math.sqrt(max(0,1-x*x-y*y))
            light = .065+.93*max(0,sx*x+sz*z)**.33
            r,g,b,a = pixels[i,j]
            pixels[i,j] = int(r*light),int(g*light),int(b*light),a
    return moon


def foreground(image, cfg, cx, cy, tw, th):
    w,h = image.size
    theme = cfg.get("scene_theme")
    if cfg.get("moon"):
        from astronomy import MoonPhase, Time
        manual = cfg.get("layer_positions",{}).get("moon")
        size = max(24,round(min(w,h)*.125*(manual[2]/100 if manual else 1)))
        points = [(w*x,h*y) for x in (.17,.83) for y in (.24,.55)]
        def clearance(p):
            return math.hypot((p[0]-cx)/(tw/2),(p[1]-cy)/(th/2))
        x,y = max(points,key=clearance)
        # Keep the moon behind Earth's limb even in tight horizon crops.
        moon = lunar_disc(size,MoonPhase(Time.Now()))
        left,top = round(x-size/2),round(y-size/2)
        sky = Image.new("L",moon.size,255)
        ImageDraw.Draw(sky).ellipse((cx-left-tw/2,cy-top-th/2,cx-left+tw/2,cy-top+th/2),fill=0)
        if manual:
            left, top = round((w-size)*manual[0]/100),round((h-size)*manual[1]/100)
            image.paste(moon,(left,top),moon)
        else:
            image.paste(moon,(left,top),ImageChops.multiply(sky,moon.getchannel("A")))
    if theme in ("port","base"):
        with Image.open(ASSETS/(theme+".png")) as src:
            if theme == "base":
                # Keep the habitat in view on narrow screens. Tile only bare terrain on ultrawide.
                width = min(w,round(h*2.15))
                height = round(width*src.height/src.width)
                art = src.resize((width,height),Image.Resampling.LANCZOS)
                if width<w:
                    strip = art.crop((0,0,width//2,height))
                    x = w-width
                    while x>0:
                        strip = strip.transpose(Image.Transpose.FLIP_LEFT_RIGHT)
                        x -= strip.width
                        image.paste(strip,(x,h-height),strip)
                image.paste(art,(w-width,h-height),art)
            else:
                art = src.resize((w,h),Image.Resampling.LANCZOS)
                image.paste(art,(0,0),art)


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
        point = cfg.get("layer_positions",{}).get("life" if dynamic else "hud")
        if point:
            x = 8+round(max(0,w-width-16)*point[0]/100)
            y = step+round(max(0,h-height-2*step)*point[1]/100)
        elif pos in offsets:
            y = offsets[pos]-height-8 if pos[0]=="b" else offsets[pos]+8
        if not point:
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
        def sky(x,y):
            if cfg.get("scene_theme") == "port":
                return .105*w < x < .895*w and .12*h < y < .88*h
            return cfg.get("scene_theme") != "base" or y < .55*h
        stars = []
        for _ in range(900):
            x,y = rng.randrange(w),rng.randrange(h)
            if sky(x,y) and max(base.getpixel((x,y))[:3]) < 16:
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
                    if 0<=a<w and 0<=b<h and sky(a,b) and max(base.getpixel((a,b))[:3])<40:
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
