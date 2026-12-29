"""Windows 壁纸设置 - 支持壁纸样式控制和图片水印"""
import ctypes
import logging
import os
import re
import shutil
import winreg
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont, ImageOps

from config import watermark_settings

logger = logging.getLogger(__name__)

# 水印缓存目录
_WATERMARK_DIR = Path.home() / ".nasa_wallpaper" / "watermarked"
_WATERMARK_DIR.mkdir(parents=True, exist_ok=True)

# 仅使用系统字体。英文和中文分别选字，避免英文字体缺少汉字。
_FONT_DIR = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
_CJK = ("msyh.ttc", "simhei.ttf", "simsun.ttc")
_DISPLAY = ("bahnschrift.ttf", "segoeuib.ttf", "arialbd.ttf")
_MONO = ("CascadiaMono.ttf", "consola.ttf", "cour.ttf")


def _font(names, size):
    for name in names:
        try:
            return ImageFont.truetype(str(_FONT_DIR / name), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _label_lines(source, info, size):
    """按字体分段，所有字符以基线对齐。"""
    title = re.sub(r"^来源[:：]\s*", "", source).strip() or source
    code = _font(_DISPLAY + _CJK, size)
    zh = _font(("msyhbd.ttc",) + _CJK, round(size * .79))
    small = max(7, round(size * .73))
    mono, detail = _font(_MONO + _CJK, small), _font(_CJK, small)
    lines = []
    for label, latin, chinese, color in (
        (title, code, zh, "#F0FAFF"),
        (info, mono, detail, "#BCD5EA"),
    ):
        if not label:
            continue
        runs = []
        for part in re.findall(r"[ -~]+|[^ -~]+", label):
            face = latin if part.isascii() else chinese
            runs.append((part, face, color))
        lines.append(runs)
    return lines


def _watermark_badge(source, info, size, max_width):
    pad, gap = round(size * .70), round(size * .36)
    inset = pad * 2
    rows = []
    y = pad
    width = 0
    for runs in _label_lines(source, info, size):
        boxes = [font.getbbox(text, anchor="ls") for text, font, _ in runs]
        top, bottom = min(b[1] for b in boxes), max(b[3] for b in boxes)
        x = inset
        for text, font, color in runs:
            # 卫星代号略微拉开字距；时间仍按等宽字体的原始字距绘制。
            if y == pad and text.isascii():
                for char in text:
                    rows.append(((x, y - top), char, font, "#95EEFF"))
                    x += font.getlength(char) + size * .06
            else:
                rows.append(((x, y - top), text, font, color))
                x += font.getlength(text)
        width = max(width, round(x) + pad)
        y += bottom - top + gap
    height = y - gap + pad
    badge = Image.new("RGBA", (width, height))
    draw = ImageDraw.Draw(badge)
    draw.rounded_rectangle((0, 0, width - 1, height - 1), round(size * .32),
                           fill=(4, 14, 27, 196), outline=(95, 169, 207, 112))
    draw.line((pad, pad, pad, height - pad), fill="#54DFF5", width=max(2, size // 9))
    for pos, text, font, color in rows:
        draw.text(pos, text, font=font, fill=color, anchor="ls")
    if width > max_width:
        badge.thumbnail((max_width, height), Image.Resampling.LANCZOS)
    return badge


def watermark_image(
    image_path: str,
    left_text: str,
    right_text: str | None = None,
    output_key: str | None = None,
    *, settings=None, desktop=None,
) -> str:
    """在图片或最终桌面画布上添加半透明水印标注（角标风格），保存到缓存目录

    Args:
        image_path: 原始图片路径
        left_text: 第一行文字（来源信息，如 "NASA 每日天文图片"）
        right_text: 第二行文字（时间信息，如 "2026-08-11 | M31 仙女座星系"）
        output_key: 输出文件名键（不含扩展名）
        settings: 水印大小和水平、垂直百分比
        desktop: (样式, 水平, 垂直, 缩放)，为空时保持原图尺寸

    Returns:
        带水印的图片路径
    """
    output_path = _WATERMARK_DIR / f"{output_key or Path(image_path).stem}.jpg"
    try:
        with Image.open(image_path) as source:
            img = source.convert("RGB")
        if desktop is not None:
            img = _desktop_canvas(img, _get_screen_size(), *desktop)
        options = watermark_settings(settings or {})
        iw, ih = img.size
        unit = min(iw, ih) * .021
        size = max(15, min(64, unit)) * options["watermark_size"] / 100
        x0, y0, x1, y1 = _work_area(iw, ih) if desktop else (0, 0, iw, ih)
        margin = min(round(unit), (x1 - x0) // 4, (y1 - y0) // 4)
        width, height = x1 - x0 - margin * 2, y1 - y0 - margin * 2
        # 小号水印以两倍分辨率排版后缩小，避免小屏幕多个档位挤在同一字号。
        badge = _watermark_badge(left_text, right_text, round(size * 2), width * 2)
        badge.thumbnail((min(width, max(1, badge.width // 2)),
                         min(height, max(1, badge.height // 2))), Image.Resampling.LANCZOS)
        x = x0 + margin + round((width - badge.width) * options["watermark_x"] / 100)
        y = y0 + margin + round((height - badge.height) * options["watermark_y"] / 100)
        img.paste(badge, (x, y), badge)
        img.save(str(output_path), "JPEG", quality=94, subsampling=0)

        logger.info(f"Watermarked: {output_path}")
        return str(output_path)
    except Exception as e:
        logger.error(f"Watermark failed: {e}")
        return image_path  # 降级：返回原图

SPI_SETDESKWALLPAPER = 20
SPIF_UPDATEINIFILE = 0x01
SPIF_SENDCHANGE = 0x02

# 合成壁纸缓存目录
_COMPOSED_DIR = Path.home() / ".nasa_wallpaper" / "composed"
_COMPOSED_DIR.mkdir(parents=True, exist_ok=True)


def _get_screen_size() -> tuple[int, int]:
    """获取主屏幕分辨率（宽, 高）"""
    try:
        user32 = ctypes.windll.user32
        user32.SetProcessDPIAware()
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    except Exception as e:
        logger.warning(f"Get screen size failed: {e}")
        return 1920, 1080


def _is_custom_position(pos_x: int, pos_y: int, scale: int) -> bool:
    """判断是否启用了自定义位置/缩放（非默认居中+原尺寸）"""
    return not (scale == 50 and pos_x == 50 and pos_y == 50)


def _work_area(w, h):
    """只在主屏可用区域定位水印，避开停靠在任意边的任务栏。"""
    from ctypes.wintypes import RECT
    rect = RECT()
    try:
        if ctypes.windll.user32.SystemParametersInfoW(0x0030, 0, ctypes.byref(rect), 0):
            if 0 <= rect.left < rect.right <= w and 0 <= rect.top < rect.bottom <= h:
                return rect.left, rect.top, rect.right, rect.bottom
    except (AttributeError, OSError):
        pass
    return 0, 0, w, h


def layout_settings(cfg):
    def number(key, low, high, default):
        try:
            return max(low, min(high, int(cfg.get(key, default))))
        except (TypeError, ValueError, OverflowError):
            return default
    return {"desktop_zoom": number("desktop_zoom", 20, 300, 100),
            "desktop_x": number("desktop_x", -50, 50, 0),
            "desktop_y": number("desktop_y", -50, 50, 0)}


def _place_image(img, screen, style, x, y, zoom):
    """以屏幕中心为原点，平移量按屏幕宽高计算。只渲染可见区域。"""
    w, h = screen
    factor = (min if style == "fit" else max)(w / img.width, h / img.height)
    bw, bh = screen if style == "stretch" else (img.width * factor, img.height * factor)
    tw, th = bw * zoom / 100, bh * zoom / 100
    left = w * (.5 + x / 100) - tw / 2
    top = h * (.5 + y / 100) - th / 2
    sx, sy = img.width / tw, img.height / th
    if left >= 0 and top >= 0 and tw <= w and th <= h:
        canvas = Image.new("RGB", screen)
        canvas.paste(img.resize((max(1, round(tw)), max(1, round(th))),
                                Image.Resampling.LANCZOS), (round(left), round(top)))
        return canvas
    return img.transform(screen, Image.Transform.AFFINE,
                         (sx, 0, -left * sx, 0, sy, -top * sy),
                         Image.Resampling.BICUBIC, fillcolor="black")


def _desktop_canvas(img, screen, style, pos_x, pos_y, scale, relative=False):
    """先按桌面样式裁剪、缩放或平铺图片，再叠加一次水印。"""
    w, h = screen
    if relative and style in ("fit", "fill", "stretch"):
        return _place_image(img, screen, style, pos_x, pos_y, scale)
    custom = _is_custom_position(pos_x, pos_y, scale)
    if not custom:
        if style == "stretch":
            return img.resize(screen, Image.Resampling.LANCZOS)
        if style == "tile":
            canvas = Image.new("RGB", screen)
            canvas.paste(img)
            # 倍增已铺好的区域，避免小图平铺时逐块循环数百万次。
            tw, th = img.size
            while tw < w:
                canvas.paste(canvas.crop((0, 0, min(tw, w - tw), min(th, h))), (tw, 0))
                tw *= 2
            while th < h:
                canvas.paste(canvas.crop((0, 0, w, min(th, h - th))), (0, th))
                th *= 2
            return canvas
        if style == "fit":
            img = ImageOps.contain(img, screen, Image.Resampling.LANCZOS)
        elif style != "center":
            return ImageOps.fit(img, screen, Image.Resampling.LANCZOS)
    elif scale != 50:
        dims = tuple(max(1, int(n * scale / 50)) for n in img.size)
        img = img.resize(dims, Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", screen)
    canvas.paste(img, (int((w - img.width) * pos_x / 100),
                       int((h - img.height) * pos_y / 100)))
    return canvas


def apply_wallpaper(path, key, config, *, left_text, right_text, output_key):
    layout = (config.get("wallpaper_style", "fill"), config.get("wallpaper_pos_x", 50),
              config.get("wallpaper_pos_y", 50), config.get("wallpaper_scale", 50))
    path = str(path)
    if config.get("desktop_layout_v2"):
        values = layout_settings(config)
        if layout[0] in ("center", "tile"):
            layout = (layout[0], 50, 50, 50)
        else:
            layout = (layout[0], values["desktop_x"], values["desktop_y"],
                      values["desktop_zoom"], True)
    if config.get("watermark", True):
        marked = watermark_image(path, left_text=left_text, right_text=right_text,
                                 output_key=output_key, desktop=layout,
                                 settings=watermark_settings(config))
        if marked != path:
            # 已按屏幕分辨率合成，防止 Windows 再次裁剪或平铺水印。
            return set_wallpaper(marked, key, style="center")
    if len(layout) == 5:
        try:
            with Image.open(path) as original:
                canvas = _desktop_canvas(original.convert("RGB"), _get_screen_size(), *layout)
            output = _COMPOSED_DIR / f"layout_{key}.jpg"
            canvas.save(output, quality=94, subsampling=0)
            return set_wallpaper(str(output), key, style="center")
        except (OSError, ValueError):
            logger.exception("Desktop layout failed")
            return False
    return set_wallpaper(path, key, *layout)


def compose_wallpaper(image_path: str, pos_x: int = 50, pos_y: int = 50,
                      scale: int = 50) -> str | None:
    """根据位置和缩放参数将图片合成到屏幕尺寸的黑色画布上

    Args:
        image_path: 原始图片路径（已加水印）
        pos_x: 水平位置百分比 0-100（50=居中）
        pos_y: 垂直位置百分比 0-100（50=居中）
        scale: 缩放百分比 0-100（50=原始大小，0=极小，100=放大2倍）

    Returns:
        合成后的图片路径；若无需合成（默认参数）返回 None
    """
    if not _is_custom_position(pos_x, pos_y, scale):
        return None

    try:
        img = Image.open(image_path).convert("RGB")
        sw, sh = _get_screen_size()

        canvas = _desktop_canvas(img, (sw, sh), "center", pos_x, pos_y, scale)
        output = _COMPOSED_DIR / f"composed_{Path(image_path).stem}.jpg"
        canvas.save(str(output), "JPEG", quality=92)
        logger.info(f"Composed wallpaper: {output} (pos={pos_x},{pos_y} scale={scale})")
        return str(output)
    except Exception as e:
        logger.error(f"Compose wallpaper failed: {e}")
        return None

# 壁纸样式注册表值映射
STYLE_REGISTRY = {
    "center":  {"WallpaperStyle": "0", "TileWallpaper": "0"},
    "tile":    {"WallpaperStyle": "0", "TileWallpaper": "1"},
    "stretch": {"WallpaperStyle": "2", "TileWallpaper": "0"},
    "fit":     {"WallpaperStyle": "6", "TileWallpaper": "0"},
    "fill":    {"WallpaperStyle": "10", "TileWallpaper": "0"},
}


def set_wallpaper_style(style: str = "fill"):
    """通过注册表设置壁纸样式

    参考 LiveEarth 项目实现，与 set_wallpaper 配合使用。
    样式值：
    - center: 居中
    - tile: 平铺
    - stretch: 拉伸
    - fit: 适应（保持比例缩放到全屏）
    - fill: 填充（保持比例裁剪到全屏）
    """
    reg_values = STYLE_REGISTRY.get(style, STYLE_REGISTRY["fill"])
    try:
        import win32api, win32con
        import win32gui  # noqa: F401

        k = win32api.RegOpenKeyEx(
            win32con.HKEY_CURRENT_USER,
            "Control Panel\\Desktop",
            0, win32con.KEY_SET_VALUE
        )
        win32api.RegSetValueEx(k, "WallpaperStyle", 0, win32con.REG_SZ,
                               reg_values["WallpaperStyle"])
        win32api.RegSetValueEx(k, "TileWallpaper", 0, win32con.REG_SZ,
                               reg_values["TileWallpaper"])
        win32api.RegCloseKey(k)
        logger.info(f"Wallpaper style set: {style}")
    except ImportError:
        # 后备方案：用 ctypes 操作注册表
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                             r"Control Panel\Desktop",
                             0, winreg.KEY_SET_VALUE)
        winreg.SetValueEx(key, "WallpaperStyle", 0, winreg.REG_SZ,
                          reg_values["WallpaperStyle"])
        winreg.SetValueEx(key, "TileWallpaper", 0, winreg.REG_SZ,
                          reg_values["TileWallpaper"])
        winreg.CloseKey(key)
    except Exception as e:
        logger.warning(f"Set wallpaper style failed (benign): {e}")


def set_wallpaper(image_path: str, date_str: str = None, style: str = "fill",
                  pos_x: int = 50, pos_y: int = 50, scale: int = 50) -> bool:
    """设置桌面壁纸

    Args:
        image_path: 图片文件路径
        date_str: 日期标识（可选，用于缓存命名）
        style: 壁纸样式: center | tile | stretch | fit | fill
        pos_x: 水平位置百分比 0-100（50=居中，仅自定义模式生效）
        pos_y: 垂直位置百分比 0-100（50=居中）
        scale: 缩放百分比 0-100（50=原始大小，0=极小，100=放大2倍）

    Returns:
        是否设置成功
    """
    if not image_path:
        return False

    try:
        if date_str:
            from config import get_wallpaper_path
            wp_path = get_wallpaper_path(date_str)
            shutil.copy2(image_path, wp_path)
            image_path = str(wp_path)

        # 自定义位置/缩放：合成到黑色画布，样式强制居中
        composed = compose_wallpaper(image_path, pos_x, pos_y, scale)
        if composed:
            # 合成后复制到壁纸缓存目录，用 center 样式
            if date_str:
                from config import get_wallpaper_path
                wp_path = get_wallpaper_path(date_str)
                shutil.copy2(composed, wp_path)
                image_path = str(wp_path)
            else:
                image_path = composed
            set_wallpaper_style("center")
        else:
            # 先设置壁纸样式
            set_wallpaper_style(style)

        # 再设置壁纸图片
        abs_path = str(image_path)
        ok = ctypes.windll.user32.SystemParametersInfoW(
            SPI_SETDESKWALLPAPER, 0, abs_path,
            SPIF_UPDATEINIFILE | SPIF_SENDCHANGE
        )
        if not ok:
            return False
        logger.info(f"Wallpaper set (style={style}, pos={pos_x},{pos_y}, scale={scale}): {abs_path}")
        return True
    except Exception as e:
        logger.error(f"Set wallpaper failed: {e}")
        return False
