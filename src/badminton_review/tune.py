"""在人工标注过的时间段上网格搜索切割参数，目标是“修正操作次数”最少。

用法：.\\run.bat tune doubles03 --win 0 300 [--exclude 起 止] [--save]
注意：调参只能用开发集（如前 5 分钟），检验要用另外标注、没参与调参的留出集。

分两步搜，避免组合爆炸：
1. 球信号参数（速度、窗口、步长上限、连续步数、运动量权重）× 一小组切割阈值
2. 取第 1 步最好的几组球信号参数，再细搜切割阈值和前后余量
起点参数取这个视频自己的 configs/<编号>_segment.json（没有就用默认值）。
"""
from __future__ import annotations

import itertools
import json
from dataclasses import asdict, replace

from .evaluate import correction_cost, evaluate, load_truth
from .paths import CONFIGS_DIR, output_dir
from .progress import Progress
from .segment import SegmentParams, compute_signals, find_segments, shuttle_activity

SIGNAL_GRID = {
    "motion_weight": [0.0, 1.0, 2.0],
    "shuttle_speed_px": [6.0, 8.0, 10.0, 12.0, 15.0],
    "shuttle_window_s": [1.0, 1.5],
    "shuttle_max_step_px": [40.0, 60.0, 90.0, 1e9],
    "shuttle_min_run": [1, 3, 4, 6],
}
COARSE_GRID = {
    "on_threshold": [4, 6, 8, 10, 12],
    "off_threshold": [2, 3, 4, 5, 6],
    "merge_gap_s": [1.5, 3.0],
}
FINE_GRID = {
    "on_threshold": [3, 4, 5, 6, 7, 8, 10, 12, 14],
    "off_threshold": [1, 2, 3, 4, 5, 6, 8],
    "merge_gap_s": [0.5, 1.0, 1.5, 2.0, 3.0],
    "pad_start_s": [1.0, 1.5, 2.0],
    "pad_end_s": [0.0, 0.5, 1.0],
}


def _base_params(video_id: str) -> SegmentParams:
    path = CONFIGS_DIR / f"{video_id}_segment.json"
    p = SegmentParams()
    if path.exists():
        p = replace(p, **{k: v for k, v in json.loads(path.read_text(encoding="utf-8"))["params"].items()
                          if k in asdict(p)})
    return p


def _combos(grid: dict) -> list[dict]:
    out = [dict(zip(grid, c)) for c in itertools.product(*grid.values())]
    return [c for c in out if "on_threshold" not in c or c["off_threshold"] < c["on_threshold"]]


def run_tune(video_id: str, win: tuple[float, float], exclude: list[tuple[float, float]], top: int = 10) -> dict:
    truth = load_truth(video_id, win, exclude)
    meta = json.loads((output_dir(video_id) / "persons_meta.json").read_text(encoding="utf-8"))
    duration = float(meta["duration_s"])
    base = _base_params(video_id)
    print("[调参] 计算球员运动量（只算一次）…", flush=True)
    sig = compute_signals(video_id, base, use_audio=False)
    shuttle_cache: dict[tuple, object] = {}

    def score(p: SegmentParams):
        key = (p.shuttle_speed_px, p.shuttle_window_s, p.shuttle_max_step_px, p.shuttle_min_run)
        if key not in shuttle_cache:
            shuttle_cache[key] = shuttle_activity(video_id, p, sig.t)
        sig.shuttle = shuttle_cache[key]
        sig.activity = sig.shuttle + p.motion_weight * sig.motion_smooth
        pred = [(s["start_s"], s["end_s"]) for s in find_segments(sig, p, duration)]
        cost = correction_cost(truth, pred, win)
        return cost["ops"], -evaluate(truth, pred, win)["time_precision"], cost

    # 第 1 步：球信号参数
    sig_combos, coarse = _combos(SIGNAL_GRID), _combos(COARSE_GRID)
    bar = Progress(f"调参 {video_id} 第 1 步（球信号）", len(sig_combos) * len(coarse), unit="组", rate_unit="组/秒")
    stage1, done = [], 0
    for sc in sig_combos:
        best = None
        for cc in coarse:
            p = replace(base, **sc, **cc)
            r = score(p)
            if best is None or r[:2] < best[0][:2]:
                best = (r, p)
            done += 1
        bar.update(done)
        stage1.append(best)
    bar.finish()
    stage1.sort(key=lambda b: b[0][:2])
    seeds = [b[1] for b in stage1[:5]]

    # 第 2 步：在最好的 5 组球信号参数上细搜切割阈值和余量
    fine = _combos(FINE_GRID)
    bar = Progress(f"调参 {video_id} 第 2 步（切割阈值）", len(seeds) * len(fine), unit="组", rate_unit="组/秒")
    results, done = [], 0
    for sp in seeds:
        for fc in fine:
            p = replace(sp, **fc)
            ops, negprec, cost = score(p)
            results.append((ops, negprec, p, cost))
            done += 1
            if done % 200 == 0:
                bar.update(done)
    bar.finish()
    results.sort(key=lambda r: (r[0], r[1]))
    keys = [*SIGNAL_GRID, *FINE_GRID]
    manual = correction_cost(truth, [], win)["ops"]
    print(f"\n标注 {len(truth)} 分，时间窗 {win[0]:.0f}–{win[1]:.0f} 秒，全部手动 {manual} 次。修正操作最少的 {top} 组：")
    for ops, negprec, p, cost in results[:top]:
        print(f"  操作 {ops:3d}（漏 {cost['missed']} 拆 {cost['splits']} 并 {cost['merges']} 删 {cost['deletes']} 边界 {cost['bounds']}"
              f"，时间精确率 {-negprec:.0%}）  {{{', '.join(f'{k}={getattr(p, k):g}' for k in keys)}}}")
    return {"best": asdict(results[0][2]), "cost": results[0][3], "truth_rallies": len(truth), "manual_ops": manual}
