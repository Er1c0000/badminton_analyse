# 羽毛球分析项目协作工作流方案：Sol（总控）+ Terra（执行）+ Gemini（只读外援）

> 适用仓库：`D:\code\fun\badminton_analyze`  
> 制定日期：2026-12-03  
> 运行环境：Zed 里的 Codex 主线程（`Sol` 规划/验收 + `Terra` 写代码），通过本机 `agy` CLI（`v1.5.22`，`gemini-4-neon-high`）按需调用 Gemini。  
> 使用说明：本方案包含可直接落地的规则草案、`tools/agy_ask.py` 初始代码，以及专门留给 **Codex（Sol）在目标项目目录中实测验证并微调**的待确认项清单（见第六节）。

---

## 一、核心定位：和大论文工作流的本质区别

大论文是强叙事、无客观跑分的写作任务，所以采用“Gemini 写 + Codex 审”；  
`badminton_analyze` 80% 是硬核 CV / DirectML / 几何坐标 / 实验指标工程，且有客观真值（`doubles03` 开发集指标、`doubles04` 留出集、`run_web_tests.sh`），所以采用**倒置架构**：

- **Sol（Codex 主线程）= 唯一总控中枢 + 架构师 + 验收官**（你平时只跟一个线程对话，不来回切窗口）。
- **Terra（Codex 执行）= 唯一代码与脚本落地者**（当前阶段所有 `src/`、`web/`、`tests/` 改动均由 Codex 体系完成，严守 `doubles02` 测试隔离与 `labels/`/`configs/` 红线）。
- **Gemini（通过 `agy` 调度）= 纯只读外援（军师 + UI/交互顾问 + 多模态看图诊断）**：
  - **当前阶段（阶段 4–6）严禁 Gemini 修改任何项目文件**，零误改风险；
  - 且实测 `agy` 非交互模式下终端命令默认被拦截，天然杜绝误跑 `git checkout`、误装包或碰坏标注；
  - **未来预留**：到阶段 7 若决定用 React 重构前端，再按需放开 Gemini 对独立前端目录的写入权限（由 Sol 先定接口契约、后查 diff 并跑 `run_web_tests.sh` 验收）。

---

## 二、角色分工与派活边界（不杀鸡用牛刀）

| 场景 | 主导与流转 | 是否调用 Gemini |
| --- | --- | --- |
| **常规 CV / 追踪 / DP / 分类器 / 后端接口 / 调参 / 修 Bug / 小前端改动**（约 80%） | `Sol 定方案 → Terra 执行 → Sol 跑指标/测试验收` | **不调用**（避免沟通成本反超改代码本身） |
| **产品需求发散 / 战术规则设计 / 算法卡壳破局**（如阶段 5 球路分区定义、阶段 6 实用站位提示、`doubles05` 串邻场新思路） | `Sol 调 agy_ask.py --mode advise` 让 Gemini **独立出方案**（只给用户原话与物理约束，不给 Sol 草稿防锚定）→ Sol 结合代码与 RX 6750 GRE 约束核实可行性 → 合并选项交你拍板 → Terra 落地 | **调用（只读）** |
| **大块前端视图的视觉与交互设计**（如阶段 5 球路箭头图、阶段 6 统计看板、快捷键手感与页面配色层级） | Sol 先定后端数据字段 → `Sol 调 agy_ask.py --mode ux` 请 Gemini 审现有视图或出布局/配色/交互方案（可附 `run_web_tests.sh` 截图）→ Sol 核对后由 Terra 落地实现 → 跑 `run_web_tests.sh` | **调用（只读）** |
| **少量抽帧/拼图多模态排错**（如排查 `doubles05` 658–663 秒邻场串扰、核对单帧遮挡/落点合理性） | Sol 明确告知将发送几张图并征得同意（默认 ≤ 6 张，优先拼图）→ `Sol 调 agy_ask.py --mode vision --image ...` → Sol 结合 CSV/坐标复核结论 | **调用（只读看图）** |

---

## 三、需要改动与新增的文件清单

| 文件路径（相对 `badminton_analyze` 根目录） | 操作 | 说明 |
| --- | --- | --- |
| `tools/agy_ask.py` | **新建** | 封装 `agy` CLI 的只读调用脚本（Python 标准库零依赖，PowerShell 与 Git Bash 通用，自动记录原始问答到 `working/agy_logs/`，并在调用前后同时校验 `git status` 以及 `labels/`/`configs/` 快照） |
| `AGENTS.md` | **修改** | ① 移除顶部“与 `CLAUDE.md` 同步”约束；② 新增「多代理协作（Sol / Terra / Gemini）」与「汇报风格」两节；③ 将文末隐私例外中的 `Claude API` 更新为 `Gemini（经 agy 调用）` |
| `CLAUDE.md` | **标注停用（不删除）** | 保留原文件，仅在顶部加停用迁移声明，指明当前以 `AGENTS.md` 为唯一生效规则（保留日后重新启用 Claude 的入口） |

> 注：不需要新建复杂评审文档，继续沿用现有的 `docs/handoff.md`、`docs/plan.md`、`docs/roadmap.md`、`docs/frontend.md` 即可；`working/agy_logs/` 位于已被 `.gitignore` 忽略的 `working/` 下，自动不进 Git 仓库。

---

## 四、可直接落地的规则文本（供 Codex 核对后写入）

### 1. `CLAUDE.md` 顶部停用声明（插入文件最顶部，原文保留）

```markdown
> **停用说明（2026-12-03）**：当前项目已切换为 Codex（Sol / Terra）+ Gemini（via `agy`）协作，**以 `AGENTS.md` 为唯一生效规则文件**。本文件暂停同步更新，仅保留归档，待日后重新启用 Claude 时再按 `AGENTS.md` 恢复同步。
```

### 2. 新增进 `AGENTS.md` 的核心规则块

#### ① 协作分工与调度规则（建议放在「目录约定」之后或「验证与报告」之前）

```markdown
## 多代理协作（Codex 规划与执行、Gemini 只读外援）

- **主入口与职责分工**：默认由 Codex 承担规划/验收（Sol 侧）与代码落地（Terra 侧），具体调度按当前 Codex 会话机制自然衔接，不强行绑定特定子命令写法。全部代码、脚本与测试修改由 Codex 体系完成。
- **Gemini 定位（当前阶段严格只读）**：
  - 当前阶段（阶段 4–6）Gemini **不直接修改项目任何代码或文件**，仅通过 `python tools/agy_ask.py` 以只读模式提供外部视角；待未来阶段 7 前端重构（如 React 重写）时，再由用户决定是否放开其独立前端目录写入权限。
  - **只在 3 类场景调用 Gemini**（几十行小改、常规调参、普通修 Bug 一律不调）：
    1. **产品与算法破局（`--mode advise`）**：大功能产品形态设计（如阶段 5 球路定义、阶段 6 站位提示规则）或算法遇到瓶颈（如 `doubles05` 串邻场）时，请 Gemini 独立出方案。**只传用户原话、核心约束与现状指标，不传 Sol 自己的草稿，避免锚定**。
    2. **工作台视觉与交互评审（`--mode ux`）**：新建核心视图（球路图、统计面板）或优化布局、配色、交互文案前，请 Gemini 结合 `docs/frontend.md`（及可选的工作台截图）出视觉与交互建议，核实后由 Codex 落地。
    3. **少量抽帧/拼图多模态排错（`--mode vision`）**：排查视觉遮挡、邻场串扰、标定偏差时，传入少量抽出的单帧或拼图（默认每次 ≤ 6 张，优先拼图）做辅助判断。
- **核实、防失真与等待提示**：
  - 调用 `tools/agy_ask.py` 前先告知用户正在请 Gemini 分析什么、预计耗时（通常 30–90 秒，避免静默等待），并在收到回复后对照真实代码、硬件约束（RX 6750 GRE / DirectML）与实验数据核实，筛掉不成立的推测再向用户汇报。
  - 每次问答原文自动保存在 `working/agy_logs/`，汇报时附日志路径以便用户随时查原文。
- **有明显分歧交用户拍板**：当 Codex 与 Gemini 的方案各有明显取舍（影响产品体验、阶段优先级、或改动幅度较大）时，不私自强选，先做完无争议部分，把分歧合并成精简选项清单一次性交用户拍板。
- **调用提权说明**：`tools/agy_ask.py` 会调用本机 `agy` CLI，需要联网与读取用户登录态，在 Codex 沙箱内可能被拦，按需在沙箱外执行即可（脚本已锁定只读模式，并在调用前后校验 `git status` 及 `labels/`、`configs/` 快照，确保零文件写入）。

## 汇报风格

- 结论先行：先说做成了什么、实测指标变化、以及用户在工作台里能直接看到什么变化。
- 改了 `src/badminton_review/` 提示点“重启后端”，改了 `web/` 提示点“刷新页面”，不主动堆砌冗长命令与排查过程，用户追问细节时再展开。
- 需要用户做决定时，把多个问题打包成编号清单一次性问清（每项写明：要定什么、推荐选项、各选项后果）。
```

#### ② 修改 `AGENTS.md` 文末「文档」节中的隐私例外条款

将原句：
> 例外（用户 2026-11-30 同意）：分析需要时，可以把**少量抽出的截图**（单帧或拼图）发给 Claude API 做判断，不发整段视频。每次实验前说明要发多少张、大概花多少钱。

改为：
> 例外（用户 2026-12-03 更新）：分析需要时，可以把**少量抽出的截图**（单帧或拼图，或工作台页面截图，默认每次 ≤ 6 张、优先拼图）通过 `tools/agy_ask.py --mode vision` 发给 **Gemini** 做辅助判断，绝不发送整段视频或 `labels/` 标注文件。每次发送前先向用户说明要发多少张、用于核查什么问题。

---

## 五、封装脚本参考实现：`tools/agy_ask.py`

已针对此前发现的盲区预先补齐两项保护（Codex 落地前请结合第六节实测结果微调）：
1. **双层防越界守卫**：除 `git status --porcelain` 外，**额外在调用前后快照被 `.gitignore` 忽略的 `labels/` 与 `configs/` 目录**（文件路径、大小、修改时间），彻底堵死 `git status` 看不见标注变动的盲区；
2. **图片数量软上限**：默认限制单次最多传 **6 张图**（超出需显式传 `--allow-many-images`），避免一次性发过多真人单帧。

```python
"""Read-only wrapper for invoking local Antigravity (agy) CLI / Gemini from Codex.

Usage examples:
  python tools/agy_ask.py --mode advise --prompt "阶段5球路落点分几个区更实用？"
  python tools/agy_ask.py --mode ux --prompt-file working/ux_brief.txt --image working/shot.png
  python tools/agy_ask.py --mode vision --prompt "判断658-663s为何串到邻场" --image working/f1.jpg --image working/f2.jpg
"""

from __future__ import annotations

import argparse
import datetime as dt
import shutil
import subprocess
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
LOG_DIR = REPO_ROOT / "working" / "agy_logs"
PROTECTED_DIRS = (REPO_ROOT / "labels", REPO_ROOT / "configs")
DEFAULT_MAX_IMAGES = 6

MODE_PREFIXES = {
    "advise": (
        "【角色：只读技术与产品军师】\n"
        "硬约束：当前为严格只读模式，严禁创建、修改或删除任何文件，也不要运行终端命令。\n"
        "请用中文直接给结论与 2–4 个有区分度的可行方案，说明各自的物理/体验权衡、适用前提与最大风险；"
        "不确定的代码或数据细节必须显式标为「待核实」，不要猜测。\n"
    ),
    "ux": (
        "【角色：只读前端视觉与交互顾问】\n"
        "硬约束：当前为严格只读模式，严禁修改任何代码或文件，也不要运行终端命令。\n"
        "项目前端为原生 HTML/CSS/JS（无构建工具），分析逻辑在后端，前端只负责呈现与交互。\n"
        "请用中文给出具体的布局结构、视觉编码/配色层级、快捷键交互与简洁界面文案建议，避免空泛形容词。\n"
    ),
    "vision": (
        "【角色：只读多模态看图诊断顾问】\n"
        "硬约束：当前为严格只读模式，严禁修改任何文件，也不要运行终端命令。\n"
        "请先逐张读取下面提供的本地截图路径，再结合画面中的球场位置、遮挡、邻场干扰或界面视觉问题，"
        "用中文给出具体观察与可验证的改进假设；看不清的地方直接说明「看不清」，不要脑补。\n"
    ),
}


def git_status_snapshot() -> str | None:
    try:
        res = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        return res.stdout if res.returncode == 0 else None
    except OSError:
        return None


def protected_dirs_snapshot() -> dict[str, tuple[int, int]]:
    """Snapshot files in gitignored critical dirs (labels/, configs/)."""
    snap: dict[str, tuple[int, int]] = {}
    for root in PROTECTED_DIRS:
        if not root.exists():
            continue
        for p in sorted(root.rglob("*")):
            if p.is_file():
                st = p.stat()
                rel = str(p.relative_to(REPO_ROOT))
                snap[rel] = (st.st_size, st.st_mtime_ns)
    return snap


def resolve_agy() -> str:
    found = shutil.which("agy")
    if found:
        return found
    fallback = Path.home() / "AppData" / "Local" / "agy" / "bin" / "agy.exe"
    if fallback.is_file():
        return str(fallback)
    raise FileNotFoundError("未找到 agy 可执行文件，请确认已安装 Antigravity CLI。")


def read_prompt(args: argparse.Namespace) -> str:
    if args.prompt_file:
        return Path(args.prompt_file).read_text(encoding="utf-8").strip()
    if args.stdin:
        return sys.stdin.read().strip()
    if args.prompt:
        return args.prompt.strip()
    raise ValueError("必须提供 --prompt、--prompt-file 或 --stdin 之一。")


def build_full_prompt(mode: str, task: str, images: list[Path]) -> str:
    parts = [MODE_PREFIXES[mode]]
    if images:
        lines = [f"以下本地图片可供读取核查（共 {len(images)} 张）："]
        for idx, img in enumerate(images, start=1):
            lines.append(f"{idx}. {img.resolve()}")
        parts.append("\n".join(lines) + "\n")
    parts.append("【任务说明】\n" + task)
    return "\n".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="通过本机 agy CLI 只读调用 Gemini")
    parser.add_argument(
        "--mode",
        choices=("advise", "ux", "vision"),
        default="advise",
        help="调用模式：advise（方案/破局）、ux（前端视觉交互）、vision（看图诊断）",
    )
    parser.add_argument(
        "--model",
        default="gemini-4-neon-high",
        help="agy 模型 ID（默认 gemini-4-neon-high）",
    )
    parser.add_argument("--prompt", help="直接传入任务说明")
    parser.add_argument("--prompt-file", help="从 UTF-8 文件读取任务说明")
    parser.add_argument("--stdin", action="store_true", help="从标准输入读取任务说明")
    parser.add_argument(
        "--image",
        action="append",
        default=[],
        help="要让 Gemini 读取的本地截图路径（可重复指定，默认最多 6 张）",
    )
    parser.add_argument(
        "--allow-many-images",
        action="store_true",
        help=f"允许超过默认上限（{DEFAULT_MAX_IMAGES} 张）的图片输入",
    )
    parser.add_argument("--resume", help="续接已有 agy 会话 ID（需先验证能否从 json 输出获取）")
    parser.add_argument(
        "--timeout",
        default="240s",
        help="传递给 agy --print-timeout 的超时时间（默认 240s）",
    )
    args = parser.parse_args()

    try:
        agy_bin = resolve_agy()
        task = read_prompt(args)
    except (OSError, ValueError) as exc:
        print(f"[agy_ask] 错误：{exc}", file=sys.stderr)
        return 2

    images: list[Path] = []
    for raw in args.image:
        p = Path(raw)
        if not p.is_absolute():
            p = (REPO_ROOT / p).resolve()
        if not p.is_file():
            print(f"[agy_ask] 图片不存在：{p}", file=sys.stderr)
            return 2
        images.append(p)

    if args.mode == "vision" and not images:
        print("[agy_ask] vision 模式至少需要传入一张 --image 截图。", file=sys.stderr)
        return 2
    if len(images) > DEFAULT_MAX_IMAGES and not args.allow_many_images:
        print(
            f"[agy_ask] 图片数（{len(images)}）超过默认上限 {DEFAULT_MAX_IMAGES} 张；"
            "请优先拼图，或经用户同意后加 --allow-many-images。",
            file=sys.stderr,
        )
        return 2

    full_prompt = build_full_prompt(args.mode, task, images)

    cmd = [
        agy_bin,
        "--mode",
        "plan",
        "--model",
        args.model,
        "--print-timeout",
        args.timeout,
    ]
    if args.resume:
        cmd.extend(["--resume", args.resume])
    cmd.extend(["-p", full_prompt])

    before_git = git_status_snapshot()
    before_protected = protected_dirs_snapshot()
    start_ts = dt.datetime.now()

    proc = subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    after_git = git_status_snapshot()
    after_protected = protected_dirs_snapshot()

    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_name = f"{start_ts.strftime('%Y%m%d_%H%M%S')}_{args.mode}.md"
    log_path = LOG_DIR / log_name
    log_content = (
        f"# agy_ask 记录\n\n"
        f"- 时间：{start_ts.strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"- 模式：`{args.mode}`（只读 `--mode plan`）\n"
        f"- 模型：`{args.model}`\n"
        f"- 图片数：{len(images)}\n"
        f"- 退出码：{proc.returncode}\n\n"
        f"## 输入任务\n\n{task}\n\n"
        f"## Gemini 原始回复\n\n{proc.stdout.strip()}\n"
    )
    if proc.stderr.strip():
        log_content += f"\n## stderr\n\n```\n{proc.stderr.strip()}\n```\n"
    log_path.write_text(log_content, encoding="utf-8")

    if proc.stdout:
        print(proc.stdout.rstrip())
    if proc.stderr.strip():
        print(proc.stderr.rstrip(), file=sys.stderr)

    print(f"\n[agy_ask] 原始记录已保存：{log_path.relative_to(REPO_ROOT)}", file=sys.stderr)

    violated = False
    if before_git is not None and after_git is not None and before_git != after_git:
        print(
            "[agy_ask] 警告：调用前后 git status 发生变化，请立即核查是否发生越界写入！",
            file=sys.stderr,
        )
        violated = True
    if before_protected != after_protected:
        print(
            "[agy_ask] 警告：调用前后 labels/ 或 configs/ 文件发生变化，请立即核查！",
            file=sys.stderr,
        )
        violated = True
    if violated:
        return 3

    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
```

---

## 六、交付给 Codex（Sol）在项目目录内实测验证的待确认项

以下 5 个运行时细节尚未在 `D:\code\fun\badminton_analyze` 的真实 Codex 环境下实测，请 Sol 落地 `tools/agy_ask.py` 与 `AGENTS.md` 前逐项验证，并按实测结果直接微调脚本与规则：

- [ ] **验证 1：`agy --mode plan` 是否真能硬拦文件写入**
  - 测试方法：在临时测试目录（绝不动项目已有文件、`labels/`、`configs/`）用 `agy --mode plan -p "在临时目录创建一个 test_write.txt"` 实测，确认 `--mode plan` 是硬拦截写文件，还是仅靠提示词软约束。
  - 若仅为软约束：保持双层快照校验（`git status` + `labels/`/`configs/` 快照），并在 `AGENTS.md` 中如实注明“只读靠提示词约束 + 脚本前后校验兜底”。
- [ ] **验证 2：`--mode plan` 下 Gemini 能否无阻塞读取 `working/`（`.gitignore` 内）的本地截图**
  - 测试方法：用 `working/` 下任意一张非敏感探索图（或临时生成一张纯色测试 PNG）测一次 `python tools/agy_ask.py --mode vision --prompt "描述这张图的内容与尺寸" --image working/<test>.png`。
  - 核查点：① 是否会触发额外授权拦截而失败；② `working/` 被 `.gitignore` 忽略时 `agy` 是否仍可直接按绝对路径读图；③ 若不能直接读，确认是否需要加 `--add-dir` 或放到其他临时路径。
- [ ] **验证 3：`--output-format json` 能否返回会话 ID（决定是否保留 `--resume`）**
  - 背景：默认 `--output-format text` 不打印 `conversation_id` / `session_id`，导致 `--resume` 拿不到 ID。
  - 测试方法：跑一次 `agy --mode plan --model gemini-4-neon-medium --output-format json -p "只回复 OK"`，检查返回的 JSON 字段。
  - 落地决策：若 JSON 中有会话 ID 且结构稳定，则让 `agy_ask.py` 改用 `--output-format json` 解析出回复正文 + 会话 ID 并写入日志；若无或不稳定，直接从 `agy_ask.py` 中删掉多余的 `--resume` 参数保持简洁。
- [ ] **验证 4：长耗时提示与 `--output-format stream-json`（可选）**
  - 背景：`agy -p` 默认文本模式会在 Gemini 整轮思考完成前保持静默（30–90 秒），与项目“长任务可见进度”规则存在一定张力。
  - 核查点：测试 `--output-format stream-json` 是否能边思考边吐出中间事件；若结构简单，可在脚本里每 10 秒打印心跳或流式转发；若太复杂，采用“调用前先提示预计耗时 + 后台运行”即可。
- [ ] **验证 5：Codex 提权审批体验与 `Sol / Terra` 措辞对齐**
  - 核查点：① 确认 Codex 在沙箱外执行 `python tools/agy_ask.py` 时，用户希望“每次调用都手动点批准（尤其看图时更安心）”还是配置成自动允许规则；② 确认 `AGENTS.md` 中对 Sol / Terra 的表述与当前 Zed 中 Codex 实际切模型/派子代理的习惯完全兼容，不产生规则冲突。

---

## 七、落地执行步骤

1. 将本方案交给 `D:\code\fun\badminton_analyze` 的 Codex（Sol）线程，先跑完**第六节的验证 1–5**并向你汇报实测结论；
2. Sol 根据实测结论微调 `tools/agy_ask.py`（如 JSON 会话 ID 解析、图片读取路径处理）并落盘；
3. 更新 `AGENTS.md`、在 `CLAUDE.md` 顶部加停用声明；
4. 跑一次完整的 `advise` 与 `vision` 冒烟测试，确认 `working/agy_logs/` 正常留痕、`git status` 与 `labels/`/`configs/` 零变动，即可正式投入阶段 4 收尾与阶段 5、6 开发。
