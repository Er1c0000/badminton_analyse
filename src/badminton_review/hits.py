"""阶段 4：击球事件。每一分里找出每一拍的时刻和击球人。

1. 候选：球轨迹（shuttle_track 连好的多条小轨迹）的起点、终点、急转弯，而且那一刻球在本场某个人的
   击球范围里（人框往上扩 REACH_TOP 个身高、左右各扩 REACH_X 个身宽，算上球拍）。
   邻场的球在画面上和本场重叠，按画面位置分不开；但它们是从邻场的人那里出发的，不会贴着我们的人。
2. 相隔 MERGE 帧以内的候选合成一个事件；打分：新轨迹从这里出发最可信，其次是轨迹在这里结束、急转弯；
   出发后飞得越远越可信；离人越近越可信。
3. 动态规划挑一串事件：近端、远端严格轮流（同一边连续两拍按规则就违例了），相邻两拍间隔 MIN_GAP–MAX_GAP 秒，总分最高。
   球同时落在近端、远端某人的击球范围里时两边各留一个候选，由“严格轮流”决定是哪一边。
   单个候选的贡献设上限，避免多项候选证据叠加时压过整串里的其他击球。
   两拍由同一条飞行轨迹连接时，按拍间有球点的帧比例加分。
4. 击球人：近端用近端身份数据（A / B，取框离事件那个人框最近的），远端只记“远端”。

人工标注在 labels/<编号>_hits.json，评估只用“已标完”的分，时刻容差 ±3 帧。
"""
from __future__ import annotations

import json
import math
from bisect import bisect_left, bisect_right
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .court import NET, load_court, to_court
from .paths import LABELS_DIR, output_dir
from .segment import load_final_segments, load_people_in_court
from .shuttle_track import TrackParams, link_tracks, load_blobs, remove_static, stitch_tracks
from .tune import _base_params


@dataclass
class HitParams:
    reach_x: float = 0.5         # 击球范围：人框左右各扩这么多个身宽
    reach_top: float = 0.6       # 往上扩这么多个身高（远端）
    reach_top_near: float = 0.6  # 近端往上扩多少个身高：近端人在画面上很大，扩多了会盖住远端场地
    far_bonus: float = 0.0       # 球同时在近端、远端某人的范围里时两边都留候选，远端加这么多分（远端范围小而准）
    near_px: float = 15.0        # 球离击球范围不超过这么多像素
    kink_deg: float = 50.0       # 急转弯：前后速度方向夹角超过这个
    min_track: int = 4           # 轨迹至少几个点才用
    merge_frames: int = 4        # 相隔这么多帧以内的候选合成一个事件
    w_start: float = 2.0         # 打分：新轨迹从这里出发
    w_end: float = 1.0           # 轨迹在这里结束
    w_kink: float = 1.0          # 急转弯
    w_flight: float = 1.0        # 出发后飞的距离（log(1 + 像素/50)）
    w_dist: float = 0.05         # 离人越远扣分（每像素）
    min_gap: float = 0.25        # 相邻两拍最短间隔（秒）
    max_gap: float = 1.8         # 最长间隔（开发集上 1.8 比 2.5 好）
    same_side_penalty: float = 1e9   # 同一边连续两拍：羽毛球规则下不可能（违例这一分就结束了），所以严格禁止（用户 2026-12-01 指出）
    min_score: float = 2.0       # 动态规划中每选一个事件扣这么多分
    w_link: float = 1.0          # 轨迹覆盖整个拍间时的加分，部分覆盖按比例给分
    track: TrackParams = field(default_factory=TrackParams)
    max_event_score: float | None = 3.0  # 序列选择时的单拍得分上限，None 表示不限


def _court_H(video_id: str):
    cal = load_court(video_id)
    segs = sorted(cal["segments"], key=lambda s: s["from_s"])
    starts = np.array([s["from_s"] for s in segs], float); starts[0] = 0
    Hs = [np.array(s["H"], float) for s in segs]
    return lambda t: Hs[max(0, int(np.searchsorted(starts, t, side="right") - 1))]


def _kinks(tr: dict, deg: float) -> list[int]:
    xy = np.array(tr["xy"]); f = np.array(tr["f"]); out = []
    for i in range(2, len(xy) - 2):
        v1 = (xy[i] - xy[i - 2]) / max(f[i] - f[i - 2], 1); v2 = (xy[i + 2] - xy[i]) / max(f[i + 2] - f[i], 1)
        n1, n2 = math.hypot(*v1), math.hypot(*v2)
        if n1 > 2 and n2 > 2 and math.degrees(math.acos(max(-1, min(1, v1 @ v2 / n1 / n2)))) > deg:
            out.append(i)
    return out


class _People:
    """按时间查主场内的人框（每秒 10 个采样，取最近的）。"""
    def __init__(self, video_id: str, *, window: tuple[float, float] | None = None):
        self.d = load_people_in_court(video_id, _base_params(video_id), full=True, window=window)
        self.t = np.array(sorted(self.d))

    def at(self, t: float) -> np.ndarray:
        if not len(self.t):
            return np.zeros((0, 9))
        k = int(np.argmin(abs(self.t - t)))
        return self.d[float(self.t[k])] if abs(self.t[k] - t) < 0.1 else np.zeros((0, 9))


def _reach_dist(xy, b, p: HitParams, near: bool = False) -> float:
    x1, y1, x2, y2 = b[1:5]; w, h = x2 - x1, y2 - y1
    rx1, rx2, ry1, ry2 = x1 - p.reach_x * w, x2 + p.reach_x * w, y1 - (p.reach_top_near if near else p.reach_top) * h, y2
    return math.hypot(max(rx1 - xy[0], 0, xy[0] - rx2), max(ry1 - xy[1], 0, xy[1] - ry2))


class _Blobs:
    """一次读取全部球点，按时间索引每一分所需的帧。"""
    def __init__(self, video_id: str):
        self.frames, self.times = load_blobs(video_id)
        self.index = sorted((t, f) for f, t in self.times.items())
        self.timestamps = [t for t, _ in self.index]

    def window(self, t0: float, t1: float):
        lo = bisect_left(self.timestamps, t0)
        hi = bisect_right(self.timestamps, t1)
        keys = (f for _, f in self.index[lo:hi])
        frames = {f: self.frames[f] for f in keys}
        return frames, {f: self.times[f] for f in frames}


def candidates(video_id: str, seg: dict, people: _People, H_at, p: HitParams, blobs: _Blobs | None = None) -> list[dict]:
    """一分里的候选事件（已合并），按时间排序。"""
    t0, t1 = seg["start_s"] - 0.3, seg["end_s"] + 0.3
    frames, times = blobs.window(t0, t1) if blobs is not None else load_blobs(video_id, t0, t1)
    if not frames:
        return []
    tracks = [tr for tr in link_tracks(remove_static(frames, 30.0, p.track), p.track) if len(tr["f"]) >= 2]
    tracks = [tr for tr in stitch_tracks(tracks, p.track) if len(tr["f"]) >= p.min_track]
    raw = []
    for track_id, tr in enumerate(tracks):
        n = len(tr["f"]); xy = np.array(tr["xy"])
        kinds = {0: "start", n - 1: "end"}
        for i in _kinks(tr, p.kink_deg):
            kinds.setdefault(i, "kink")
        for i, kind in kinds.items():
            f = tr["f"][i]; t = times[f]
            bx = people.at(t)
            if not len(bx):
                continue
            Hm = H_at(t)
            ys = to_court(Hm, bx[:, 6:8])[:, 1]
            d = [_reach_dist(xy[i], b, p, near=y < NET) for b, y in zip(bx, ys)]
            ok = [j for j in range(len(bx)) if d[j] <= p.near_px]
            if not ok:
                continue
            # 球同时落在近端、远端某人的击球范围里（斜后方视角远端场地在近端球员头顶上方）：两边各留一个候选，
            # 交给“近端、远端严格交替”去选；同一边两人都在范围里时，取球离他上半身（拿拍的位置）更近的那个
            upper = lambda b: (((b[1] + b[3]) / 2 - xy[i][0]) ** 2 + (b[2] + 0.25 * (b[4] - b[2]) - xy[i][1]) ** 2) ** 0.5
            both = len({ys[j] >= NET for j in ok}) == 2
            for want_far in (False, True):
                side_ok = [j for j in ok if (ys[j] >= NET) == want_far]
                if not side_ok:
                    continue
                k = min(side_ok, key=lambda j: (d[j], upper(bx[j])))
                after = xy[i:] if kind != "end" else xy[i:i + 1]
                flight = float(np.hypot(*(after.max(0) - after.min(0)))) if len(after) > 1 else 0.0
                cy = float(ys[k])
                b = bx[k, 1:5]; bw, bh = b[2] - b[0], b[3] - b[1]
                ff = np.array(tr["f"])
                sp_after = float(np.hypot(*(xy[min(i + 3, n - 1)] - xy[i])) / max(ff[min(i + 3, n - 1)] - ff[i], 1)) if i < n - 1 else 0.0
                sp_before = float(np.hypot(*(xy[i] - xy[max(i - 3, 0)])) / max(ff[i] - ff[max(i - 3, 0)], 1)) if i > 0 else 0.0
                raw.append({"f": f, "t": t, "kind": kind, "dist": d[k], "flight": flight, "ambiguous": both,
                            "track_id": track_id, "track_frames": tr["f"],
                            "side": "far" if want_far else "near", "box": b.tolist(), "foot_m": cy, "xy": xy[i].tolist(),
                            "n_after": n - 1 - i, "n_before": i, "sp_after": sp_after, "sp_before": sp_before,
                            "rel_x": float((xy[i][0] - (b[0] + b[2]) / 2) / bw), "rel_y": float((xy[i][1] - b[1]) / bh), "box_h": float(bh)})
    raw.sort(key=lambda c: c["f"])
    # 合并相隔 merge_frames 帧以内、同一边的候选
    events: list[dict] = []
    for c in raw:
        e = next((x for x in reversed(events) if x["side"] == c["side"]), None)   # 同一边最近的那个事件
        if e and c["f"] - e["f_last"] <= p.merge_frames:
            e["kinds"].add(c["kind"]); e["f_last"] = c["f"]; e["dist"] = min(e["dist"], c["dist"]); e["flight"] = max(e["flight"], c["flight"])
            e["n_cand"] += 1
            e["tracks"][c["track_id"]] = c["track_frames"]
            for k2 in ("n_after", "sp_after"):
                e[k2] = max(e[k2], c[k2])
            for k2 in ("n_before", "sp_before"):
                e[k2] = max(e[k2], c[k2])
            if c["kind"] == "start":      # 时刻以“新轨迹出发”的那一帧为准
                e["f"], e["t"], e["box"], e["xy"] = c["f"], c["t"], c["box"], c["xy"]
                e["rel_x"], e["rel_y"], e["box_h"] = c["rel_x"], c["rel_y"], c["box_h"]
        else:
            events.append({**c, "kinds": {c["kind"]}, "f_last": c["f"], "n_cand": 1,
                           "tracks": {c["track_id"]: c["track_frames"]}})
    events.sort(key=lambda e: e["f"])
    for e in events:
        e["score"] = (p.w_start * ("start" in e["kinds"]) + p.w_end * ("end" in e["kinds"]) + p.w_kink * ("kink" in e["kinds"])
                      + p.w_flight * math.log1p(e["flight"] / 50) - p.w_dist * e["dist"]
                      + (p.far_bonus if e["ambiguous"] and e["side"] == "far" else 0.0))
        e["kinds"] = sorted(e["kinds"]); del e["f_last"], e["track_id"], e["track_frames"]
    # 补出来的窗口供连轨使用，击球只在当前分的边界容差内参与选择。
    return [e for e in events if seg["start_s"] - 0.05 <= e["t"] <= seg["end_s"] + 0.05]


def _flight_coverage(earlier: dict, later: dict) -> float:
    """两拍共用的单条轨迹里，取拍间实际出点比例最高的那条。"""
    tracks = earlier.get("tracks", {})
    first, last = earlier["f"], later["f"]
    covered = 0
    for track_id in tracks.keys() & later.get("tracks", {}).keys():
        frames = tracks[track_id]
        covered = max(covered, bisect_right(frames, last) - bisect_left(frames, first))
    return covered / (last - first + 1)


def select(events: list[dict], p: HitParams) -> list[dict]:
    """动态规划选择近远端交替的序列，兼顾事件得分和拍间飞行证据。"""
    n = len(events)
    if not n:
        return []
    cap = p.max_event_score if p.max_event_score is not None else math.inf
    scores = [min(e["score"], cap) for e in events]
    best = [score - p.min_score for score in scores]
    prev = [-1] * n
    for j in range(n):
        for i in range(j):
            dt = events[j]["t"] - events[i]["t"]
            if dt < p.min_gap or dt > p.max_gap:
                continue
            gain = best[i] + scores[j] - p.min_score - (p.same_side_penalty if events[i]["side"] == events[j]["side"] else 0)
            gain += p.w_link * _flight_coverage(events[i], events[j])
            if gain > best[j]:
                best[j], prev[j] = gain, i
    j = int(np.argmax(best))
    if best[j] <= 0:
        return []
    out = []
    while j >= 0:
        out.append(events[j]); j = prev[j]
    return out[::-1]


def _hitter(e: dict, tracks: dict | None) -> str:
    """近端：A / B（近端身份数据里，这一刻框离事件那个人框最近的）；远端：far。"""
    if e["side"] == "far":
        return "far"
    best, who = 1e9, None
    for r in (tracks or {}).get("rallies", []):
        if not (r["start_s"] - 0.05 <= e["t"] <= r["end_s"] + 0.05):
            continue
        for n in "AB":
            pts = r.get(n) or []
            if not pts:
                continue
            q = min(pts, key=lambda q: abs(q[0] - e["t"]))
            if abs(q[0] - e["t"]) > 0.15:
                continue
            cx, cy = (q[5] + q[7]) / 2, (q[6] + q[8]) / 2
            bx, by = (e["box"][0] + e["box"][2]) / 2, (e["box"][1] + e["box"][3]) / 2
            d = math.hypot(cx - bx, cy - by)
            if d < best:
                best, who = d, n
    return who or "near"


def detect(video_id: str, p: HitParams | None = None, only: list[dict] | None = None) -> list[dict]:
    """全片（或 only 指定的几分）的击球。返回 [{t, frame, hitter, side, score, kinds}]。"""
    p = p or HitParams()
    people, H_at = _People(video_id), _court_H(video_id)
    tp = output_dir(video_id) / "near_tracks.json"
    tracks = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else None
    blobs = _Blobs(video_id)
    out = []
    for seg in only or load_final_segments(video_id):
        for e in select(candidates(video_id, seg, people, H_at, p, blobs), p):
            out.append({"t": round(e["t"], 4), "frame": e["f"], "side": e["side"], "hitter": _hitter(e, tracks),
                        "score": round(e["score"], 2), "kinds": e["kinds"]})
    return out


def evaluate(video_id: str, auto: list[dict], tol_frames: int = 3) -> dict:
    """和人工标注比：只用已标完的分；一拍人工最多匹配一拍自动（按时间最近）。重复标注（2 帧内两拍）合并成一拍。"""
    lab = json.loads((LABELS_DIR / f"{video_id}_hits.json").read_text(encoding="utf-8"))
    segs = [s for s in load_final_segments(video_id) if any(abs(s["start_s"] - d) < 0.05 for d in lab["done_rallies"])]
    inside = lambda t: any(s["start_s"] - 0.05 <= t <= s["end_s"] + 0.05 for s in segs)
    truth = []
    for h in sorted(lab["hits"], key=lambda h: h["frame"]):
        if inside(h["t"]) and not (truth and h["frame"] - truth[-1]["frame"] <= 2):
            truth.append(h)
    pred = [a for a in auto if inside(a["t"])]
    used, tp, side_ok, who_ok, who_n, errs = set(), 0, 0, 0, 0, []
    for h in truth:
        cand = [(abs(a["frame"] - h["frame"]), i) for i, a in enumerate(pred) if i not in used and abs(a["frame"] - h["frame"]) <= tol_frames]
        if not cand:
            continue
        _, i = min(cand); used.add(i); tp += 1
        a = pred[i]; errs.append(a["frame"] - h["frame"])
        want_side = "far" if h["hitter"] == "far" else "near"
        side_ok += a["side"] == want_side
        if h["hitter"] in ("A", "B"):
            who_n += 1; who_ok += a["hitter"] == h["hitter"]
    return {"rallies": len(segs), "truth": len(truth), "pred": len(pred), "tp": tp,
            "recall": round(tp / max(len(truth), 1), 3), "precision": round(tp / max(len(pred), 1), 3),
            "side_ok": side_ok, "near_who_ok": who_ok, "near_who_n": who_n,
            "frame_err_mean_abs": round(float(np.mean(np.abs(errs))), 2) if errs else None}


def run(video_id: str) -> Path:
    """全片自动检测击球 → outputs/<编号>/hits_auto.json（模型原始输出，人工确认存在 labels/<编号>_hits.json）。"""
    from .progress import Progress
    from .shuttle_track import blobs_path
    if not blobs_path(video_id).exists():
        raise FileNotFoundError(f"还没有每帧候选球点，先运行 .\\gpu.bat track {video_id}（会同时生成 shuttle_blobs.csv）")
    p = HitParams()
    people, H_at = _People(video_id), _court_H(video_id)
    tp = output_dir(video_id) / "near_tracks.json"
    tracks = json.loads(tp.read_text(encoding="utf-8")) if tp.exists() else None
    segs = load_final_segments(video_id)
    blobs = _Blobs(video_id)
    bar = Progress(f"击球检测 {video_id}", len(segs), unit=" 分", rate_unit=" 分/秒")
    hits = []
    for k, seg in enumerate(segs):
        for e in select(candidates(video_id, seg, people, H_at, p, blobs), p):
            hits.append({"t": round(e["t"], 4), "frame": e["f"], "side": e["side"], "hitter": _hitter(e, tracks),
                         "score": round(e["score"], 2), "kinds": e["kinds"]})
        bar.update(k + 1, extra=f"{len(hits)} 拍")
    bar.finish()
    out = output_dir(video_id) / "hits_auto.json"
    out.write_text(json.dumps({"video_id": video_id, "params": asdict(p), "hits": hits}, ensure_ascii=False, indent=1, default=str),
                   encoding="utf-8")
    return out
