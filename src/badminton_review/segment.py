"""回合（每一分）切割：球轨迹为主，球员运动量为辅，音频击球声可选。

做法：
1. 球轨迹（有 outputs/<编号>/shuttle.csv 时）：TrackNet 原始检出的球点里，只算落在“主场上空选区”
   （configs/<编号>_roi.json 的 air_polygon_px）里、且相邻帧位移大于 shuttle_speed_px 的帧，
   统计每秒有几帧“球在主场上空快速飞”。前 5 分钟验证：这个信号区分打球和空闲的 AUC 约 0.84。
2. 球员运动量：合并整图检测和远端放大检测，只保留脚点在主场选区内的人；隔 lag_s 秒匹配位移，
   按“身高/秒”计量，取最快 4 人之和。单独使用时 AUC 只有约 0.57，所以只作辅助（motion_weight）。
3. 活动度 = 球信号 + motion_weight × 运动量，用双阈值切出活跃段。
4. 合并间隔很短的段，丢掉太短的段，前后各留余量（发球准备、球落地）。
所有阈值在 SegmentParams 里，按开发集调。没有球轨迹时退回只用运动量（旧行为，阈值要另外设）。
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
    # 双阈值作用在“活动度”上：有球轨迹时单位是“每秒快速飞行帧数”(0–30) + 运动量加权
    on_threshold: float = 6.0       # 活动度高于它开始一段
    off_threshold: float = 3.0      # 低于它结束一段
    smooth_s: float = 1.0           # 运动量平滑窗口
    merge_gap_s: float = 2.0        # 两段间隔小于它就合并
    min_duration_s: float = 2.0     # 短于它的段丢掉
    min_hits: int = 0               # 段内至少几次击球声（多场地录像里声音没用，默认不检查）
    hit_strength: float = 8.0       # 计入的击球声强度下限
    pad_start_s: float = 1.5        # 起点往前留（发球准备）
    pad_end_s: float = 0.5          # 终点往后留（球落地）
    max_speed: float = 6.0          # 单人速度上限，超过视为匹配错误
    lag_s: float = 0.5              # 计算位移的时间间隔
    dedupe_iou: float = 0.5
    bottom_cut_px: float = 3.0      # 人框底边离画面下沿不到这么多像素，视为脚出画、丢掉
    shuttle_speed_px: float = 8.0   # 球相邻帧位移超过它（原图像素）算“快速飞”
    shuttle_window_s: float = 1.5   # 统计球信号的滑动窗口
    shuttle_max_step_px: float = 1e9  # 相邻帧步长上限，超过视为跳到了别的球（默认不限，即原始规则）
    shuttle_min_run: int = 1        # 至少连续几步合理才算飞行（默认 1，即原始规则）
    motion_weight: float = 0.0      # 运动量的权重（0 = 只用球）
    # 短回合找回：短于 min_duration_s 的段，出球前像发球（满 4 人、已静止）就保留
    rescue_short: bool = True
    rescue_min_s: float = 0.3       # 再短的就当噪声
    serve_full_ratio: float = 0.8   # 出球前 1.5 秒里主场满 4 人的时间比例下限
    serve_still_motion: float = 0.6 # 四人总运动量低于它算“静止”
    serve_still_s: float = 0.5      # 出球前至少静止多久


@dataclass
class Signals:
    t: np.ndarray
    motion: np.ndarray
    motion_smooth: np.ndarray
    people: np.ndarray
    shuttle: np.ndarray | None = None      # 每秒在主场上空快速飞的帧数，对齐到 t
    activity: np.ndarray | None = None     # 切割用的活动度
    hit_times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    hit_strength: np.ndarray = field(default_factory=lambda: np.zeros(0))


def _roi_config(video_id: str) -> dict:
    return json.loads((CONFIGS_DIR / f"{video_id}_roi.json").read_text(encoding="utf-8"))


def load_roi(video_id: str) -> np.ndarray:
    return np.array(_roi_config(video_id)["polygon_px"], dtype=float)


def roi_timeline(video_id: str) -> tuple[list[tuple[float, np.ndarray]], list[list[float]]]:
    """按机位稳定段返回选区：[(起始秒, 多边形), ...]（按时间排序）和“摄像机在动”的时间段。

    configs/<编号>_roi.json：polygon_px 是第一个机位段（从 0 秒起）的选区；camera_rois 里
    每项 {from_s, polygon_px} 是之后某个机位段的选区。机位段由 outputs/<编号>/camera.json 给出。"""
    from .court import court_roi, load_court
    cal = load_court(video_id)
    if cal and cal.get("segments"):
        # 有场地标定：选区由场地模型外扩一圈自动生成（比手画准，摄像机动过也只需重新标定那一段）
        timeline = [(float(s["from_s"]), np.array(court_roi(np.array(s["H"])), float))
                    for s in sorted(cal["segments"], key=lambda s: s["from_s"])]
        timeline[0] = (0.0, timeline[0][1])
    else:
        cfg = _roi_config(video_id)
        timeline = [(0.0, np.array(cfg["polygon_px"], float))]
        for item in sorted(cfg.get("camera_rois", []), key=lambda r: r["from_s"]):
            timeline.append((float(item["from_s"]), np.array(item["polygon_px"], float)))
    cam = output_dir(video_id) / "camera.json"
    unstable = json.loads(cam.read_text(encoding="utf-8")).get("unstable", []) if cam.exists() else []
    return timeline, unstable


def roi_at(timeline, unstable, t: float):
    """t 时刻用的选区；摄像机在动的时间段返回 None（这段时间的人都不算在主场内）。"""
    if any(a <= t < b for a, b in unstable):
        return None
    poly = timeline[0][1]
    for start, p in timeline:
        if t >= start:
            poly = p
    return poly


def shuttle_path(video_id: str) -> Path:
    return output_dir(video_id) / "shuttle.csv"


_SHUTTLE_CACHE: dict[tuple, tuple] = {}


def _load_shuttle(path: Path):
    """读球轨迹 CSV（按文件修改时间缓存，调参时同一个文件只读一次）。"""
    key = (str(path), path.stat().st_mtime)
    if key not in _SHUTTLE_CACHE:
        with path.open(encoding="utf-8-sig") as fh:
            rows = list(csv.DictReader(fh))
        num = lambda r, k: float(r[k]) if r.get(k) not in (None, "", "nan") else np.nan
        t = np.array([float(r["timestamp_s"]) for r in rows])
        det = np.array([r["source"] == "detected" for r in rows])    # 只用模型原始检出，不用插值补点
        x = np.array([num(r, "raw_x") for r in rows]); y = np.array([num(r, "raw_y") for r in rows])
        _SHUTTLE_CACHE[key] = (t, det, x, y)
    return _SHUTTLE_CACHE[key]


def shuttle_activity(video_id: str, params: SegmentParams, grid_t: np.ndarray) -> np.ndarray | None:
    """每秒在主场上空快速飞行的帧数，插值到 grid_t。没有球轨迹文件时返回 None。"""
    path = shuttle_path(video_id)
    if not path.exists():
        return None
    t, det, x, y = _load_shuttle(path)
    step = np.hypot(np.diff(x), np.diff(y))
    fast = np.zeros(len(t), bool)
    if params.shuttle_min_run <= 1 and params.shuttle_max_step_px >= 1e8:
        # 原始规则（doubles01 调参时用的）：相邻帧位移大于阈值就算“快速飞”
        fast[1:] = det[1:] & det[:-1] & (np.nan_to_num(step) > params.shuttle_speed_px)
    else:
        # 连续性规则：TrackNet 每帧只给一个“最像球”的点，画面里有多个球时会来回跳（一跳几百像素）。
        # 真实飞行 = 连续若干帧步长合理（≤ max_step）且平均步长够快（≥ speed）的一段轨迹。
        good = np.zeros(len(t), bool)
        good[1:] = det[1:] & det[:-1] & (np.nan_to_num(step, nan=1e9) <= params.shuttle_max_step_px)
        i = 1
        while i < len(t):
            if not good[i]:
                i += 1
                continue
            j = i
            while j + 1 < len(t) and good[j + 1]:
                j += 1
            if j - i + 1 >= params.shuttle_min_run and np.nanmean(step[i - 1:j]) >= params.shuttle_speed_px:
                fast[i - 1:j + 1] = True
            i = j + 1
    air = _roi_config(video_id).get("air_polygon_px")
    if air:
        fast &= MplPath(np.array(air, float)).contains_points(np.c_[np.nan_to_num(x, nan=-1), np.nan_to_num(y, nan=-1)])
    fps = 1 / np.median(np.diff(t)) if len(t) > 1 else 30.0
    win = max(1, int(round(params.shuttle_window_s * fps)))
    per_s = np.convolve(fast.astype(float), np.ones(win), "same") / params.shuttle_window_s
    return np.interp(grid_t, t, per_s, left=0.0, right=0.0)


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


def load_people_in_court(video_id: str, params: SegmentParams, full: bool = False,
                         *, window: tuple[float, float] | None = None) -> dict[float, np.ndarray]:
    """按采样时刻分组，返回 {t: M×4 数组 (foot_x, foot_y, height, conf)}，只含主场选区内的人。
    full=True 时返回 M×9 原始行 (t, x1, y1, x2, y2, conf, foot_x, foot_y, far)，far=1 是远端放大检测的框。"""
    out = output_dir(video_id)
    main = _load_persons(out / "persons.csv")
    far = _load_persons(out / "persons_far.csv")
    timeline, unstable = roi_timeline(video_id)
    paths = {id(p): MplPath(p) for _, p in timeline}
    img_h = (_roi_config(video_id).get("image_size") or [None, None])[1]
    groups: dict[float, list[np.ndarray]] = {}
    for k, arr in enumerate((main, far)):
        if window is not None:
            arr = arr[(window[0] <= arr[:, 0]) & (arr[:, 0] <= window[1])]
        arr = np.c_[arr, np.full(len(arr), k)]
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
        if img_h:   # 人框底边贴着画面下沿：脚在画面外（多半是从镜头前走过的人），算出来的脚点是假的
            det = det[det[:, 4] < img_h - params.bottom_cut_px]
        poly = roi_at(timeline, unstable, t)
        if poly is None or not len(det):     # 摄像机在动：这段时间不算任何人
            det = det[:0]
        else:
            det = det[paths[id(poly)].contains_points(det[:, 6:8])]
        result[t] = det if full else np.c_[det[:, 6], det[:, 7], det[:, 4] - det[:, 2], det[:, 5]]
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
    sig.shuttle = shuttle_activity(video_id, params, ts)
    if sig.shuttle is not None:
        sig.activity = sig.shuttle + params.motion_weight * smooth
    else:
        print("[segment] 没有球轨迹（outputs/<编号>/shuttle.csv），只用球员运动量；阈值要按运动量另设", flush=True)
        sig.activity = smooth
    if use_audio:
        try:
            from .audio import detect_hits
            hits = detect_hits(video_id)
            sig.hit_times, sig.hit_strength = hits["hit_times"], hits["hit_strength"]
        except Exception as exc:  # 没有音轨等情况
            print(f"[segment] 音频不可用，只用运动量：{exc}")
    return sig


def serve_like(sig: Signals, t0: float, params: SegmentParams) -> bool:
    """t0 之前像不像发球：出球前 1.5 秒里主场满 4 人的比例够高，且四人总运动量已经低于阈值持续一段时间。
    在 doubles01 前 8 分钟上：发球前“已静止”中位数 1.0 秒，两分之间的球是 0 秒。
    阶段 2/3 有了场地坐标和身份后，可以换成“发球人站在前发球线附近不动”这种更准的判断。"""
    t = sig.t
    pre = (t >= t0 - 1.8) & (t < t0 - 0.3)
    if not pre.any() or (sig.people[pre] >= 4).mean() < params.serve_full_ratio:
        return False
    k = int(np.searchsorted(t, t0)) - 3
    still = 0.0
    while k > 0 and sig.motion_smooth[k] < params.serve_still_motion:
        still += t[k] - t[k - 1]
        k -= 1
    return still >= params.serve_still_s


def find_segments(sig: Signals, params: SegmentParams, duration: float) -> list[dict]:
    t, x = sig.t, (sig.activity if sig.activity is not None else sig.motion_smooth)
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
        rescued = False
        if e - s < params.min_duration_s:
            # 短回合（发球下网 / 出界、只打一两拍）很常见，但两分之间把球还给发球方也是“一小段球在飞”。
            # 区分办法：真发球前四个人已经站好、静止一会儿；还球时大家还在走动、有人在场外捡球。
            if not (params.rescue_short and e - s >= params.rescue_min_s and serve_like(sig, s, params)):
                continue
            rescued = True
        n_hits = int(((strong >= s) & (strong <= e)).sum()) if strong is not None else None
        if n_hits is not None and n_hits < params.min_hits:
            continue
        m = (t >= s) & (t <= e)
        segments.append({
            "start_s": round(max(0.0, s - params.pad_start_s), 2),
            "end_s": round(min(duration, e + params.pad_end_s), 2),
            "core_start_s": round(float(s), 2), "core_end_s": round(float(e), 2),
            "hits": n_hits, "mean_activity": round(float(x[m].mean()), 2), "source": "auto",
            **({"short_rally": True} if rescued else {}),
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
    - 起点早于它的回合：全部用标注文件里的（含已删除标记）
    - 起点不早于它的回合：
      · 标注文件里人工改过的（source=manual，含已删除标记）一律保留，不会被自动结果覆盖
      · 其余位置用 outputs/<编号>/segments.json 的最新自动结果，和人工段重叠的自动段丢掉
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
    edited_after = [s for s in manual["segments"] if s["start_s"] >= until and s.get("source") == "manual"]
    segs += edited_after

    def overlaps(a, b):
        return a["start_s"] < b["end_s"] and b["start_s"] < a["end_s"]

    segs += [{**s, "source": s.get("source", "auto")} for s in auto["segments"]
             if s["start_s"] >= until and not any(overlaps(s, m) for m in edited_after)]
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
        w.writerow(["t", "people_in_court", "motion", "motion_smooth", "shuttle", "activity"])
        sh = sig.shuttle if sig.shuttle is not None else np.full(len(sig.t), np.nan)
        act = sig.activity if sig.activity is not None else sig.motion_smooth
        for row in zip(sig.t, sig.people, sig.motion, sig.motion_smooth, sh, act):
            w.writerow([f"{row[0]:.3f}", int(row[1]), f"{row[2]:.3f}", f"{row[3]:.3f}", f"{row[4]:.2f}", f"{row[5]:.3f}"])
    return path
