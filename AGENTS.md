# 羽毛球双打复盘工具

羽毛球双打复盘工具，自用、离线、半自动。路线见 [docs/roadmap.md](docs/roadmap.md)，开源方案的验证记录见 [docs/plan.md](docs/plan.md)，素材清单见 [videos/README.md](videos/README.md)。

## 接手时先做

- 先读 [docs/handoff.md](docs/handoff.md)，它记录当前状态、未提交改动、用户正在做的事、下一步和易踩的坑；再按需查 roadmap.md 和 plan.md。接手后运行 `git status --short`，不要只凭交接记录推断工作区现状。
- 当前进度（2026-12-02）：阶段 0–3 已完成；阶段 4 的自动击球候选与人工确认第一版已提交（`55ee3c1`），但 doubles04 留出集缺人工击球标注，尚不能验收。当前优先事项是 doubles05 的片段核对：原始自动初切在 `outputs/doubles05/segments.json`（145 段），用户正在工作台修改 `labels/doubles05_segments.json`。接手时重新读取两个文件；修正进度会变，原始初切不能当成已验收结果。
- 接下来的分析：在用户核对 doubles05 连续 2–3 分钟片段后，对比原始输出与人工修正，统计误段、漏段、起止边界和每分修正次数，再决定是否调切割参数。已知 658–663 秒是真实回合，900 秒左右有捡球误段，475–496 秒连续活动被拆开。追球短测会串到邻场，先给短回合建立人工球点参考，不直接跑整片追球。
- doubles05 的 `labels/`、`configs/` 可能正被用户编辑。只读检查可以直接做；任何会改动它们的操作都须遵守下方备份、还原、核对哈希的规则。未经用户要求不提交、推送。

## 项目范围

- 优先级：双打的**球路和跑位**排第一，动作分析排第二，球速暂缓。
- 首版的默认流程是“模型给候选，人工确认或修正”，不追求全自动。
- 自用，不考虑许可证和产品化。回家在电脑上复盘，不做手机端。
- **机位只能是斜后方**（和 doubles01、doubles02 一样，从场地一角的后方斜着拍）。正后方和正侧面都没有空间，不要再建议这两种机位。所有算法都按斜后方视角设计：不能假设四个角都在画面里，远端半场小、远端两人容易被挡，指标分近端、远端报告。
- **分析重点是近端两人**（用户这一队）的跑位和球路；远端两人只作对手位置参考，不要求分人，精度要求放低。
- 开发按 `docs/roadmap.md` 里“开发路线”一节的阶段 0–7 顺序推进。

## 环境

- Windows 10、Git Bash、Python 3.12。显卡是 AMD RX 6750 GRE，**没有 CUDA，也用不了 ROCm**。不要写依赖 `cuda` 的代码，也不要安装 CUDA 版的 torch。
- 推理优先用显卡：`.venv-dml`（onnxruntime-directml）里的 `detect_dml.py`、`tracknet_dml.py`，入口 `gpu.bat detect|track`。它们和 CPU 版逐帧验证过结果一致；改动前后处理后要重新做这种逐帧对比。CPU 版（`run.bat detect`、Badminton-Tracker）保留作对照。需要 GPU 训练时，告诉用户去租云 GPU，不在本机尝试。
- 每个子项目用自己的 venv。安装新包前先说明要装什么、装到哪个 venv。
- 长时间任务（整段视频推理）放到后台跑，先用 5 秒短片验证流程再跑全片。
- **长任务必须让用户看得到进度**，超过约 30 秒的都算长任务：
  - 代码里的长循环一律用 `badminton_review.progress.Progress`，显示进度条、百分比、已用时间、剩余时间和速度。临时写的探索脚本也要至少每 10 秒打印一次进度。
  - 启动前告诉用户在跑什么、预计要多久、日志在哪个文件。
  - 后台任务启动后，用 Monitor 把进度行推送到对话里，过滤条件要同时包含进度行和报错（Traceback、Error）。
  - 前台跑的命令如果预计超过 1 分钟，改成后台加 Monitor，不要让用户对着没有输出的界面干等。

## 目录约定

```
AGENTS.md      项目协作规则
CLAUDE.md      已停用的旧规则存档
docs/          plan.md（验证记录）、roadmap.md（开发计划）
videos/raw/    原始素材，只读
videos/clips/  剪出的短片，附 _provenance.json
configs/       球场标定等配置，按视频编号命名，如 doubles02_court.json
labels/        人工标注和修正，如 doubles02_id_fixes.json
outputs/<编号>/ 生成结果，如 outputs/doubles02/composite.mp4
src/badminton_review/  自己的代码，入口 python -m badminton_review <子命令> <编号>；server.py 是工作台后端
web/           工作台前端（原生 JS 模块，不用构建工具），方案见 docs/frontend.md
tests/         验收脚本，如 web_w1.mjs（无界面 Chrome 实际操作页面）
tools/         本地工具，如 agy_ask.py（Gemini 外部咨询）
models/        模型权重（yolo11n-pose.pt，SHA256 见 validation/Badminton-Tracker/models/pose_manifest.json）
启动工作台.bat  双击打开工作台（托管服务，页面上可一键重启后端）
run.bat        命令行入口，PowerShell 里要写成 .\run.bat segment doubles01
working/       临时文件、日志、探索图，可以随时删
validation/    第三方基线
```

- **分析逻辑放后端**：热度图、筛选、统计、站位判断、分局等所有分析数字都在 `src/badminton_review/` 里算（如 `analysis.py`），通过接口给前端；前端只负责显示和交互（画图、按播放时间查这一帧的位置）。新加分析功能也照此。接口的输入输出写在 `docs/frontend.md` 的“后端接口”一节，改接口时同步更新。目的是以后换 React 前端时只重写显示层。
- Python 环境暂时复用 `validation/Badminton-Tracker/.venv`，它已经装好 ultralytics、PyAV、numpy、scipy；需要 `PYTHONPATH=src`。依赖变多以后再建项目自己的 venv。

- 视频编号就是文件名的第一段，比如 `doubles02`。命名规则和素材清单见 `videos/README.md`，新增素材时要同步登记，包括原文件名和 SHA256。
- `videos/raw/` 里的视频不要覆盖或重新编码。改名或移动要用户同意，并更新 `videos/README.md` 和所有引用它的文档。
- `validation/Badminton-Tracker/` 是第三方仓库（提交 `34eeaea`），只用来做基线对照。**不要改它的源码**，需要的功能在我们自己的代码里重写或调用。它的 `data/*_provenance.json` 里记录的是素材改名前的路径，用 SHA256 对应。
- 根目录是 git 仓库，远程仓库是 `https://github.com/Er1c0000/badminton_analyse.git`。视频、`outputs/`、`working/`、`labels/`、模型权重和 `validation/` 都已经写进 `.gitignore`，不进仓库。只有用户要求时才提交和推送。

## 数据与坐标

- 时间一律用**原片时间戳和帧号**。短片要同时记录偏移，报告里写原片时间。
- 像素坐标的原点在左上角，以原片分辨率为准。
- 球场坐标用米：x 为横向 0–6.10（从近端看，左侧双打边线为 0），y 为纵向 0–13.40（近端底线为 0），网在 y = 6.70。
- 空中的球不能用地面单应映射到球场坐标。球路的起点和终点用击球人或接球人的脚点，或者落地点。
- 输出格式以 roadmap.md 附录里的 `shots.json` 为准，改字段时同步更新附录。
- 人工修正存成单独的文件（`labels/*_corrections.json`），**不覆盖模型原始输出**。

## 多代理协作

- Sol 主线程负责定方案、明确实现边界和验收条件、检查 diff 和测试结果，并统一向用户汇报。会话支持 Terra 子代理时，将范围明确且能独立验证的代码、脚本或测试交给 Terra 实施。方案变动、跨模块问题和验收口径由 Sol 处理。当前会话无法调度 Terra 时，由 Sol 继续执行。
- 阶段 4–6 由 Codex 修改项目文件。Gemini 仅按需提供第二意见，用 `python tools/agy_ask.py` 调用本机 Antigravity。常规开发、小修和已经确定口径的实验直接由 Codex 完成。阶段 7 如需开放 Gemini 写入独立前端目录，由用户另行决定。
  - `--mode advise` 用于产品规则或算法卡壳。提供必要的需求、约束和已核实的指标，让 Gemini 独立给出备选方案。
  - `--mode ux` 用于核心视图的布局和交互评审。由 Sol 提炼可分享的接口和界面信息，确认截图授权后可附图。
  - `--mode vision` 用于单帧或拼图排错。默认最多六张，优先拼图。像素尺寸、坐标和时间由 Sol 从本地数据核对。
- 调用前告知目的、预计用时和日志目录。确认提供给 Gemini 的文字和图片可以外发。脚本在临时目录运行 `agy`，仅复制显式选择的图片，并为本次调用配置拒写、拒绝终端等规则。保留 Codex 按次的沙箱外执行审批方式。问答日志存入被 Git 忽略的 `working/agy_logs/`。
- Sol 对照实际代码、斜后方机位、DirectML 和实测数据核查建议。若选项涉及明显的体验取舍、阶段优先级或大范围改动，先做可独立完成的部分，再请用户决定。

## 验证与报告

- 指标在 roadmap.md 里定好的样本上计算。开发集用来调参，**留出集不能用来调参**。
- 报告数字时写明分母和容差，例如“113/150 帧出点”“±3 帧内召回 85%”。
- 区分模型原始检出、插值补全和人工标注，三者不能混在一起算指标。
- 没有实际跑过的就写“未验证”，不要根据文档推断效果。
- 用户用双击 `启动工作台.bat`（`launch` 命令，launcher.py 托管服务）打开工作台。改了 `src/badminton_review/` 下的 Python 代码后，页面顶部会出现“重启后端”按钮；改了 `web/` 会出现“刷新页面”按钮。告诉用户点按钮即可，不要让用户去命令行操作。
- 测试工作台不要用 8000 端口（用户在用），用 8766、8767 等；测试 `launch` 时加 `--no-browser`，不要在用户桌面弹浏览器。
- 前端改动要在浏览器里实际验证：**只用 `bash tests/run_web_tests.sh` 运行界面测试**，它会先备份用户文件（`labels/`、`configs/doubles02_roi.json` 等），测完原样还原，再看截图。
- **界面测试只能写 doubles02（测试专用素材）的文件**，绝不读写用户正在标注的其他视频的 `labels/`、`configs/`：用户可能一边标注一边让测试跑，测试结束时的“还原”会覆盖用户在测试期间保存的内容（2026-12-01 击球、分局测试曾直接写 doubles03）。需要固定数据时在 `run_web_tests.sh` 里给 doubles02 临时生成。
- **绝不能用 `git checkout` 或直接删除来“清理”用户可能编辑过的文件**（`labels/`、`configs/`）。2026-11-29 曾因此把用户在工作台里改过的 doubles02 选区和标注清掉。任何会改动这些文件的操作，都要先备份、后还原，并核对哈希。
- 换对话或交接时更新 [docs/handoff.md](docs/handoff.md)：当前状态、未提交的改动、用户正在做的事、下一步、容易踩的坑。
- 每完成一个阶段，在 roadmap.md 里勾选进度，把实测结果和结论写进 plan.md 的验证记录。
- 汇报先写完成的结果、实测指标和用户能看到的变化。需要用户决定时，把涉及的决定、推荐选项和代价集中列出。

## 文档

- 文档用中文，写得简洁具体，结论写在前面。引用开源项目时附链接。
- 视频里有真人：**不要上传视频文件或标注**到任何外部服务，包括 GitHub。新增会产生截图或视频的目录时，要同步更新 `.gitignore`。
- 例外（用户 2026-11-30 同意）：分析需要时，可以把**少量抽出的截图**（单帧或拼图）发给 Claude API 做判断，不发整段视频。每次实验前说明要发多少张、大概花多少钱。
- Gemini 截图按次授权。发送含真人画面的单帧、拼图或工作台截图前，先告诉用户接收方是 Gemini、图片数量、用途和预计费用，并取得同意。整段视频、标注文件和原始标注内容不得通过外部咨询发送。
