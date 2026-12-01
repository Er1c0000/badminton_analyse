"""本场的球轨迹：从 TrackNet 每帧所有候选点（shuttle_blobs.csv）里挑出本场正在打的那个球。

TrackNet 每帧只留最大一块时，画面里有好几个球（邻场的、地上的）就会在它们之间来回跳。这里：
1. 去掉静止的点：同一位置（±STATIC_PX）在前后 STATIC_WIN 秒里出现超过 STATIC_FRAC 的帧（地上的球、灯）。
2. 多目标连线：按匀速预测下一帧的位置，匈牙利匹配，把候选点连成一段段小轨迹（可以同时跟好几个球）。
3. 只留本场上空的轨迹：场地外框投到画面上，再按人的身高往上推出“本场上空”的多边形；
   轨迹大部分点在里面、而且真的在动（总位移够大）才留下。
4. 每帧在留下的轨迹里取一个点（多条重叠时取更长的那条），得到一条干净的球路。
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .paths import output_dir


@dataclass
class TrackParams:
    min_peak: float = 0.5        # 候选点热力图峰值下限
    static_px: float = 6.0       # 静止点：位置相差不到这么多像素
    static_win_s: float = 0.5    # 在前后这么长时间里
    static_frac: float = 0.6     # 出现超过这个比例的帧
    gate_px: float = 35.0        # 匹配门限：预测位置附近多少像素
    gate_speed: float = 0.6      # 门限随速度放大：+ 速度（像素/帧）× 这个系数
    new_gate_px: float = 90.0    # 新轨迹第二个点离第一个点最多多远（还不知道速度）
    max_miss: int = 3            # 连续几帧没匹配上就结束这条轨迹
    min_len: int = 5             # 轨迹至少几个点
    min_travel_px: float = 40.0  # 轨迹总位移至少多少像素（真的在飞）
    in_air_frac: float = 0.7     # 至少这个比例的点在本场上空
    air_height_m: float = 7.0    # “本场上空”往上推多高（米）
    stitch_gap: int = 8          # 接续：前一段结束后这么多帧内开始的后一段
    stitch_px: float = 40.0      # 后一段起点离前一段的延长线不超过这么多像素（+ 速度 × 间隔 × 0.8）
    stitch_deg: float = 45.0     # 前后两段飞行方向夹角小于这个才算同一次飞行


def blobs_path(video_id: str) -> Path:
    return output_dir(video_id) / "shuttle_blobs.csv"


def load_blobs(video_id: str, t0: float = -1, t1: float = 1e9) -> tuple[dict[int, np.ndarray], dict[int, float]]:
    """{帧号: N×3 数组 (x, y, peak)}，{帧号: 时间}，只取 [t0, t1] 之间的帧。"""
    frames: dict[int, list] = {}
    times: dict[int, float] = {}
    with blobs_path(video_id).open(encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            t = float(r["timestamp_s"])
            if t < t0 or t > t1:
                continue
            f = int(r["frame_index"])
            times[f] = t
            frames.setdefault(f, []).append((float(r["x"]), float(r["y"]), float(r["peak"])))
    return {f: np.array(v) for f, v in frames.items()}, times


def remove_static(frames: dict[int, np.ndarray], fps: float, p: TrackParams) -> dict[int, np.ndarray]:
    """去掉静止的点（地上的球、灯）：同一位置在前后 static_win_s 秒里出现的帧数比例超过 static_frac。"""
    keys = sorted(frames)
    win = max(1, int(round(p.static_win_s * fps)))
    out = {}
    for f in keys:
        pts = frames[f]
        if not len(pts):
            out[f] = pts; continue
        hits = np.zeros(len(pts))
        n = 0
        for g in range(f - win, f + win + 1):
            if g == f or g not in frames:
                continue
            n += 1
            q = frames[g]
            if len(q):
                d = np.hypot(pts[:, None, 0] - q[None, :, 0], pts[:, None, 1] - q[None, :, 1])
                hits += (d.min(1) <= p.static_px)
        keep = hits < p.static_frac * max(n, 1)
        out[f] = pts[keep]
    return out


def link_tracks(frames: dict[int, np.ndarray], p: TrackParams) -> list[dict]:
    """多目标连线。返回轨迹 [{"f": [帧号...], "xy": [[x, y]...], "peak": [...]}]。"""
    from scipy.optimize import linear_sum_assignment
    done, active = [], []
    for f in sorted(frames):
        pts = frames[f][frames[f][:, 2] >= p.min_peak] if len(frames[f]) else frames[f]
        # 结束太久没匹配上的
        still = []
        for tr in active:
            (done if f - tr["f"][-1] > p.max_miss else still).append(tr)
        active = still
        used = set()
        if active and len(pts):
            cost = np.full((len(active), len(pts)), 1e9)
            for i, tr in enumerate(active):
                gap = f - tr["f"][-1]
                last = np.array(tr["xy"][-1])
                if len(tr["f"]) >= 2:
                    v = (last - np.array(tr["xy"][-2])) / (tr["f"][-1] - tr["f"][-2])
                    pred, gate = last + v * gap, p.gate_px + p.gate_speed * np.hypot(*v) * gap
                else:
                    pred, gate = last, p.new_gate_px * gap
                d = np.hypot(pts[:, 0] - pred[0], pts[:, 1] - pred[1])
                cost[i] = np.where(d <= gate, d, 1e9)
            ri, ci = linear_sum_assignment(cost)
            for i, j in zip(ri, ci):
                if cost[i, j] < 1e9:
                    tr = active[i]
                    tr["f"].append(f); tr["xy"].append([float(pts[j, 0]), float(pts[j, 1])]); tr["peak"].append(float(pts[j, 2]))
                    used.add(j)
        for j in range(len(pts)):
            if j not in used:
                active.append({"f": [f], "xy": [[float(pts[j, 0]), float(pts[j, 1])]], "peak": [float(pts[j, 2])]})
    return done + active


def _end_velocity(tr: dict, head: bool) -> np.ndarray | None:
    """轨迹头（head=True）或尾的速度（像素/帧），用 3 个点估。"""
    f, xy = np.array(tr["f"]), np.array(tr["xy"])
    if len(f) < 3:
        return None
    a, b = (0, 2) if head else (-3, -1)
    return (xy[b] - xy[a]) / max(f[b] - f[a], 1)


def stitch_tracks(tracks: list[dict], p: TrackParams) -> list[dict]:
    """把同一次飞行被追踪断开的几段接起来：后一段在前一段结束后 stitch_gap 帧内开始，起点在前一段的延长线附近，
    飞行方向也一致。真正的击球会让方向明显改变，不会被接上（接上的长轨迹中间仍能看到急转弯）。"""
    tracks = sorted(tracks, key=lambda tr: tr["f"][0])
    changed = True
    while changed:
        changed = False
        ends = sorted(range(len(tracks)), key=lambda i: tracks[i]["f"][-1])
        for i in ends:
            a = tracks[i]
            if a is None:
                continue
            va = _end_velocity(a, head=False)
            if va is None:
                continue
            best, bj = None, None
            for j, b in enumerate(tracks):
                if b is None or j == i:
                    continue
                gap = b["f"][0] - a["f"][-1]
                if gap < 1 or gap > p.stitch_gap:
                    continue
                vb = _end_velocity(b, head=True)
                pred = np.array(a["xy"][-1]) + va * gap
                d = float(np.hypot(*(np.array(b["xy"][0]) - pred)))
                if d > p.stitch_px + 0.8 * float(np.hypot(*va)) * gap:
                    continue
                if vb is not None:
                    na, nb = np.hypot(*va), np.hypot(*vb)
                    if na > 1 and nb > 1 and np.degrees(np.arccos(np.clip(va @ vb / na / nb, -1, 1))) > p.stitch_deg:
                        continue
                if best is None or d < best:
                    best, bj = d, j
            if bj is not None:
                b = tracks[bj]
                a["f"] += b["f"]; a["xy"] += b["xy"]; a["peak"] += b["peak"]
                tracks[bj] = None
                changed = True
        tracks = [t for t in tracks if t is not None]
    return tracks


def air_polygon(H: np.ndarray, person_h: tuple[float, float], p: TrackParams, img_w: int = 1280, img_h: int = 720) -> np.ndarray:
    """“本场上空”：场地外框（两侧外扩 1 米、两端 2 米）投到画面上，每个点再往上推 air_height_m 米。
    往上推多少像素按人的身高估：person_h = (a, b)，脚点在画面 y 处的 1.7 米人高约 a + b·y 像素。"""
    from .court import L, W, to_image
    # 近端只外扩 0.3 米：摄像机就在近端后面，透视放大很厉害，外扩多了会投到画面外很远
    xs, ys = np.linspace(-1, W + 1, 9), np.linspace(-0.3, L + 2, 17)
    ring = ([[x, -0.3] for x in xs] + [[W + 1, y] for y in ys] + [[x, L + 2] for x in xs[::-1]] + [[-1, y] for y in ys[::-1]])
    g = to_image(H, ring)
    g = np.c_[np.clip(g[:, 0], -50, img_w + 50), np.clip(g[:, 1], -50, img_h + 50)]
    up = np.clip(person_h[0] + person_h[1] * g[:, 1], 10, None) * p.air_height_m / 1.7
    top = g - np.c_[np.zeros(len(g)), up]
    top[:, 1] = np.clip(top[:, 1], -50, None)
    from scipy.spatial import ConvexHull
    pts = np.vstack([g, top])
    return pts[ConvexHull(pts).vertices]


def person_height_model(video_id: str) -> tuple[float, float]:
    """按脚点 y 估 1.7 米的人在画面上多高：人框高度 = a + b·foot_y（主场内的人，最小二乘）。"""
    from .segment import load_people_in_court
    from .tune import _base_params
    rows = [r for d in load_people_in_court(video_id, _base_params(video_id), full=True).values() for r in d]
    arr = np.array(rows)[::5]
    hh, fy = arr[:, 4] - arr[:, 2], arr[:, 7]
    b, a = np.polyfit(fy, hh, 1)
    return float(a), float(b)


def select_tracks(tracks: list[dict], poly: np.ndarray, p: TrackParams) -> list[dict]:
    from matplotlib.path import Path as MplPath
    mp = MplPath(poly)
    keep = []
    for tr in tracks:
        if len(tr["f"]) < p.min_len:
            continue
        xy = np.array(tr["xy"])
        if np.hypot(*(xy.max(0) - xy.min(0))) < p.min_travel_px:
            continue
        if mp.contains_points(xy).mean() < p.in_air_frac:
            continue
        keep.append(tr)
    return keep


def merge_tracks(tracks: list[dict]) -> dict[int, tuple[float, float, int]]:
    """每帧取一个点：{帧号: (x, y, 轨迹序号)}，多条重叠时取更长的那条。"""
    out: dict[int, tuple[float, float, int]] = {}
    for k, tr in sorted(enumerate(tracks), key=lambda kv: len(kv[1]["f"])):
        for f, (x, y) in zip(tr["f"], tr["xy"]):
            out[f] = (x, y, k)
    return dict(sorted(out.items()))
