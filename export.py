"""时间流逝导出 - 从存档帧序列合成动画 (GIF / MP4)

- GIF: Pillow save_all，零新增依赖
- MP4: FFmpeg 管道逐帧编码，支持打包的 imageio-ffmpeg 或系统 FFmpeg
- interval 抽帧间隔：1=全部，2=隔一取一，用于控制导出体积
- 进度经 TaskManager.report 上报，支持取消
"""
import datetime
import logging
import subprocess
import shutil
import tempfile
from storage import staged_file
from pathlib import Path

from PIL import Image, ImageOps

from config import EXPORT_DIR
from archive import list_frames
from tasks import TaskManager

logger = logging.getLogger(__name__)


def _collect_frames(satellite: str, start: str, end: str, interval: int) -> list:
    """按日期段收集帧路径（升序），interval 抽帧"""
    frames = []
    day = datetime.date.fromisoformat(start)
    endd = datetime.date.fromisoformat(end)
    while day <= endd:
        ds = day.strftime("%Y-%m-%d")
        frames.extend(f["path"] for f in list_frames(satellite, ds))
        day += datetime.timedelta(days=1)
    frames.sort()
    if interval and interval > 1:
        frames = frames[::interval]
    return frames


def export_timelapse(satellite, start, end, fmt="gif", fps=10,
                     interval=1, out_path=None, task=None) -> str:
    """从存档合成动画，输出到 EXPORT_DIR（或 out_path 指定位置），返回输出路径"""
    frames = _collect_frames(satellite, start, end, int(interval or 1))
    total = len(frames)
    if not total:
        raise RuntimeError("该日期段没有可导出的帧")
    if total > 2000:
        raise RuntimeError(f"帧数过多（{total}），请缩短日期段或增大抽帧间隔")

    if out_path:
        out = Path(out_path)
        out.parent.mkdir(parents=True, exist_ok=True)
        # 扩展名与 fmt 不一致时以 fmt 为准补齐
        if not out.suffix:
            out = out.with_suffix(f".{fmt}")
        elif out.suffix.lower() != f".{fmt}":
            out = Path(str(out) + f".{fmt}")
    else:
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        name = f"{satellite}_{start}_{end}_fps{fps}.{fmt}"
        out = EXPORT_DIR / name

    with staged_file(out) as tmp:
        if fmt == "gif":
            _export_gif(frames, tmp, fps, total, task)
        elif fmt == "mp4":
            _export_mp4(frames, tmp, fps, total, task)
        else:
            raise ValueError(f"不支持的格式: {fmt}")
        if TaskManager.is_canceled(task):
            raise RuntimeError("已取消")

    TaskManager.report(task, current=total, total=total, msg=f"完成: {out.name}")
    return str(out)


def _export_gif(frames, out, fps, total, task):
    duration = int(1000 / max(1, fps))
    imgs = []
    try:
        for i, p in enumerate(frames):
            if TaskManager.is_canceled(task):
                raise RuntimeError("已取消")
            im = Image.open(p)
            if im.mode != "RGB":
                im = im.convert("RGB")
            imgs.append(im)
            TaskManager.report(task, current=i + 1, total=total,
                               msg=f"读取帧 {i + 1}/{total}")
        imgs[0].save(out, format="GIF", save_all=True, append_images=imgs[1:],
                     duration=duration, loop=0, optimize=False)
    finally:
        for im in imgs:
            im.close()


def ffmpeg_executable():
    try:
        from imageio_ffmpeg import get_ffmpeg_exe
        return get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        path = shutil.which("ffmpeg")
        if not path:
            raise RuntimeError("MP4 导出需要 FFmpeg。请安装 imageio-ffmpeg 或使用完整版。")
        return path


def _export_mp4(frames, out, fps, total, task):
    with Image.open(frames[0]) as first:
        size = tuple(max(2, n - n % 2) for n in first.size)
    args = [ffmpeg_executable(), "-hide_banner", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{size[0]}x{size[1]}",
            "-r", str(max(1, int(fps))), "-i", "pipe:0", "-an", "-c:v", "libx264",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-f", "mp4", str(out)]
    with tempfile.TemporaryFile() as errors, subprocess.Popen(
            args, stdin=subprocess.PIPE, stderr=errors, stdout=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        try:
            for i, p in enumerate(frames, 1):
                if TaskManager.is_canceled(task):
                    raise RuntimeError("已取消")
                with Image.open(p) as frame:
                    rgb = ImageOps.pad(frame.convert("RGB"), size, color="black")
                    proc.stdin.write(rgb.tobytes())
                TaskManager.report(task, current=i, total=total, msg=f"编码 {i}/{total}")
            proc.stdin.close()
            if proc.wait() != 0:
                raise BrokenPipeError
        except BrokenPipeError as exc:
            proc.wait()
            errors.seek(0)
            raise RuntimeError("FFmpeg 编码失败 " + errors.read(500).decode(errors="replace")) from exc
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
