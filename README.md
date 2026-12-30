# LivingEarth Wallpaper

[官方网站](https://realearth.online/) · [下载最新 Windows 版](https://github.com/suika3733/LivingEarth-Wallpaper/releases/latest) · [更新说明](RELEASE_NOTES.md)

首次升级到 v1.1.0 后请点一次「设为壁纸」指定后台同步来源。切换页面不会改变桌面来源。全局「自动更新壁纸」控制桌面写入，卫星和太阳页面的「自动刷新」分别控制该来源的预览刷新和自动同步。仅查看影像不会自动替换桌面。

[![Python](https://img.shields.io/badge/Python-3.10+-blue.svg)](https://www.python.org/)
[![License](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

多数据源 Windows 桌面壁纸软件，支持 **NASA 天文图片 (APOD)**、**地球静止卫星实时影像**、**NASA SDO 太阳观测** 与 **卫星影像时间流逝 / 动态壁纸**。

基于 [Live-Earth-Wallpapers](https://github.com/lennart-rth/Live-Earth-Wallpapers) 的卫星数据源架构，使用 CIRA RAMMB-Slider 获取多颗地球静止卫星的实时影像。

## 水印设置

在「设置」中开启「壁纸显示来源和时间」，即可调整水印大小（40%～150%，默认 65%）。拖动预览中的水印或选择四角、居中，再用水平和垂直滑块微调。保存后重新「设为壁纸」或等待下次自动更新。不会修改原始影像、归档和导出视频。

## 软件截图

| 🛰 卫星影像 | 🔭 天文图片 (APOD) |
|:---:|:---:|
| ![卫星影像](docs/screenshots/satellite.jpg) | ![天文图片](docs/screenshots/apod.jpg) |
| **☀ 太阳观测 (SDO)** | **⏱ 时间流逝 / 动态壁纸** |
| ![太阳观测](docs/screenshots/sdo.jpg) | ![时间流逝](docs/screenshots/timelapse.png) |

*深空暗色界面 · 左侧数据源切换 · 中间参数面板 · 右侧实时预览*

## 功能特性

### 🔭 NASA APOD 模式
- 自动获取 NASA 天文每日图片 (Astronomy Picture of the Day)
- **10 个智能分类**：星云、星系、行星、地球、太阳、月球、极光、彗星、恒星、空间站
- 基于关键词匹配自动分类，切换类别即可浏览对应图片

### 🛰 卫星影像模式
- 支持 **7 颗地球静止卫星和 JPSS 极轨卫星影像**：
  - GOES-19 (美洲)、GOES-18 (美洲西)
  - Himawari-9 (亚太)、GK2A (韩国)
  - Meteosat-10 / 12 (欧洲/非洲)、Meteosat-9 (印度洋)
- 颜色模式：自然色 / 地球色 (含夜景)
- 分辨率可选：标准 / 高清 / 超清（瓦片拼接）
- 高清影像来自 [CIRA RAMMB-Slider](https://slider.cira.colostate.edu/)。选择 GK2A 时可并行比较向日葵影像。
- GOES-18/19 地球色同时查询 [NOAA STAR](https://www.star.nesdis.noaa.gov/GOES/)，优先使用较新的可用整图或瓦片。
- 亚太自然色模式可在设置中开启 [日本气象厅 JMA](https://www.data.jma.go.jp/mscweb/data/himawari/sat_img.php?area=fd_) 快报（日夜合成、真彩增强、红外 B13）。整图 601×601，不归档。
- 每 10 分钟自动刷新

### 卫星构图与空间站追踪

- 设置 → 壁纸位置与大小，可选全景、半球、弧面或地平线，以及模拟星空、城市坐标和天宫轨迹。图层适用于非平铺静态卫星壁纸，位置基于整盘投影估算。
- 城市坐标可以手填，点击查询会向 [Open-Meteo / GeoNames](https://open-meteo.com/en/docs/geocoding-api) 发送城市名。
- 天宫追踪使用 [CelesTrak](https://celestrak.org/) 天和核心舱轨道参数（48274）与 SGP4 推算星下点，底图来自 [Natural Earth](https://www.naturalearthdata.com/) 1:110m Land。地图显示前后各 45 分钟的轨迹。
- 检查更新通过 GitHub Releases 查询正式版，确认后校验更新包并重启，旧版备份为 .exe.bak。

### CIRA 波段与图层

卫星影像 → 选择卫星 → 产品与叠加图层（Overlay）。选择底图，点击「添加图层」可叠加两种产品，分别调节不透明度。可按产品代码、名称或波段搜索。选择向日葵后可一键套用地球色 + 吹雪 + 云掩膜。点击「应用并获取」预览，再点「设为壁纸」绑定自动刷新。

产品目录依据 [CIRA SLIDER](https://slider.cira.colostate.edu/) 2026-12-30 配置，按卫星和区域筛选。JPSS（NOAA-20 / NOAA-21）可选北半球、南半球、美国本土或阿拉斯加，按过境更新，部分区域可能无覆盖。图层使用各产品最近时间列表中的最新共同观测，未找到时请更换产品。自定义组合不会写入原始卫星归档。

### 数据源管理中心

打开「卫星影像 → 数据源管理中心」，按区域筛选或按延迟、分辨率、响应时间排序。面板打开时每分钟查询时间列表，延迟按观测时刻计算，响应时间只统计查询耗时。橙色表示观测已超过或达到 60 分钟。查询成功不保证图片完整。

- 亚太高清优先：比较向日葵与 GK2A 同配色的高清图，不使用低清快报。
- 亚太实时优先：比较双星自然色和设置中所选的 JMA 快报。即使常规备用开关关闭也会查询快报，601×601 的快报不归档。
- 单独锁定：只使用所选来源和产品，失败时保留桌面。更换卫星或配色将恢复自动，调整分辨率保留锁定。
- 恢复自动择新：按当前卫星、配色与设置中的备用选项决定可用来源。

切换后自动获取预览。确认画面后点击「设为壁纸」绑定桌面，开启自动刷新后按所选策略更新。

### ☀ 太阳观测模式
- 数据来源：**NASA SDO** (Solar Dynamics Observatory)
- 多波段支持：304 Å (色球层)、171 Å (日冕)、连续光球 (太阳黑子)、带磁场线叠加
- 约每 15-60 分钟更新一张

### ⏱ 时间流逝 / 动态壁纸
- 卫星影像自动归档与回填，按日期回放（GK2A 单日可达 80+ 帧）
- **动态壁纸**：嵌入桌面 WorkerW 层，桌面图标正常可见、不被遮挡
- 支持 GIF / MP4 导出，预览 4 FPS，默认导出 10 FPS

### 🖼 壁纸设置
- 支持多种壁纸样式：居中、平铺、拉伸、适应、填充
- 可选水印显示来源和时间。卫星使用观测时间，SDO 显示获取时间，APOD 显示发布日期
- Windows 注册表控制壁纸样式

### ⚡ 后台运行
- 点击标题栏的「−」或关闭弹窗中的「最小化到系统托盘」，主窗口从任务栏收起。启动动态壁纸或勾选登录后最小化时也会使用系统托盘。
- 后台继续更新壁纸。左键单击右下角 LivingEarth 托盘图标恢复窗口，右键可显示主窗口或退出程序。如果看不到图标，请展开时钟旁的「^」。

## 系统要求

- **操作系统**: Windows 10/11
- **Python**: 3.10+
- **依赖**: `requests`, `Pillow (PIL)`, `pywebview`、`imageio-ffmpeg`（详见 `requirements.txt`）

## 安装 & 运行

### 方式一：源码运行

```bash
git clone https://github.com/suika3733/LivingEarth-Wallpaper.git
cd LivingEarth-Wallpaper

# 安装依赖
pip install -r requirements.txt

# 运行
python main.py
```

### 方式二：打包为 EXE

```bash
pip install pyinstaller
pyinstaller "LivingEarth Wallpaper.spec"
```

### 方式三：直接下载

从 [Releases](https://github.com/suika3733/LivingEarth-Wallpaper/releases) 页面下载 `LivingEarth-Wallpaper.exe`，双击运行，无需安装。

> 首次启动会自动获取近期 NASA APOD 元数据，图片按需下载。

## 项目结构

```
├── main.py              # 主程序入口 (pywebview 窗口)
├── backend.py           # 后端 API (前后端桥接)
├── providers/           # 数据源提供商
│   ├── geostationary.py # 地球静止卫星 (RAMMB-Slider)
│   └── sdo.py           # NASA SDO 太阳图像
├── nasa_api.py          # NASA APOD API
├── timelapse_player.py  # 时间流逝 / 动态壁纸播放器 (WorkerW 嵌入)
├── archive.py           # 卫星影像归档
├── backfill.py          # 历史影像回填
├── export.py            # GIF / MP4 导出
├── wallpaper.py         # Windows 壁纸设置 + 水印
├── scheduler.py         # 后台调度器
├── config.py            # 配置管理
├── web/                 # 前端界面 (HTML/CSS/JS)
└── requirements.txt     # Python 依赖
```

### 数据存储

所有运行数据存储在 `%USERPROFILE%\.nasa_wallpaper\` 目录：

| 路径 | 说明 |
|------|------|
| `config.json` | 用户配置 |
| `metadata.json` | NASA APOD 元数据 |
| `cache/` | 图片缓存 |
| `cache/satellite/` | 卫星影像缓存 |
| `cache/sdo/` | SDO 太阳图像缓存 |
| `wallpaper/` | 当前壁纸副本 |
| `watermarked/` | 带水印壁纸 |

## 验证与发布

在 Windows 的项目目录执行以下检查。自检不会设置壁纸或启动桌面窗口。

~~~powershell
python -m unittest discover -s tests -v
node --check web/app.js
python -m PyInstaller --noconfirm "LivingEarth Wallpaper.spec"
$test = Start-Process .\dist\LivingEarth-Wallpaper.exe -ArgumentList "--self-test" -WindowStyle Hidden -PassThru -Wait
if ($test.ExitCode -ne 0) { throw "EXE 自检失败" }
~~~

发布工作流读取 config.py 中的 APP_VERSION 和 RELEASE_NOTES.md，仅在主分支更新发布说明或手动触发时运行。完整构建要求 imageio-ffmpeg 中的 Windows 编码器。已有标签或发布不会被覆盖。仅限本地调试时，可设置环境变量 LIVINGEARTH_SYSTEM_FFMPEG=1 并使用 PATH 中的 FFmpeg。

## 数据来源

| 数据 | 来源 |
|------|------|
| 天文图片 | [NASA APOD API](https://api.nasa.gov/) |
| 卫星影像 | [CIRA RAMMB-Slider](https://rammb-slider.cira.colostate.edu) |
| 太阳图像 | [NASA SDO](https://sdo.gsfc.nasa.gov) |

## 致谢

本项目卫星数据源架构基于 [lennart-rth/Live-Earth-Wallpapers](https://github.com/lennart-rth/Live-Earth-Wallpapers) (GPL v3)。

## License

MIT License — 详见 [LICENSE](LICENSE) 文件。
