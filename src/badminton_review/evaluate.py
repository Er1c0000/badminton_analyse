"""用人工标注评估自动切割。

标准答案来自 labels/<编号>_segments.json 中 source=manual 且未删除的段，只在 [win_start, win_end] 内比较。
指标：
- 时间级：按 0.1 秒切片，算“打球时间”的召回率、精确率，以及保留时间占比
- 回合级：一分被自动段覆盖 ≥ 50% 算检出；自动段与任何一分重叠都不到 1 秒算误切
- 边界：检出的分，自动起点 - 人工起点、自动终点 - 人工终点的中位数和 90 分位
"""
from __future__ import annotations

import json

import numpy as np

from .paths import LABELS_DIR

STEP = 0.1


def load_truth(video_id: str, win: tuple[float, float], exclude: list[tuple[float, float]] = ()) -> list[tuple[float, float]]:
    data = json.loads((LABELS_DIR / f"{video_id}_segments.json").read_text(encoding="utf-8"))
    out = []
    for s in data["segments"]:
        if s.get("deleted") or s.get("source") != "manual":
            continue
        a, b = s["start_s"], s["end_s"]
        if b <= win[0] or a >= win[1]:
            continue
        if any(abs(a - ea) < 0.05 and abs(b - eb) < 0.05 for ea, eb in exclude):
            continue
        out.append((a, b))
    return sorted(out)


def _mask(ranges, win):
    n = int(round((win[1] - win[0]) / STEP))
    m = np.zeros(n, bool)
    for a, b in ranges:
        i, j = int((max(a, win[0]) - win[0]) / STEP), int((min(b, win[1]) - win[0]) / STEP)
        if j > i:
            m[i:j] = True
    return m


def evaluate(truth, pred, win) -> dict:
    pred = [(a, b) for a, b in pred if b > win[0] and a < win[1]]
    mt, mp = _mask(truth, win), _mask(pred, win)
    inter = (mt & mp).sum()
    detected, start_err, end_err = 0, [], []
    for a, b in truth:
        ov = [(max(0, min(b, pb) - max(a, pa)), pa, pb) for pa, pb in pred]
        cover = sum(o for o, _, _ in ov)
        if cover >= 0.5 * (b - a):
            detected += 1
            best = max(ov)
            start_err.append(best[1] - a)
            end_err.append(best[2] - b)
    false_pos = sum(1 for pa, pb in pred if all(max(0, min(b, pb) - max(a, pa)) < 1.0 for a, b in truth))
    q = lambda arr, p: round(float(np.percentile(np.abs(arr), p)), 2) if arr else None
    return {
        "truth_rallies": len(truth), "pred_segments": len(pred),
        "rally_recall": round(detected / max(1, len(truth)), 3),
        "false_segments": false_pos,
        "time_recall": round(inter / max(1, mt.sum()), 3),
        "time_precision": round(inter / max(1, mp.sum()), 3),
        "kept_ratio": round(mp.sum() / len(mp), 3), "truth_ratio": round(mt.sum() / len(mt), 3),
        "start_err_med": q(start_err, 50), "start_err_p90": q(start_err, 90),
        "end_err_med": q(end_err, 50), "end_err_p90": q(end_err, 90),
        "start_bias": round(float(np.median(start_err)), 2) if start_err else None,
        "end_bias": round(float(np.median(end_err)), 2) if end_err else None,
    }
