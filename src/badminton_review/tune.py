"""在人工标注过的时间段上网格搜索切割参数，目标是“修正操作次数”最少。

用法：.\\run.bat tune doubles01 --win 0 300
注意：调参只能用开发集（如前 5 分钟），检验要用另外标注、没参与调参的留出集。
"""
from __future__ import annotations

import itertools
import json
from dataclasses import asdict, replace

from .evaluate import correction_cost, evaluate, load_truth
from .paths import output_dir
from .progress import Progress
from .segment import SegmentParams, compute_signals, find_segments, shuttle_activity

GRID = {
    "on_threshold": [3, 4, 5, 6, 8, 10],
    "off_threshold": [1, 2, 3, 4, 5],
    "merge_gap_s": [0.5, 1.0, 1.5, 2.0, 3.0],
    "pad_start_s": [1.0, 1.5, 2.0],
    "pad_end_s": [0.0, 0.5, 1.0],
}
SIGNAL_GRID = {"motion_weight": [0.0, 1.0, 2.0], "shuttle_speed_px": [5.0, 8.0], "shuttle_window_s": [1.0, 1.5]}


def run_tune(video_id: str, win: tuple[float, float], exclude: list[tuple[float, float]], top: int = 10) -> dict:
    truth = load_truth(video_id, win, exclude)
    meta = json.loads((output_dir(video_id) / "persons_meta.json").read_text(encoding="utf-8"))
    duration = float(meta["duration_s"])
    sig_combos = list(itertools.product(*SIGNAL_GRID.values()))
    seg_combos = [c for c in itertools.product(*GRID.values()) if c[1] < c[0]]
    print("[调参] 计算球员运动量（只算一次）…", flush=True)
    sig = compute_signals(video_id, SegmentParams(), use_audio=False)
    shuttle_cache: dict[tuple, object] = {}
    bar = Progress(f"调参 {video_id}", len(sig_combos) * len(seg_combos), unit="组", rate_unit="组/秒")
    results, done = [], 0
    for sc in sig_combos:
        base = replace(SegmentParams(), **dict(zip(SIGNAL_GRID, sc)))
        key = (base.shuttle_speed_px, base.shuttle_window_s)
        if key not in shuttle_cache:
            shuttle_cache[key] = shuttle_activity(video_id, base, sig.t)
        sig.shuttle = shuttle_cache[key]
        sig.activity = sig.shuttle + base.motion_weight * sig.motion_smooth
        for c in seg_combos:
            p = replace(base, **dict(zip(GRID, c)))
            pred = [(s["start_s"], s["end_s"]) for s in find_segments(sig, p, duration)]
            cost = correction_cost(truth, pred, win)
            results.append((cost["ops"], -evaluate(truth, pred, win)["time_precision"], p, cost))
            done += 1
            bar.update(done)
    bar.finish()
    results.sort(key=lambda r: (r[0], r[1]))
    print(f"\n标注 {len(truth)} 分，时间窗 {win[0]:.0f}–{win[1]:.0f} 秒。修正操作最少的 {top} 组：")
    for ops, _, p, cost in results[:top]:
        keys = {k: getattr(p, k) for k in [*SIGNAL_GRID, *GRID]}
        print(f"  操作 {ops:3d}（漏 {cost['missed']} 拆 {cost['splits']} 并 {cost['merges']} 删 {cost['deletes']} 边界 {cost['bounds']}）  {keys}")
    best = results[0][2]
    return {"best": asdict(best), "cost": results[0][3], "truth_rallies": len(truth)}
