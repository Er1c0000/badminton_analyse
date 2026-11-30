"""一键处理一段新视频：.\\run.bat process <编号> [--force]

按顺序：
  1. 机位检测（摄像机有没有被碰动）          outputs/<编号>/camera.json
  2. 人体检测（有显卡环境就用显卡）           outputs/<编号>/persons.csv
  3. 远端区域放大检测（只有选区配置里写了 far_crop_px 才做）  persons_far.csv
  4. 球追踪（显卡）                           outputs/<编号>/shuttle.csv
  5. 切割（要先有场地标定或主场选区）          outputs/<编号>/segments.json
某一步的输出已经存在、且比视频新，就跳过（中途断了重跑会从断的地方接着做）；--force 全部重做。
显卡步骤在 .venv-dml 里以子进程运行（结果和 CPU 版逐帧一致）；没有 .venv-dml 时人体检测退回 CPU。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import av

from .paths import CONFIGS_DIR, ROOT, output_dir, resolve_video

DML_PY = ROOT / ".venv-dml" / "Scripts" / "python.exe"


def _fmt_min(sec: float) -> str:
    return f"{sec / 60:.0f} 分钟" if sec >= 90 else f"{sec:.0f} 秒"


def _fresh(path: Path, video: Path) -> bool:
    return path.exists() and path.stat().st_mtime >= video.stat().st_mtime and path.stat().st_size > 0


def _run_dml(module: str, args: list[str]) -> None:
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
    r = subprocess.run([str(DML_PY), "-m", f"badminton_review.{module}", *args], cwd=ROOT, env=env)
    if r.returncode != 0:
        raise SystemExit(f"[处理] {module} 失败（退出码 {r.returncode}），上面有报错信息")


def process(video_id: str, force: bool = False) -> None:
    video = resolve_video(video_id)
    out = output_dir(video_id)
    with av.open(str(video)) as c:
        dur = float(c.duration / 1e6)
        frames = c.streams.video[0].frames or int(dur * 30)
    gpu = DML_PY.exists()
    roi_cfg = CONFIGS_DIR / f"{video_id}_roi.json"
    far_crop = json.loads(roi_cfg.read_text(encoding="utf-8")).get("far_crop_px") if roi_cfg.exists() else None
    calibrated = (CONFIGS_DIR / f"{video_id}_court.json").exists()

    steps = [
        ("机位检测", out / "camera.json", dur / 50, lambda: __import__("badminton_review.camera", fromlist=["detect"]).detect(video_id)),
        ("人体检测" + ("（显卡）" if gpu else "（CPU，较慢）"), out / "persons.csv", dur * 10 / (70 if gpu else 11),
         (lambda: _run_dml("detect_dml", [video_id])) if gpu else
         (lambda: __import__("badminton_review.detect", fromlist=["run_detect"]).run_detect(video_id))),
    ]
    if far_crop:
        crop = ",".join(str(int(v)) for v in far_crop)
        steps.append(("远端区域放大检测" + ("（显卡）" if gpu else "（CPU）"), out / "persons_far.csv", dur * 10 / (70 if gpu else 13),
                      (lambda: _run_dml("detect_dml", [video_id, "--crop", crop, "--imgsz", "1280", "--tag", "far"])) if gpu else
                      (lambda: __import__("badminton_review.detect", fromlist=["run_detect"]).run_detect(
                          video_id, imgsz=1280, crop=tuple(far_crop), tag="far"))))
    if gpu:
        steps.append(("球追踪（显卡）", out / "shuttle.csv", frames / 250, lambda: _run_dml("tracknet_dml", [video_id])))
    else:
        print("[处理] 没有显卡环境 .venv-dml，跳过球追踪（CPU 版要 1 小时左右；建好 .venv-dml 后重新运行即可）", flush=True)

    todo = [s for s in steps if force or not _fresh(s[1], video)]
    total_est = sum(s[2] for s in todo)
    print(f"[处理] {video_id}：{dur / 60:.1f} 分钟视频，共 {len(steps)} 步，需要做 {len(todo)} 步，"
          f"预计 {_fmt_min(total_est)}" + ("" if gpu else "（没有显卡环境，全部用 CPU）"), flush=True)
    t_all = time.time()
    for k, (name, output, est, fn) in enumerate(steps, 1):
        if (name, output, est, fn) not in todo:
            print(f"[处理] 第 {k}/{len(steps)} 步 {name}：已有结果，跳过（{output.name}）", flush=True)
            continue
        print(f"\n[处理] 第 {k}/{len(steps)} 步 {name}：开始，预计 {_fmt_min(est)}", flush=True)
        t0 = time.time()
        fn()
        print(f"[处理] 第 {k}/{len(steps)} 步 {name}：完成，用时 {_fmt_min(time.time() - t0)}", flush=True)

    # 切割：要知道主场在哪
    if calibrated or roi_cfg.exists():
        print(f"\n[处理] 切割{'（用场地标定生成的选区）' if calibrated else '（用手画的主场选区）'}", flush=True)
        from .cli import main as cli_main
        cli_main(["segment", video_id])
        if calibrated:      # 近端两人身份要用场地标定分近端、远端
            print(f"
[处理] 近端两人身份（外观特征约需视频时长的 1/12）", flush=True)
            cli_main(["identity", video_id])
    else:
        print(f"\n[处理] 还没有场地标定，先不切割。请在工作台“标定”视图里标定场地，"
              f"然后运行 .\\run.bat segment {video_id}", flush=True)
    print(f"\n[处理] {video_id} 全部完成，用时 {_fmt_min(time.time() - t_all)}", flush=True)
