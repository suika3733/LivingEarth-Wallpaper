"""历史回填 - 从 RAMMB 40 天窗口补齐历史影像

数据源: latest_times_5760.json（5760 个时间戳, 10 分钟间隔, 约 40 天窗口）
流程: 拉取全量时间戳 -> 按目标日期筛选 -> 逐帧下载拼接 -> archive_frame 归档
断点续传: archive_frame 幂等, 已存在的帧自动跳过, 可安全重跑
"""
import datetime
import json
import logging
import time
import urllib.request

from config import load_config
from providers.geostationary import fetch_satellite_image, product_path
from archive import archive_frame, utc_to_local, TIMELAPSE_DIR
from tasks import TaskManager

logger = logging.getLogger(__name__)

RAMMB_BASE = "https://rammb-slider.cira.colostate.edu"
SLEEP_BETWEEN = 0.2


def _load_remote_times(satellite: str, color: str) -> list:
    """拉取 RAMMB 40 天窗口全量时间戳（降序）"""
    url = f"{RAMMB_BASE}/data/json/{product_path(satellite, color)}/latest_times_5760.json"
    with urllib.request.urlopen(url, timeout=30) as f:
        data = json.load(f)
    return [int(t) for t in data.get("timestamps_int", [])]


def _fmt_time(tc) -> str:
    """time_code -> 本地 HH:MM"""
    _, lt = utc_to_local(str(tc))
    return f"{lt[:2]}:{lt[2:4]}"


def backfill(satellite, start, end, color=None, target_size=None, task=None):
    """后台任务：回填 [start, end] 日期段全部帧。

    进度经 TaskManager.report 上报；task["cancel"] 置位时优雅退出。
    """
    cfg = load_config()
    color = color or cfg.get("satellite_color", "natural_color")
    target_size = target_size or cfg.get("satellite_size", 1080)

    first, last = map(datetime.date.fromisoformat, (start, end))
    if last < first:
        raise ValueError("结束日期不能早于开始日期")
    TaskManager.report(task, msg="正在获取可用时刻…")
    if TaskManager.is_canceled(task):
        return
    # 一次请求覆盖整个窗口。先转换为本地日期再过滤，兼容跨日和夏令时。
    times = _load_remote_times(satellite, color)
    frames = []
    for tc in sorted(set(times)):
        date, _ = utc_to_local(str(tc))
        if first.isoformat() <= date <= last.isoformat():
            frames.append((date, tc))
    total = len(frames)
    if not total:
        TaskManager.report(task, current=0, total=0, msg="该日期段远端无可用影像")
        return
    added = skipped = failed = 0
    TaskManager.report(task, current=0, total=total, msg=f"共 {total} 帧待检查")
    for i, (date, tc) in enumerate(frames, 1):
        if TaskManager.is_canceled(task):
            return
        dst = TIMELAPSE_DIR / satellite / date / f"{tc}.jpg"
        if dst.exists():
            skipped += 1
        else:
            result = {}
            try:
                # 瓦片层已独立重试，整帧失败时不要重新下载全部成功瓦片。
                path = fetch_satellite_image(satellite=satellite, color=color,
                                             target_size=target_size, time_code=tc)
                if TaskManager.is_canceled(task):
                    return
                if path:
                    result = archive_frame(satellite, path, time_code=tc)
            except Exception:
                logger.exception("回填失败 %s", tc)
            if not result.get("ok"):
                failed += 1
            elif result.get("is_new"):
                added += 1
            else:
                skipped += 1
            time.sleep(SLEEP_BETWEEN)
        TaskManager.report(task, current=i, total=total,
                           msg=f"{date} {_fmt_time(tc)} · 新增 {added} / 已有 {skipped} / 失败 {failed}")
    summary = f"新增 {added} / 已有 {skipped} / 失败 {failed}"
    if failed and failed == total:
        raise RuntimeError(summary)
    TaskManager.report(task, msg=("部分完成: " if failed else "回填完成: ") + summary)
