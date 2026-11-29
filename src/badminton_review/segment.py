"""回合（每一分）切割：主场内球员运动量 + 音频击球声。

做法：
1. 合并整图检测和远端放大检测（同一个人去重），只保留脚点在主场选区内的人。
2. 相邻采样帧之间按最近距离匹配，速度用“身高/秒”计量，远近端可比。
3. 每个时刻取最快的 4 个人速度之和作为运动量，平滑后用双阈值切出活跃段。
4. 音频击球声作为辅助：活跃段内要有足够的击球声才算一分。
5. 合并间隔很短的段，丢掉太短的段，前后各留一点余量（发球准备、球落地）。
所有阈值在 SegmentParams 里，按开发集调。
"""
from __future__ import annotations

import csv
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from matplotlib.path import Path as MplPath
from scipy.ndimage import median_filter, uniform_filter1d
from scipy.optimize import linear_sum_assignment

from .paths import CONFIGS_DIR, LABELS_DIR, ROOT, output_dir


@dataclass
class SegmentParams:
    on_threshold: float = 1.0       # 运动量高于它开始一段（身高/秒，4 人之和）
    off_threshold: float = 0.55     # 低于它结束一段
    smooth_s: float = 1.0           # 运动量平滑窗口
    merge_gap_s: float = 2.0        # 两段间隔小于它就合并
    min_duration_s: float = 3.0     # 短于它的段丢掉
    min_hits: int = 2               # 段内至少几次击球声（音频不可用时忽略）
    hit_strength: float = 8.0       # 计入的击球声强度下限
    pad_start_s: float = 1.5        # 起点往前留（发球准备）
    pad_end_s: float = 1.0          # 终点往后留（球落地）
    max_speed: float = 6.0          # 单人速度上限，超过视为匹配错误
    lag_s: float = 0.5              # 计算位移的时间间隔
    dedupe_iou: float = 0.5


@dataclass
class Signals:
    t: np.ndarray
    motion: np.ndarray
    motion_smooth: np.ndarray
    people: np.ndarray
    hit_times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    hit_strength: np.ndarray = field(default_factory=lambda: np.zeros(0))


def load_roi(video_id: str) -> np.ndarray:
    data = json.loads((CONFIGS_DIR / f"{video_id}_roi.json").read_text(encoding="utf-8"))
    return np.array(data["polygon_px"], dtype=float)


def _load_persons(path: Path) -> np.ndarray:
    """返回 N×8 数组：t, x1, y1, x2, y2, conf, foot_x, foot_y"""
    if not path.exists():
        return np.zeros((0, 8))
    arr = np.genfromtxt(path, delimiter=",", skip_header=1, usecols=(0, 2, 3, 4, 5, 6, 7, 8))
    return arr.reshape(-1, 8)


def _iou(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    x1 = np.maximum(a[:, None, 0], b[None, :, 0]); y1 = np.maximum(a[:, None, 1], b[None, :, 1])
    x2 = np.minimum(a[:, None, 2], b[None, :, 2]); y2 = np.minimum(a[:, None, 3], b[None, :, 3])
    inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
    area_a = (a[:, 2] - a[:, 0]) * (a[:, 3] - a[:, 1]); area_b = (b[:, 2] - b[:, 0]) * (b[:, 3] - b[:, 1])
    return inter / (area_a[:, None] + area_b[None, :] - inter + 1e-9)


def load_people_in_court(video_id: str, params: SegmentParams) -> dict[float, np.ndarray]:
    """按采样时刻分组，返回 {t: M×4 数组 (foot_x, foot_y, height, conf)}，只含主场选区内的人。"""
    out = output_dir(video_id)
    main = _load_persons(out / "persons.csv")
    far = _load_persons(out / "persons_far.csv")
    roi = MplPath(load_roi(video_id))
    groups: dict[float, list[np.ndarray]] = {}
    for arr in (main, far):
        for t in np.unique(arr[:, 0]):
            groups.setdefault(round(float(t), 3), []).append(arr[arr[:, 0] == t])
    result = {}
    for t, parts in groups.items():
        det = np.vstack(parts)
        det = det[np.argsort(-det[:, 5])]
        keep = []
        for i in range(len(det)):
            if keep and _iou(det[i:i + 1, 1:5], det[keep, 1:5]).max() > params.dedupe_iou:
                continue
            keep.append(i)
        det = det[keep]
        inside = roi.contains_points(det[:, 6:8]) if len(det) else np.zeros(0, bool)
        det = det[inside]
        result[t] = np.c_[det[:, 6], det[:, 7], det[:, 4] - det[:, 2], det[:, 5]]
    return dict(sorted(result.items()))


def compute_signals(video_id: str, params: SegmentParams, use_audio: bool = True) -> Signals:
    people = load_people_in_court(video_id, params)
    ts = np.array(list(people.keys()))
    frames = list(people.values())
    motion = np.zeros(len(ts))
    counts = np.array([len(f) for f in frames])
    step0 = np.median(np.diff(ts)) if len(ts) > 1 else 0.1
    lag = max(1, int(round(params.lag_s / step0)))  # 隔 lag 帧算位移，压低关键点抖动
    for i in range(lag, len(ts)):
        a, b = frames[i - lag], frames[i]
        dt = ts[i] - ts[i - lag]
        if len(a) == 0 or len(b) == 0 or dt <= 0:
            continue
        h = (a[:, None, 2] + b[None, :, 2]) / 2
        dist = np.hypot(a[:, None, 0] - b[None, :, 0], a[:, None, 1] - b[None, :, 1]) / h
        r, c = linear_sum_assignment(dist)
        speeds = dist[r, c] / dt
        speeds = speeds[speeds <= params.max_speed]
        motion[i] = np.sort(speeds)[::-1][:4].sum()
    step = np.median(np.diff(ts)) if len(ts) > 1 else 0.1
    win = max(1, int(round(params.smooth_s / step)))
    smooth = uniform_filter1d(median_filter(motion, size=max(3, win // 2 * 2 + 1)), size=win)
    sig = Signals(t=ts, motion=motion, motion_smooth=smooth, people=counts)
    if use_audio:
        try:
            from .audio import detect_hits
            hits = detect_hits(video_id)
            sig.hit_times, sig.hit_strength = hits["hit_times"], hits["hit_strength"]
        except Exception as exc:  # 没有音轨等情况
            print(f"[segment] 音频不可用，只用运动量：{exc}")
    return sig


def find_segments(sig: Signals, params: SegmentParams, duration: float) -> list[dict]:
    t, x = sig.t, sig.motion_smooth
    raw = []
    active, start = False, 0.0
    for ti, xi in zip(t, x):
        if not active and xi >= params.on_threshold:
            active, start = True, ti
        elif active and xi < params.off_threshold:
            active = False
            raw.append([start, ti])
    if active:
        raw.append([start, t[-1]])
    merged: list[list[float]] = []
    for s, e in raw:
        if merged and s - merged[-1][1] < params.merge_gap_s:
            merged[-1][1] = e
        else:
            merged.append([s, e])
    segments = []
    strong = sig.hit_times[sig.hit_strength >= params.hit_strength] if len(sig.hit_times) else None
    for s, e in merged:
        if e - s < params.min_duration_s:
            continue
        n_hits = int(((strong >= s) & (strong <= e)).sum()) if strong is not None else None
        if n_hits is not None and n_hits < params.min_hits:
            continue
        m = (t >= s) & (t <= e)
        segments.append({
            "start_s": round(max(0.0, s - params.pad_start_s), 2),
            "end_s": round(min(duration, e + params.pad_end_s), 2),
            "core_start_s": round(float(s), 2), "core_end_s": round(float(e), 2),
            "hits": n_hits, "mean_motion": round(float(x[m].mean()), 2), "source": "auto",
        })
    for i in range(1, len(segments)):  # 余量导致重叠时从中间分开
        prev, cur = segments[i - 1], segments[i]
        if cur["start_s"] < prev["end_s"]:
            mid = round((prev["core_end_s"] + cur["core_start_s"]) / 2, 2)
            prev["end_s"], cur["start_s"] = mid, mid
    for i, seg in enumerate(segments, 1):
        seg["id"] = i
    return segments


def save_segments(video_id: str, segments: list[dict], params: SegmentParams, duration: float) -> Path:
    total = sum(s["end_s"] - s["start_s"] for s in segments)
    data = {
        "video_id": video_id, "duration_s": round(duration, 2), "params": asdict(params),
        "summary": {"segments": len(segments), "kept_s": round(total, 1),
                    "kept_ratio": round(total / duration, 3) if duration else None},
        "segments": segments,
    }
    path = output_dir(video_id) / "segments.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def merged_segments(video_id: str) -> dict:
    """合并人工核对结果和最新的自动结果。

    labels/<编号>_segments.json 里的 reviewed_until（秒）表示“人工已核对到这个时刻”：
    - 起点早于它的回合用人工结果（含已删除标记）
    - 起点不早于它的回合用 outputs/<编号>/segments.json 的最新自动结果
    没有 reviewed_until 的旧文件按“整段都已核对”处理。
    返回和 segments.json 同结构的 dict，另加 reviewed_until、sources。
    """
    auto_path = output_dir(video_id) / "segments.json"
    manual_path = LABELS_DIR / f"{video_id}_segments.json"
    auto = json.loads(auto_path.read_text(encoding="utf-8")) if auto_path.exists() else None
    if not manual_path.exists():
        if auto is None:
            raise FileNotFoundError(f"还没有切片结果，先运行 .\\run.bat segment {video_id}")
        return {**auto, "reviewed_until": 0.0, "sources": [auto_path.relative_to(ROOT).as_posix()]}
    manual = json.loads(manual_path.read_text(encoding="utf-8"))
    until = manual.get("reviewed_until")
    if until is None or auto is None:
        return {**manual, "reviewed_until": until, "sources": [manual_path.relative_to(ROOT).as_posix()]}
    segs = [s for s in manual["segments"] if s["start_s"] < until]
    segs += [{**s, "source": s.get("source", "auto")} for s in auto["segments"] if s["start_s"] >= until]
    segs.sort(key=lambda s: s["start_s"])
    for i, s in enumerate(segs, 1):
        s["id"] = i
    out = {**auto, **{k: v for k, v in manual.items() if k != "segments"}, "segments": segs}
    out["sources"] = [manual_path.relative_to(ROOT).as_posix(), auto_path.relative_to(ROOT).as_posix()]
    return out


def load_final_segments(video_id: str) -> list[dict]:
    """导出用：合并后去掉已删除的回合。"""
    return [s for s in merged_segments(video_id)["segments"] if not s.get("deleted")]


def save_signals_csv(video_id: str, sig: Signals) -> Path:
    path = output_dir(video_id) / "signals.csv"
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["t", "people_in_court", "motion", "motion_smooth"])
        for row in zip(sig.t, sig.people, sig.motion, sig.motion_smooth):
            w.writerow([f"{row[0]:.3f}", int(row[1]), f"{row[2]:.3f}", f"{row[3]:.3f}"])
    return path
