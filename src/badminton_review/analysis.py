"""站位分析：热度图、筛选、分区占比、两人相对位置。

所有分析数字都在这里算（CLAUDE.md：分析逻辑放后端，前端只负责显示），工作台、以后的新前端、
命令行报告都用同一套结果。输入是两份已有数据：
- court_positions：每 0.1 秒一组主场内所有人的脚点（米），positions.py
- near_tracks：每一分近端 A、B 的轨迹和分局，identity.py
"""
from __future__ import annotations

import math

import numpy as np

from .court import L, NET, W
from .segment import load_final_segments

# 热度图网格（米）：和自动主场选区的外扩余量一致
X0, X1, Y0, Y1 = -0.8, W + 0.8, -0.3, L + 1.5
CELL = 0.25
NX, NY = round((X1 - X0) / CELL), round((Y1 - Y0) / CELL)

SMOOTH_SIGMA = 0.7     # 显示用的高斯平滑（格子数）；只影响 heat_smooth，原始统计 heat 不变

# 两人相对位置：A、B 连线和网的夹角 ≥ 60° 算前后站位（进攻），≤ 30° 算左右站位（防守），中间算斜线（轮转过渡）
PAIR_FB_DEG, PAIR_LR_DEG = 60.0, 30.0
FILTERS = ("all", "rally", "idle", "game", "cur")


def pair_shape(a, b) -> dict:
    """a、b 是 [t, x, y, ...]（米）。返回前后差、左右差、距离、夹角、站位类型、谁在前（y 越大越靠网）。"""
    dx, dy = abs(a[1] - b[1]), abs(a[2] - b[2])
    ang = math.degrees(math.atan2(dy, dx))         # 0° = 和网平行（并排），90° = 垂直于网（一前一后）
    kind = "fb" if ang >= PAIR_FB_DEG else "lr" if ang <= PAIR_LR_DEG else "diag"
    return {"dx": dx, "dy": dy, "dist": math.hypot(dx, dy), "ang": ang, "kind": kind, "front": "A" if a[2] > b[2] else "B"}


def pair_series(rally: dict) -> list[list]:
    """这一分 A、B 同时有点的每个时刻：[t, 类型, 距离, 前后差, 左右差, 夹角, 谁在前]。"""
    B = {p[0]: p for p in rally.get("B") or []}
    out = []
    for a in rally.get("A") or []:
        b = B.get(a[0])
        if b is None:
            continue
        s = pair_shape(a, b)
        out.append([a[0], s["kind"], round(s["dist"], 2), round(s["dy"], 2), round(s["dx"], 2), round(s["ang"]), s["front"]])
    return out


def _rally_at(items: list[dict], t: float) -> int | None:
    for i, r in enumerate(items):
        if r["start_s"] - 0.05 <= t <= r["end_s"] + 0.05:
            return i
    return None


def intervals(video_id: str, flt: str, t: float | None, tracks: dict | None) -> list[tuple[float, float]] | None:
    """筛选对应的时间段（按起点排序）；None 表示全部时间。idle 返回回合段，由调用方取反。"""
    if flt == "all":
        return None
    segs = sorted((s["start_s"], s["end_s"]) for s in load_final_segments(video_id))
    if flt in ("rally", "idle"):
        return segs
    if t is None:
        return []
    if flt == "cur":
        i = _rally_at([{"start_s": a, "end_s": b} for a, b in segs], t)
        return [segs[i]] if i is not None else []
    # game：近端身份数据里和 t 所在那一分同一局的所有分
    R = (tracks or {}).get("rallies") or []
    i = _rally_at(R, t)
    if i is None:
        return []
    g = next((g for g in tracks.get("games", []) if i in g["rallies"]), None)
    return [(R[j]["start_s"], R[j]["end_s"]) for j in g["rallies"]] if g else []


def _selector(iv, idle: bool):
    if iv is None:
        return lambda t: True
    starts = np.array([a for a, _ in iv]); ends = np.array([b for _, b in iv])

    def inside(t):
        k = np.searchsorted(starts, t, side="right") - 1
        return k >= 0 and t <= ends[k]
    return (lambda t: not inside(t)) if idle else inside


def _cell(x, y):
    gx, gy = math.floor((x - X0) / CELL), math.floor((y - Y0) / CELL)
    return gy * NX + gx if 0 <= gx < NX and 0 <= gy < NY else None


def _zone(z: dict, x: float, y: float) -> None:
    z["back" if y < NET / 3 else "mid" if y < NET * 2 / 3 else "front"] += 1
    z["left" if x < W / 2 else "right"] += 1


def _heat_max(grid: np.ndarray, dt: float) -> float:
    """色阶上限取非零格子的 98 百分位，避免几个久站的格子（比如发球位）把其余格子都压暗。"""
    nz = np.sort(grid[grid > 0])
    return float(max(nz[int(len(nz) * 0.98)], dt)) if len(nz) else 1.0


def _smooth(grid: np.ndarray) -> np.ndarray:
    """显示用：高斯平滑（σ = SMOOTH_SIGMA 格），总时长不变。"""
    from scipy.ndimage import gaussian_filter
    return gaussian_filter(grid.reshape(NY, NX), SMOOTH_SIGMA, mode="constant").ravel()


def coverage(smooth_grid: np.ndarray, shares=(0.5, 0.8)) -> dict:
    """覆盖范围：停留时间最多的格子从高到低累加，凑够总时长的 50% / 80% 时的密度门槛（画轮廓线用）和面积（平方米）。
    “80% 范围”= 这个人 80% 的时间待在这片区域里。"""
    v = np.sort(smooth_grid[smooth_grid > 0])[::-1]
    out = {}
    if not len(v):
        return {f"p{int(q * 100)}": None for q in shares} | {f"area{int(q * 100)}": 0.0 for q in shares}
    cum = np.cumsum(v) / v.sum()
    for q in shares:
        k = int(np.searchsorted(cum, q))
        lvl = float(v[min(k, len(v) - 1)])
        out[f"p{int(q * 100)}"] = round(lvl, 4)
        out[f"area{int(q * 100)}"] = round(float((smooth_grid >= lvl).sum()) * CELL * CELL, 2)
    return out


def stats(video_id: str, flt: str, t: float | None, positions: dict, tracks: dict | None) -> dict:
    """站位视图要的全部数字。positions 是 court_positions() 的结果，tracks 是 near_tracks.json（可以没有）。
    heat：热度图（格子里是停留秒数，按行排，从 y0、x0 起）：all = 主场内所有人（含远端），A、B = 近端两人，
    overlap = 两人共同区域（每格取 A、B 较小值）。heat_smooth 是高斯平滑后的同样几张，只用于显示。
    heat_max / heat_smooth_max：建议的色阶上限，AB = A、B 统一用的上限。
    coverage：A、B 的覆盖范围（50% / 80% 停留时间的轮廓门槛和面积）、两人 80% 范围的重叠面积。"""
    if flt not in FILTERS:
        raise ValueError(f"filter 只能是 {' / '.join(FILTERS)}")
    iv = intervals(video_id, flt, t, tracks)
    keep = _selector(iv, flt == "idle")
    dt = positions["dt"]
    grids = {k: np.zeros(NX * NY) for k in ("all", "A", "B")}
    zones = {"back": 0, "mid": 0, "front": 0, "left": 0, "right": 0}
    samples = two = near = 0
    for ts, pts in zip(positions["t"], positions["p"]):
        if not keep(ts):
            continue
        samples += 1
        n_near = 0
        for x, y in pts:
            c = _cell(x, y)
            if c is not None:
                grids["all"][c] += dt
            if y < NET:
                n_near += 1; near += 1; _zone(zones, x, y)
        two += n_near == 2
    person = pair = None
    if tracks and tracks.get("rallies"):
        person = {}
        for n in "AB":
            z = {"n": 0, "back": 0, "mid": 0, "front": 0, "left": 0, "right": 0}
            for r in tracks["rallies"]:
                for p in r.get(n) or []:
                    if keep(p[0]):
                        z["n"] += 1; _zone(z, p[1], p[2])
                        c = _cell(p[1], p[2])
                        if c is not None:
                            grids[n][c] += dt
            person[n] = z
        pair = {"n": 0, "fb": 0, "lr": 0, "diag": 0, "dist_sum": 0.0, "a_front": 0}
        for r in tracks["rallies"]:
            for ts, kind, dist, *_rest, front in pair_series(r):
                if keep(ts):
                    pair["n"] += 1; pair[kind] += 1; pair["dist_sum"] += dist
                    pair["a_front"] += kind == "fb" and front == "A"
        pair["dist_mean"] = round(pair["dist_sum"] / pair["n"], 2) if pair["n"] else None
        pair["dist_sum"] = round(pair["dist_sum"], 2)
    # 两人共同区域：每格取 A、B 中较小的停留时间（两人都常到的地方；不代表同时在）
    grids["overlap"] = np.minimum(grids["A"], grids["B"])
    smooth = {k: _smooth(v) for k, v in grids.items()}
    hmax = {k: round(_heat_max(v, dt), 2) for k, v in grids.items()}
    smax = {k: round(_heat_max(v, dt * 0.1), 3) for k, v in smooth.items()}
    cov = {n: coverage(smooth[n]) for n in ("A", "B")}
    if cov["A"]["p80"] is not None and cov["B"]["p80"] is not None:
        both = (smooth["A"] >= cov["A"]["p80"]) & (smooth["B"] >= cov["B"]["p80"])
        cov["overlap80"] = round(float(both.sum()) * CELL * CELL, 2)
    else:
        cov["overlap80"] = 0.0
    # A、B 统一标尺：两人用同一个上限，颜色深浅才能直接比较
    hmax["AB"] = max(hmax["A"], hmax["B"]); smax["AB"] = max(smax["A"], smax["B"])
    return {
        "video_id": video_id, "filter": flt, "t": t, "dt": dt,
        "intervals": None if iv is None else len(iv),
        "grid": {"x0": X0, "y0": Y0, "cell": CELL, "nx": NX, "ny": NY},
        "heat": {k: np.round(v, 2).tolist() for k, v in grids.items()},
        "heat_max": hmax,
        "heat_smooth": {k: np.round(v, 3).tolist() for k, v in smooth.items()},
        "heat_smooth_max": smax,
        "smooth_sigma_cells": SMOOTH_SIGMA,
        "coverage": cov,
        "samples": samples, "two": int(two), "near": near, "zones": zones,
        "person": person, "pair": pair,
        "rules": {"pair_fb_deg": PAIR_FB_DEG, "pair_lr_deg": PAIR_LR_DEG,
                  "zones": "近端半场按 y 三等分（每段约 2.23 米）：后场 / 中场 / 前场；左右按中线 x = 3.05 米"},
    }
