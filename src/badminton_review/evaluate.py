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
    """标准答案：标注文件里“已核对到”之前的全部未删除回合（人工改过的和确认无误保留原样的都算）。
    旧格式文件没有 reviewed_until 时，只算人工改过的（source=manual）。"""
    data = json.loads((LABELS_DIR / f"{video_id}_segments.json").read_text(encoding="utf-8"))
    until = data.get("reviewed_until")
    if until is not None and win[1] > until + 1e-6:
        raise ValueError(f"时间窗 {win[0]:.0f}–{win[1]:.0f} 秒超出了已核对范围（到 {until:.0f} 秒），超出部分没有标准答案")
    out = []
    for s in data["segments"]:
        if s.get("deleted"):
            continue
        if until is None and s.get("source") != "manual":
            continue
        if until is not None and s["start_s"] >= until:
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


def correction_cost(truth, pred, win, tol_s: float = 1.5, min_ov: float = 0.5) -> dict:
    """估算把自动结果改成人工结果要做几次操作（按“自动 + 人工修正”的用法衡量）：
    - 漏掉一分：N 新建 + [ ] 调起止 = 3 次
    - 一段里连了 k 分：k-1 次 X 拆分；两分之间的空闲超过 tol_s 时，拆开后还要再调一个边界，各加 1 次
    - 一分被切成 k 段：k-1 次 M 合并
    - 多余的段（和任何一分重叠都不到 1 秒）：1 次 Del
    - 起点或终点偏差超过 tol_s：各 1 次 [ 或 ]
    """
    pred = [(a, b) for a, b in pred if b > win[0] and a < win[1]]
    ov = lambda a, b: max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    missed = splits = merges = deletes = bounds = 0
    for tr in truth:
        hits = [p for p in pred if ov(tr, p) >= min_ov]
        if sum(ov(tr, p) for p in hits) < 0.5 * (tr[1] - tr[0]):
            missed += 1
            continue
        merges += len(hits) - 1
        first, last = min(hits), max(hits, key=lambda p: p[1])
        # 和别的分连在一起时，拆分点由 X 决定，这一侧的边界不另算
        shared_start = any(ov(o, first) >= min_ov for o in truth if o is not tr and o[1] <= tr[0] + 0.01)
        shared_end = any(ov(o, last) >= min_ov for o in truth if o is not tr and o[0] >= tr[1] - 0.01)
        bounds += (not shared_start and abs(first[0] - tr[0]) > tol_s) + (not shared_end and abs(last[1] - tr[1]) > tol_s)
    for p in pred:
        inside = sorted(tr for tr in truth if ov(tr, p) >= min_ov)
        if len(inside) > 1:
            splits += len(inside) - 1
            # 拆开后，两分之间的空闲时间还在其中一段里，还得再调一个边界（间隔大于 tol_s 才算）
            bounds += sum(1 for a, b in zip(inside, inside[1:]) if b[0] - a[1] > tol_s)
        if all(ov(tr, p) < 1.0 for tr in truth):
            deletes += 1
    ops = missed * 3 + splits + merges + deletes + bounds
    return {"ops": ops, "missed": missed, "splits": splits, "merges": merges, "deletes": deletes, "bounds": bounds,
            "ops_per_rally": round(ops / max(1, len(truth)), 2)}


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
