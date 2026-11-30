# 羽毛球双打复盘工具

自用、离线、半自动的羽毛球双打录像复盘工具。当前能做的：

- **片段切割**：自动切出每一分（发球前 1–2 秒到球落地），去掉分与分之间的空闲时间
- **工作台**：本地网页里逐分查看、连播跳过空闲、用快捷键修正每一分的起止；场地标定、俯视站位和热度图（“站位”视图）；信号、统计等视图陆续加入（见 [docs/frontend.md](docs/frontend.md)）
- **导出**：去掉空闲时间的合集视频、逐分短片、字幕

计划中的功能（球路、四人站位、阵型）见 [docs/roadmap.md](docs/roadmap.md)，开源方案的验证记录见 [docs/plan.md](docs/plan.md)。

## 环境

Windows 10、Python 3.12，只用 CPU（AMD 显卡，没有 CUDA）。

```powershell
python -m venv .venv
.venv\Scripts\pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv\Scripts\pip install -r requirements.txt
```

模型权重按 [models/README.md](models/README.md) 下载。本机开发时暂时复用 `validation/Badminton-Tracker/.venv`，`run.bat` 默认指向它。

## 打开工作台

**双击根目录的 `启动工作台.bat`**，浏览器会自动打开。黑色窗口要一直开着，关掉它工作台就停了。

- 已经开着一个工作台时再双击，会直接打开已有的那个。
- 后端代码更新后，页面顶部会出现“重启后端”按钮，点一下就好，页面不用刷新，没保存的修改也不会丢。
- 页面文件更新后，会出现“刷新页面”按钮。
- 想放到桌面：右键 `启动工作台.bat` → 发送到 → 桌面快捷方式。

## 处理一段新视频

1. 视频放进 `videos/raw/`，按 `videos/README.md` 的规则命名并登记。
2. `.\run.bat process doubles05`：一键做完机位检测、人体检测、球追踪（有显卡环境就用显卡，24 分钟的视频约 6 分钟），中途断了重跑会接着做。
3. 打开工作台，在“标定”视图里标定场地（每个机位一次，6 个以上的点，近端远端都要有）。
4. `.\run.bat segment doubles05` 切割；需要的话核对前 5 分钟后 `.\run.bat tune doubles05 --win 0 300 --save` 按这段视频调参，再切一次。
5. `.\run.bat identity doubles05`：区分每一分里近端的两个人（A、B），工作台里打开“近端 A/B”图层或“站位”视图查看。标定过的视频 `process` 会自动做这一步。

## 用法

视频放在 `videos/raw/`，命名规则见 [videos/README.md](videos/README.md)。视频编号是文件名的第一段，比如 `doubles01`。

```powershell
.\run.bat detect  doubles01                       # 人体检测（整图）
.\run.bat detect  doubles01 --crop 60,300,1000,540 --imgsz 1280 --tag far   # 远端区域放大检测
.\run.bat segment doubles01                       # 切出每一分
.\run.bat web     [doubles01]                     # 打开工作台（片段、标定、站位等视图）
.\run.bat review  doubles01                       # 直接打开工作台的片段视图，检查和修正
.\run.bat export  doubles01 [--clips]             # 导出合集视频和字幕
```

**用显卡跑（AMD / DirectML，快 6–20 倍，结果和 CPU 版逐帧一致）**：先按 `requirements-dml.txt` 建好 `.venv-dml`，再用 `tools/export_tracknet.py`、`tools/export_yolo.py` 导出模型。

```powershell
.\gpu.bat detect doubles05          # 人体检测（约 70 帧/秒）
.\gpu.bat track  doubles05          # 球追踪（约 290 帧/秒）
```

主场选区在 `configs/<编号>_roi.json`。结果写到 `outputs/<编号>/`，人工修正写到 `labels/`。这两个目录和视频都不进仓库。
