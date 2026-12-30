"""Stable GitHub releases only. Never accept a download URL from the UI."""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import requests
from config import APP_VERSION

REPO = "suika3733/LivingEarth-Wallpaper"
ASSET = "LivingEarth-Wallpaper.exe"
API = f"https://api.github.com/repos/{REPO}/releases/latest"


def version(text):
    if not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", text):
        raise ValueError("版本格式异常")
    return tuple(map(int, text.lstrip("v").split(".")))


RELEASES = f"https://github.com/{REPO}/releases"
HEADERS = {"Cache-Control": "no-cache", "User-Agent": f"LivingEarth-Wallpaper/{APP_VERSION}"}


def describe(exc):
    if isinstance(exc, requests.exceptions.SSLError):
        return "证书验证失败，请检查系统时间和证书"
    if isinstance(exc, requests.exceptions.ProxyError):
        return "代理连接失败，请检查系统代理"
    if isinstance(exc, requests.Timeout):
        return "连接超时"
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        r = exc.response
        if r.status_code == 429 or (r.status_code == 403 and r.headers.get("X-RateLimit-Remaining") == "0"):
            return "请求次数已达上限，请稍后重试"
        return f"HTTP {r.status_code}"
    if isinstance(exc, requests.ConnectionError):
        return "无法连接，请检查网络"
    if type(exc) is ValueError:
        return str(exc)
    return "返回数据异常"


class CheckFailed(Exception):
    pass


def _api_release():
    response = requests.get(API, timeout=(5, 8), headers=HEADERS)
    response.raise_for_status()
    data = response.json()
    tag = data["tag_name"]
    if data.get("draft") or data.get("prerelease") or not tag.startswith("v"):
        raise ValueError("没有可用的正式版")
    if version(tag) < version(APP_VERSION):
        raise ValueError("返回的版本早于本机版本")
    available = version(tag) > version(APP_VERSION)
    result = dict(ok=True, tag=tag, available=available, current=APP_VERSION,
                  notes=(data.get("body") or "")[:900])
    if available:
        assets = {a["name"]: a for a in data["assets"] if a["state"] == "uploaded"}
        if not {ASSET, "SHA256SUMS.txt"} <= assets.keys():
            raise ValueError("发布文件尚未齐全")
        item = assets[ASSET]
        if not 0 < item["size"] <= 300_000_000:
            raise ValueError("文件大小异常")
        result.update(size=item["size"], digest=item.get("digest"))
    return result


def _web_release():
    # Read only GitHub's redirect, never follow an arbitrary URL from Location.
    with requests.get(RELEASES + "/latest", headers=HEADERS, timeout=(9, 12),
                      allow_redirects=False, stream=True) as response:
        response.raise_for_status()
        prefix = RELEASES + "/tag/"
        location = response.headers.get("Location", "")
        if response.status_code not in (301, 302, 303, 307, 308) or not location.startswith(prefix):
            raise ValueError("正式版页面未返回有效版本")
        tag = location[len(prefix):]
        if not tag.startswith("v") or version(tag) < version(APP_VERSION):
            raise ValueError("正式版页面版本异常")
        return dict(ok=True, tag=tag, available=version(tag) > version(APP_VERSION),
                    current=APP_VERSION, size=None,
                    notes="版本来自 GitHub 正式版页面。下载后将校验 SHA-256 并自检。")


def latest():
    errors = []
    for label, check in (("GitHub API", _api_release), ("正式版页面", _web_release)):
        try:
            return check()
        except (requests.RequestException, ValueError, TypeError, KeyError, AttributeError, OSError) as exc:
            errors.append(label + "：" + describe(exc))
    raise CheckFailed("；".join(errors))


def download(release, path, progress):
    prefix = f"https://github.com/{REPO}/releases/download/{release['tag']}/"
    check = requests.get(prefix+"SHA256SUMS.txt", timeout=(20, 40))
    check.raise_for_status()
    match = re.fullmatch(r"([a-fA-F0-9]{64})\s+\*?LivingEarth-Wallpaper\.exe", check.text.strip())
    if not match:
        raise ValueError("校验清单格式错误")
    expected = match[1].lower()
    if release.get("digest") and release["digest"] != "sha256:"+expected:
        raise ValueError("GitHub 摘要与发布清单不一致")
    digest = hashlib.sha256()
    total = 0
    with requests.get(prefix+ASSET, stream=True, timeout=(30, 90)) as response:
        response.raise_for_status()
        size = release.get("size")
        if size is None:
            length = response.headers.get("Content-Length")
            if length and length.isdecimal():
                size = int(length)
                if not 0 < size <= 300_000_000:
                    raise ValueError("文件大小异常")
        with path.open("xb") as output:
            for chunk in response.iter_content(512*1024):
                total += len(chunk)
                if total > (size or 300_000_000):
                    raise ValueError("下载大小异常")
                digest.update(chunk)
                output.write(chunk)
                progress(total*100//size if size else -1)
    if not total or (size and total != size) or digest.hexdigest() != expected:
        raise ValueError("下载校验失败，保留当前版本")


def launch_update(tag, progress):
    if not getattr(sys, "frozen", False):
        raise ValueError("源码模式请使用发布版 EXE 更新")
    release = latest()
    if not release["available"] or tag != release["tag"]:
        raise ValueError("版本已变化，请重新检查")
    target = Path(sys.executable).resolve()
    folder = Path(tempfile.mkdtemp(prefix=".livingearth-update-", dir=target.parent))
    stage = folder / target.name
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    try:
        download(release, stage, progress)
        subprocess.run([str(stage), "--self-test"], check=True, timeout=120, env=env)
        subprocess.Popen([str(stage), "--finish-update"], env=env)
    except Exception:
        stage.unlink(missing_ok=True)
        if not any(folder.iterdir()):
            folder.rmdir()
        raise


def replace_and_restart(stage):
    # A one-file PyInstaller bootloader may keep the old image locked during shutdown.
    if not stage.parent.name.startswith(".livingearth-update-"):
        raise ValueError("无效的更新目录")
    target = stage.parent.parent / stage.name
    if not target.is_file() or target.is_symlink():
        raise ValueError("原程序不存在")
    backup = target.with_suffix(".exe.bak")
    replacement = stage.parent / "verified.tmp"
    shutil.copyfile(stage, replacement)
    tmp = stage.parent / "previous.tmp"
    shutil.copyfile(target, tmp)
    os.replace(tmp, backup)
    for attempt in range(120):
        try:
            os.replace(replacement, target)
            break
        except PermissionError:
            if attempt == 119:
                raise
            time.sleep(.5)
    try:
        subprocess.Popen([str(target), "--clean-update", stage.parent.name],
                         env=dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1"))
    except OSError:
        os.replace(backup, target)
        raise

def clean_stage(executable, name):
    if not re.fullmatch(r"\.livingearth-update-[a-z0-9_]{8}", name):
        return
    folder = executable.parent / name
    stage = folder / executable.name
    if not folder.is_dir() or folder.is_symlink() or folder.resolve() != folder or stage.is_symlink():
        return
    import filecmp
    try:
        if not filecmp.cmp(executable, stage, shallow=False):
            return
        for _ in range(20):
            try:
                stage.unlink()
                folder.rmdir()
                break
            except PermissionError:
                time.sleep(.25)
    except OSError:
        pass
