"""阶段 3：近端两人身份。

第 1 层（本文件）：一分之内把近端两人各连成一条轨迹，不串号。
  1. 外观特征：主场内、近端半场（球场坐标 y < 网）每个人框的上衣、裤子颜色直方图（色相 12 格 + 黑 / 灰 / 白 3 格）。
     和别的人框有重叠的标为“被挡”，不用来学外观（颜色会混进别人）。
  2. 跟踪：先找出这一分出现最多的两种外观（打球的两个人），再逐个采样时刻用匈牙利算法匹配，
     代价 = 位置距离（米）+ 外观差异；位置跳得比人跑得还快的不匹配，和两人都不像的框当路人丢掉。A、B 只在这一分里有意义，跨分归到同一个人是第 2 层的事。
第 2 层（group_games）：相邻的分近端是同一对人就算同一局，整局里 A、B 指同一个人；衣服变了就是新的一局。
  不认具体是谁（用户 2026-11-30：按 A、B 分就行，衣服变了说明是新的一局）。

输出 outputs/<编号>/near_feats.npz（每个近端人框的外观）和 outputs/<编号>/near_tracks.json。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .court import NET, load_court, to_court
from .paths import LABELS_DIR, output_dir, resolve_video
from .progress import Progress
from .segment import load_final_segments, load_people_in_court
from .tune import _base_params

HUE_BINS = 12
# OpenCV HSV（S、V 0–255）：低饱和的按亮度分黑 / 灰 / 白。饱和度界线 40：doubles01 白衣上衣饱和度 90% ≤ 28，
# 浅绿上衣 90% ≥ 51（原来用 60，浅绿上衣一半像素被算成白 / 灰，两人分不开）
SAT_MIN, V_DARK, V_LIGHT = 40, 70, 170
LAB_SCALE = 12.0     # 平均色（Lab 的 a、b）差多少算“完全不同”：doubles01 白衣 a≈-1、浅绿 a≈-9
HIST_DIM = 2 * (HUE_BINS + 3)
FEAT_DIM = HIST_DIM + 4                       # 上衣、裤子的直方图，再加上衣、裤子的平均色 (a, b) / LAB_SCALE
MAX_SPEED = 6.0                               # 米/秒，羽毛球步法冲刺上限给宽一点
GATE_BASE = 0.6                               # 米：脚点抖动 + 换算误差
W_APP = 2.0                                   # 外观差异（0–1）折算成多少米


def _hist(hsv: np.ndarray) -> np.ndarray:
    h, s, v = (hsv[..., i].ravel().astype(np.int32) for i in range(3))
    out = np.zeros(HUE_BINS + 3)
    chrom = s >= SAT_MIN
    np.add.at(out, (h[chrom] * HUE_BINS) // 180, 1)
    vv = v[~chrom]
    out[HUE_BINS] += (vv < V_DARK).sum(); out[HUE_BINS + 1] += ((vv >= V_DARK) & (vv < V_LIGHT)).sum()
    out[HUE_BINS + 2] += (vv >= V_LIGHT).sum()
    return out / max(out.sum(), 1)


def box_feature(img_hsv: np.ndarray, box, img_lab: np.ndarray | None = None) -> np.ndarray | None:
    """上衣（框高 18–45%）和裤子（50–65%）的颜色直方图，左右各去掉 25%（手臂、球拍、背景）；
    再加两块的平均色（Lab 的 a、b 中位数，/LAB_SCALE），颜色很淡时也能分出偏绿、偏红、偏蓝。"""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    if h < 40:
        return None
    H, W = img_hsv.shape[:2]
    xa, xb = int(max(0, x1 + 0.25 * w)), int(min(W, x2 - 0.25 * w))
    parts, means = [], []
    for a, b in ((0.18, 0.45), (0.50, 0.65)):
        ya, yb = int(max(0, y1 + a * h)), int(min(H, y1 + b * h))
        if xb - xa < 3 or yb - ya < 3:
            return None
        parts.append(_hist(img_hsv[ya:yb, xa:xb]))
        if img_lab is not None:
            ab = img_lab[ya:yb, xa:xb, 1:].reshape(-1, 2).astype(float)
            means.append((np.median(ab, 0) - 128) / LAB_SCALE)
        else:
            means.append(np.zeros(2))
    return np.concatenate(parts + means)


def app_dist(a: np.ndarray, b: np.ndarray) -> float:
    """外观差异（0–1）：上衣、裤子两块直方图各自的 L1 距离的一半，取较大的那个。
    同一个人两块都应该像；任意一块明显不同就不是同一个人（doubles03 两人常是上衣不同、裤子都黑，
    doubles04 有两人上衣都是深蓝、裤子一白一黑）。"""
    return float(app_dist_matrix(a[None], b[None])[0, 0])


def _homographies(video_id: str):
    cal = load_court(video_id)
    if not cal or not cal.get("segments"):
        raise FileNotFoundError(f"{video_id} 还没有场地标定，先在工作台的“标定”视图里标定")
    segs = sorted(cal["segments"], key=lambda s: s["from_s"])
    starts = np.array([s["from_s"] for s in segs], float); starts[0] = 0.0
    Hs = [np.array(s["H"], float) for s in segs]
    return lambda t: Hs[max(0, int(np.searchsorted(starts, t, side="right") - 1))]


def near_detections(video_id: str) -> dict[float, np.ndarray]:
    """{t: M×9 (x1, y1, x2, y2, conf, court_x, court_y, occluded, far)}，只含近端半场主场内的人。"""
    H_at = _homographies(video_id)
    out = {}
    for t, det in load_people_in_court(video_id, _base_params(video_id), full=True).items():
        if not len(det):
            out[t] = np.zeros((0, 9)); continue
        m = to_court(H_at(t), det[:, 6:8])
        boxes = det[:, 1:5]
        # 被挡：和另一个主场内的人框有重叠，并且对方离镜头更近（框底边更靠下）。在前面的那个不算被挡
        occ = np.zeros(len(det))
        for i in range(len(det)):
            for j in range(len(det)):
                if (i != j and boxes[j, 3] > boxes[i, 3] and boxes[i, 0] < boxes[j, 2] and boxes[j, 0] < boxes[i, 2]
                        and boxes[i, 1] < boxes[j, 3] and boxes[j, 1] < boxes[i, 3]):
                    occ[i] = 1
        rows = np.c_[boxes, det[:, 5], m, occ, det[:, 8]]
        out[t] = rows[rows[:, 6] < NET]     # 放大检测的框（far=1）坐标也是原图的，近端的人有时是它检出的，一样用
    return out


def extract_features(video_id: str) -> Path:
    """解码一遍视频，给每个近端人框算外观。结果按 (t, 框序号) 存。"""
    import av
    import cv2
    dets = near_detections(video_id)
    need = {t: d for t, d in dets.items() if len(d)}
    ts, idx, feats, rows = [], [], [], []
    path = resolve_video(video_id)
    with av.open(str(path)) as c:
        st = c.streams.video[0]; st.thread_type = "AUTO"
        start = float(st.start_time * st.time_base) if st.start_time is not None else 0.0
        dur = float(st.duration * st.time_base) if st.duration else max(need) + 1
        prog = Progress("近端外观特征", dur, unit=" 秒视频", rate_unit=" 帧/秒")
        # 按“最接近的那一帧”对：早期 CPU 版检测记的时间戳和解码出的帧时间在小数位上不一定完全一样
        want = sorted(need); w = 0
        half = 0.5 / float(st.average_rate or 30)
        for frame in c.decode(st):
            ft = float(frame.time) - start
            while w < len(want) and want[w] < ft - half:
                w += 1
            if w < len(want) and abs(want[w] - ft) <= half:
                t = want[w]; w += 1
                bgr = frame.to_ndarray(format="bgr24")
                hsv, lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV), cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
                for k, r in enumerate(need[t]):
                    f = box_feature(hsv, r[:4], lab)
                    ts.append(t); idx.append(k); rows.append(r)
                    feats.append(f if f is not None else np.full(FEAT_DIM, np.nan))
            prog.update(ft, extra=f"{len(feats)} 个人框")
        prog.finish()
    out = output_dir(video_id) / "near_feats.npz"
    np.savez_compressed(out, t=np.array(ts), k=np.array(idx), rows=np.array(rows).reshape(-1, 9), feat=np.array(feats).reshape(-1, FEAT_DIM))
    return out


def load_features(video_id: str) -> dict[float, tuple[np.ndarray, np.ndarray]]:
    z = np.load(output_dir(video_id) / "near_feats.npz")
    out: dict[float, list] = {}
    for t, r, f in zip(z["t"], z["rows"], z["feat"]):
        out.setdefault(round(float(t), 3), []).append((r, f))
    return {t: (np.array([a for a, _ in v]), np.array([b for _, b in v])) for t, v in sorted(out.items())}


def app_dist_matrix(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """app_dist 的矩阵版：A (n×D) 和 B (m×D) 两两之间的外观差异。"""
    k = HUE_BINS + 3
    top = np.abs(A[:, None, :k] - B[None, :, :k]).sum(-1) / 2
    bottom = np.abs(A[:, None, k:HIST_DIM] - B[None, :, k:HIST_DIM]).sum(-1) / 2
    if A.shape[1] > HIST_DIM:      # 平均色差：每块和直方图差各占一半
        def lab(sl):
            a, b = A[:, None, sl] * LAB_SCALE, B[None, :, sl] * LAB_SCALE
            # 颜色越鲜艳，允许的平均色偏差越大（大红衣服光照一变 a 就差 10 以上）；越接近白 / 灰越敏感
            scale = LAB_SCALE + (np.linalg.norm(a, axis=-1) + np.linalg.norm(b, axis=-1)) / 2
            return np.minimum(1, np.linalg.norm(a - b, axis=-1) / scale)
        top = (top + lab(slice(HIST_DIM, HIST_DIM + 2))) / 2
        bottom = (bottom + lab(slice(HIST_DIM + 2, HIST_DIM + 4))) / 2
    return np.maximum(top, bottom)


# doubles03 实测（15 分人工看过没串号的分，没被挡的框）：同一个人 95% ≤ 0.37、99% ≤ 0.47；不同的人 99% ≥ 0.66
SAME, DIFF = 0.38, 0.55
SPLIT = 0.40                # 两类外观中心差异 ≥ 这个值，才认为这一分近端是两个能分开的人
CONT_M, CONT_S = 0.4, 0.25  # 位置“几乎接得上”：0.25 秒内、0.4 米内


def prototypes(feats: np.ndarray) -> list[np.ndarray]:
    """一分里出现最多的两种外观（就是这一分在打球的两个人），多的在前。feats：没被挡的框的外观。
    做法：2 类聚类；两类中心差异 ≥ SPLIT、每类都 ≥ 15% 且 ≥ 5 个框，才算两个人。否则只返回一种
    （两人穿得几乎一样，或者另一个人这一分几乎都被挡着），此时只靠位置跟踪。"""
    from scipy.cluster.vq import kmeans2
    if len(feats) < 5:
        return []
    D = app_dist_matrix(feats, feats)
    p1 = int(np.argmax((D < SAME).sum(1)))
    single = [feats[D[p1] < SAME].mean(0)]
    if len(feats) < 10:
        return single
    np.random.seed(0)
    centers, labels = kmeans2(feats, 2, seed=0, minit="++")
    sizes = np.bincount(labels, minlength=2)
    if sizes.min() < max(5, 0.15 * len(feats)):
        return single
    protos = [feats[labels == c].mean(0) for c in np.argsort(-sizes)]
    if app_dist(protos[0], protos[1]) < SPLIT:
        return single
    return protos


def _track_rally_sequential(samples, protos) -> dict:
    """（找不到两种外观时用）一分之内的两条轨迹。samples: [(t, rows M×9, feats M×D)]。
    先找出这一分出现最多的两种外观，A = 最多的那个人，B = 第二个；再逐个采样时刻用匈牙利算法匹配，
    代价 = 位置距离（米）+ 和该人外观的差异。外观固定不随跟踪更新，所以一时接错也能接回来。
    两种外观都找到时：没被挡、和两人都不像（> DIFF）的框是路人，丢掉；和某人明显不像的框不能接到他身上。
    返回 {"A": [[t, 球场x, 球场y, 被挡, 框序号, x1, y1, x2, y2], ...], "B": [...], "app": {"A": 外观, "B": 外观}, "dropped": 丢掉的路人框数}。"""
    from scipy.optimize import linear_sum_assignment
    names = ["A", "B"]
    proto = {n: (protos[i] if i < len(protos) else None) for i, n in enumerate(names)}
    strict = len(protos) == 2
    pts = {n: [] for n in names}
    last = {n: None for n in names}
    dropped = 0
    for t, rows, feats in samples:
        if not len(rows):
            continue
        ok = ~np.isnan(feats).any(1) & (rows[:, 7] == 0)        # 外观可信：没被挡、取得到颜色
        app = {n: (app_dist_matrix(np.nan_to_num(feats), proto[n][None])[:, 0] if proto[n] is not None else np.full(len(rows), 0.3))
               for n in names}
        for n in names:
            app[n] = np.where(ok, app[n], 0.3)                 # 被挡的框外观不可信，按中性处理
        cost = np.full((2, len(rows)), 1e6)
        for i, n in enumerate(names):
            if last[n] is None:
                d = np.zeros(len(rows)); gate = np.inf; cont = np.zeros(len(rows), bool)
            else:
                lt, lx, ly = last[n]
                d = np.hypot(rows[:, 5] - lx, rows[:, 6] - ly)
                gate = GATE_BASE + MAX_SPEED * (t - lt)
                cont = (d < CONT_M) & (t - lt <= CONT_S)      # 和上一刻位置几乎接得上
            c = d + W_APP * np.minimum(app[n], DIFF if strict else 1.0)
            c[d > gate] = 1e6
            if strict:   # 外观明显不像这个人：只有位置几乎接得上时才接（弯腰、模糊时颜色会变）
                c[ok & (app[n] > DIFF) & ~cont] = 1e6
            cost[i] = c
        if strict:   # 路人：外观和两人都不像、位置也接不上任何一条轨迹
            dropped += int((cost >= 1e6).all(0).sum())
        ri, ci = linear_sum_assignment(cost)
        for i, j in zip(ri, ci):
            if cost[i, j] < 1e6:
                r = rows[j]; n = names[i]
                pts[n].append([t, round(float(r[5]), 2), round(float(r[6]), 2), int(r[7]), int(j), *(int(v) for v in r[:4])])
                last[n] = (t, r[5], r[6])
    return {**pts, "app": {n: (proto[n].round(4).tolist() if proto[n] is not None else None) for n in names}, "dropped": dropped}


AMBIG_M = 0.7       # 两个人脚点相距不到这个值：交叉、重叠，位置分不清谁是谁，小段轨迹在这里断开
MAX_GAP = 0.5       # 秒：小段轨迹中间最多断这么久


def _pt(t, r, j):
    return [t, round(float(r[5]), 2), round(float(r[6]), 2), int(r[7]), int(j), *(int(v) for v in r[:4])]


def track_rally(samples: list[tuple[float, np.ndarray, np.ndarray]], protos: list | None = None) -> dict:
    """一分之内的两条轨迹 A、B。samples: [(t, rows M×9, feats M×D)]。
    1. 找出这一分出现最多的两种外观（A = 最多的那个人）。找不到两种时退回逐帧按位置跟踪。
    2. 只按位置把人框连成小段轨迹；两人靠得很近（< AMBIG_M，交叉、重叠）时断开，不在交叉点猜谁是谁。
    3. 每段整体投票：段里每个没被挡的框更像 A 还是更像 B，按多数定这一段是谁；把握大的段先定。
       同一时刻两段不能是同一个人；和两人都不像的整段当路人丢掉；没有可信外观的段（全程被挡）
       按前后位置接到空着的那个人上。
    这样开头一两帧看不清也不会带偏整分（原来逐帧跟踪，一旦接错会靠“位置连续”一直错下去）。
    返回 {"A": [[t, 球场x, 球场y, 被挡, 框序号, x1, y1, x2, y2], ...], "B": [...], "app": {"A": 外观, "B": 外观}, "dropped": 丢掉的路人框数}。"""
    from scipy.optimize import linear_sum_assignment
    if protos is None:          # 没给整局的外观：用这一分自己的人框聚类
        clean = [f for _, rows, feats in samples for r, f in zip(rows, feats) if not r[7] and not np.isnan(f).any()]
        protos = prototypes(np.array(clean)) if clean else []
    if len(protos) < 2:
        return _track_rally_sequential(samples, protos)
    PA, PB = protos

    # 2. 按位置连小段
    segs, active = [], []          # 每段 {"pts": [(t, row, feat, j)], "last": (t, x, y)}
    for t, rows, feats in samples:
        if not len(rows):
            continue
        xy = rows[:, 5:7]
        D = np.hypot(*(xy[:, None, :] - xy[None, :, :]).transpose(2, 0, 1)) if len(rows) > 1 else np.full((1, 1), np.inf)
        np.fill_diagonal(D, np.inf)
        crowded = D.min(1) < AMBIG_M
        active = [a for a in active if t - a["last"][0] <= MAX_GAP]
        used = set()
        if active:
            cost = np.full((len(active), len(rows)), 1e6)
            for i, a in enumerate(active):
                lt, lx, ly = a["last"]
                d = np.hypot(rows[:, 5] - lx, rows[:, 6] - ly)
                c = d.copy(); c[(d > GATE_BASE + MAX_SPEED * (t - lt)) | crowded] = 1e6
                cost[i] = c
            ri, ci = linear_sum_assignment(cost)
            keep = []
            for i, j in zip(ri, ci):
                if cost[i, j] < 1e6:
                    a = active[i]; a["pts"].append((t, rows[j], feats[j], j)); a["last"] = (t, rows[j][5], rows[j][6])
                    used.add(j); keep.append(a)
            # 靠近拥挤框的段结束（交叉后重新开始新段）
            active = keep + [a for a in active if all(a is not k for k in keep) and not any(
                crowded[j] and np.hypot(rows[j][5] - a["last"][1], rows[j][6] - a["last"][2]) < GATE_BASE + MAX_SPEED * (t - a["last"][0])
                for j in range(len(rows)))]
        for j in range(len(rows)):
            if j in used:
                continue
            seg = {"pts": [(t, rows[j], feats[j], j)], "last": (t, rows[j][5], rows[j][6])}
            segs.append(seg)
            if not crowded[j]:
                active.append(seg)
    # 3. 每段投票
    for sg in segs:
        F = np.array([f for _, r, f, _ in sg["pts"] if not r[7] and not np.isnan(f).any()])
        sg["times"] = {round(t, 3) for t, *_ in sg["pts"]}
        if len(F):
            dA = app_dist_matrix(F, PA[None])[:, 0]; dB = app_dist_matrix(F, PB[None])[:, 0]
            sg["score"] = float(np.mean(dB - dA))                 # > 0 更像 A
            sg["conf"] = abs(sg["score"]) * np.sqrt(len(F))
            sg["stranger"] = len(F) >= 2 and float(np.median(np.minimum(dA, dB))) > DIFF
        else:
            sg["score"], sg["conf"], sg["stranger"] = 0.0, 0.0, False
    label_times = {"A": set(), "B": set()}
    dropped = 0
    out = {"A": [], "B": []}

    def free(n, sg):
        return not (label_times[n] & sg["times"])

    def take(n, sg):
        label_times[n] |= sg["times"]
        out[n] += [_pt(t, r, j) for t, r, f, j in sg["pts"]]

    voted = sorted([g for g in segs if g["conf"] > 0], key=lambda g: -g["conf"])
    for sg in voted:
        if sg["stranger"]:
            dropped += len(sg["pts"]); continue
        pref = "A" if sg["score"] > 0 else "B"
        other = "B" if pref == "A" else "A"
        if free(pref, sg):
            take(pref, sg)
        elif free(other, sg) and abs(sg["score"]) < 0.15:     # 外观倾向不明显，才允许换到另一个人
            take(other, sg)
        else:
            dropped += len(sg["pts"])
    # 没有可信外观的段：接到这段时间空着的人上；两个都空，接到位置更近的那个
    for sg in [g for g in segs if g["conf"] == 0]:
        cand = [n for n in "AB" if free(n, sg)]
        if not cand:
            dropped += len(sg["pts"]); continue
        if len(cand) == 2:
            t0, x0, y0 = sg["pts"][0][0], sg["pts"][0][1][5], sg["pts"][0][1][6]

            def gap(n):
                prev = [p for p in out[n] if p[0] < t0]
                if not prev:
                    return np.inf
                p = max(prev, key=lambda p: p[0])
                return np.hypot(p[1] - x0, p[2] - y0) + MAX_SPEED * 0.1 * (t0 - p[0])
            cand.sort(key=gap)
        take(cand[0], sg)
    for n in "AB":
        out[n].sort(key=lambda p: p[0])
    return {**out, "app": {"A": PA.round(4).tolist(), "B": PB.round(4).tolist()}, "dropped": dropped}


GAME_MATCH = 0.45   # 这一分的两人和这一局的 A、B 外观差异（取两人中较大的）≤ 这个值算同一对人。
                    # doubles03/04 相邻两分同一对人：中位 0.24、75% 0.32；换人时多在 0.55 以上


def _match(protos: list, game: dict) -> tuple[float, bool]:
    """这一分的外观和这一局 A、B 的差异，以及是否要把这一分的 A、B 对调。只有一种外观时和较像的那个比。"""
    G = [game["A"], game["B"]]
    if len(protos) == 2:
        same = max(app_dist(protos[0], G[0]), app_dist(protos[1], G[1]))
        swap = max(app_dist(protos[0], G[1]), app_dist(protos[1], G[0]))
        return (swap, True) if swap < same else (same, False)
    da, db = app_dist(protos[0], G[0]), app_dist(protos[0], G[1])
    return (db, True) if db < da else (da, False)


def group_games(rallies: list[dict]) -> list[dict]:
    """把相邻的分按“近端是不是同一对人”分成局，并在每一局里统一 A、B（必要时对调某一分的 A、B）。
    衣服变了就是新的一局（用户 2026-11-30 确认：轮换上场，不用认具体是谁）。
    只有一分对不上、下一分又对得上的，算个别偏差，留在这一局，标 game_uncertain。
    原地修改 rallies（加 game、对调 A/B），返回局列表 [{game, start_s, end_s, rallies: [序号...]}]。"""
    def protos(r):
        return [np.array(r["app"][n]) for n in "AB" if r["app"][n] is not None]

    def swap(r):
        r["A"], r["B"] = r["B"], r["A"]
        r["app"]["A"], r["app"]["B"] = r["app"]["B"], r["app"]["A"]

    games: list[dict] = []
    cur = None
    for i, r in enumerate(rallies):
        P = protos(r)
        if cur is not None and not P:                 # 这一分没有外观（比如摄像机在动）：跟着上一局
            r["game"] = cur["game"]; cur["rallies"].append(i); continue
        d, sw = _match(P, cur) if cur is not None and cur["B"] is not None else (np.inf, False)
        if cur is not None and cur["B"] is None and len(P) == 2:   # 这一局还只有一种外观：用这一分补上另一个人
            da = min(app_dist(P[0], cur["A"]), app_dist(P[1], cur["A"]))
            if da <= GAME_MATCH:
                if app_dist(P[1], cur["A"]) < app_dist(P[0], cur["A"]):
                    swap(r)
                cur["B"] = np.array(r["app"]["B"]); d, sw = 0.0, False
        if d > GAME_MATCH and cur is not None and i + 1 < len(rallies) and cur["B"] is not None:
            nxt = protos(rallies[i + 1])
            if nxt and _match(nxt, cur)[0] <= GAME_MATCH:      # 只有这一分对不上：个别偏差，留在这一局
                r["game_uncertain"] = True
                if len(P) == 2 and _match(P, cur)[1]:
                    swap(r)
                r["game"] = cur["game"]; cur["rallies"].append(i); continue
        if d > GAME_MATCH or cur is None:              # 新的一局
            cur = {"game": len(games) + 1, "A": P[0] if P else None, "B": P[1] if len(P) > 1 else None, "n": 1, "rallies": [i]}
            games.append(cur); r["game"] = cur["game"]; continue
        if sw:
            swap(r)
        r["game"] = cur["game"]; cur["rallies"].append(i)
        if cur["n"] < GAME_LEARN:      # 这一局的外观只用开头几分学，之后固定，避免换人时被一分一分“带”过去
            cur["n"] += 1
            for n in "AB":
                if r["app"][n] is not None and cur[n] is not None:
                    cur[n] = (1 - 1 / cur["n"]) * cur[n] + 1 / cur["n"] * np.array(r["app"][n])
    return _merge_games(rallies, games)


GAME_LEARN = 5      # 每一局的外观用开头 5 分的平均
TINY_GAME = 3       # 不到 3 分的“局”多半是换人时的过渡段


def _game_protos(rallies, idx):
    out = {}
    for n in "AB":
        P = [np.array(rallies[i]["app"][n]) for i in idx if rallies[i]["app"][n] is not None]
        out[n] = np.median(P, 0) if P else None
    return out


def _merge_games(rallies: list[dict], games: list[dict]) -> list[dict]:
    """第二遍：两个大局之间只隔着几分的过渡段（或者直接相邻），用整局的中位外观再比一次，是同一对人就合并，
    过渡段并进去并标 game_uncertain。单分外观噪声大，整局中位数稳得多。"""
    groups = [list(g["rallies"]) for g in games]
    merged: list[list[int]] = []
    pending: list[list[int]] = []          # 上一个大局之后的过渡段
    for g in groups:
        if len(g) < TINY_GAME:
            pending.append(g); continue
        if merged and len(merged[-1]) >= TINY_GAME and sum(len(x) for x in pending) <= TINY_GAME:
            a, b = _game_protos(rallies, merged[-1]), _game_protos(rallies, g)
            if all(v is not None for v in (*a.values(), *b.values())):
                same = max(app_dist(a["A"], b["A"]), app_dist(a["B"], b["B"]))
                swp = max(app_dist(a["A"], b["B"]), app_dist(a["B"], b["A"]))
                if min(same, swp) <= GAME_MATCH:
                    if swp < same:
                        for i in g:
                            r = rallies[i]
                            r["A"], r["B"] = r["B"], r["A"]; r["app"]["A"], r["app"]["B"] = r["app"]["B"], r["app"]["A"]
                    for x in pending:
                        for i in x:
                            rallies[i]["game_uncertain"] = True
                    merged[-1] += [i for x in pending for i in x] + g
                    pending = []
                    continue
        merged += pending + [g]; pending = []
    merged += pending
    out = []
    for k, idx in enumerate(merged, 1):
        for i in idx:
            rallies[i]["game"] = k
        out.append({"game": k, "start_s": rallies[idx[0]]["start_s"], "end_s": rallies[idx[-1]]["end_s"], "rallies": idx})
    return out


def corrections_path(video_id: str) -> Path:
    """人工修正：{"split": [t...], "join": [t...], "swap": [t...]}，t 是某一分的起点（秒）。
    split = 从这一分开始新的一局；join = 这一分和上一分算同一局；swap = 对调这一分的 A、B。"""
    return LABELS_DIR / f"{video_id}_games.json"


def load_corrections(video_id: str) -> dict:
    p = corrections_path(video_id)
    c = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return {k: list(c.get(k, [])) for k in ("split", "join", "swap")}


def _rally_index(rallies: list[dict], t: float) -> int | None:
    for i, r in enumerate(rallies):
        if r["start_s"] - 0.05 <= t <= r["end_s"]:
            return i
    return None


def _swap(r: dict) -> None:
    r["A"], r["B"] = r["B"], r["A"]
    r["app"]["A"], r["app"]["B"] = r["app"]["B"], r["app"]["A"]


def apply_corrections(rallies: list[dict], corr: dict) -> list[dict]:
    """在自动分局的结果上套用人工拆分、合并，返回新的局列表。合并两局时按整局外观对齐 A、B。（对调 A、B 在 build_tracks 最后做）"""
    starts = {i for i in range(1, len(rallies)) if rallies[i]["game"] != rallies[i - 1]["game"]}
    for t in corr["split"]:
        i = _rally_index(rallies, t)
        if i:
            starts.add(i); rallies[i]["game_manual"] = "split"
    for t in corr["join"]:
        i = _rally_index(rallies, t)
        if i and i in starts:
            starts.discard(i); rallies[i]["game_manual"] = "join"
    bounds = [0] + sorted(starts) + [len(rallies)]
    groups = [list(range(a, b)) for a, b in zip(bounds, bounds[1:]) if b > a]
    # 合并出来的局：后一段按整局外观和前一段对齐 A、B
    for g in groups:
        for k in range(1, len(g)):
            i = g[k]
            if rallies[i].get("game_manual") != "join":
                continue
            before, after = g[:k], [j for j in g[k:] if rallies[j]["game"] == rallies[i]["game"]]
            a, b = _game_protos(rallies, before), _game_protos(rallies, after)
            if all(v is not None for v in (*a.values(), *b.values())):
                same = max(app_dist(a["A"], b["A"]), app_dist(a["B"], b["B"]))
                swp = max(app_dist(a["A"], b["B"]), app_dist(a["B"], b["A"]))
                if swp < same:
                    for j in after:
                        _swap(rallies[j])
    out = []
    for k, idx in enumerate(groups, 1):
        for i in idx:
            rallies[i]["game"] = k
        out.append({"game": k, "start_s": rallies[idx[0]]["start_s"], "end_s": rallies[idx[-1]]["end_s"], "rallies": idx})
    return out


def _assigned_app(r: dict, feats: dict) -> None:
    """这一分 A、B 的外观改成实际接到他们身上的、没被挡的框的中位数（比聚类中心更贴近跟踪结果）。"""
    for n in "AB":
        F = [feats[round(p[0], 3)][1][p[4]] for p in r[n] if not p[3]]
        F = [f for f in F if not np.isnan(f).any()]
        if len(F) >= 3:
            r["app"][n] = np.median(F, 0).round(4).tolist()


def build_tracks(video_id: str) -> Path:
    """两遍：第 1 遍每一分用自己的人框聚类出两种外观来跟踪，按外观分局；
    第 2 遍用整局的外观（几十分的中位数，比单分稳得多）把这一局的每一分重新跟踪一遍。最后套用人工对调。"""
    feats = load_features(video_id)
    times = np.array(list(feats))
    rallies, samples_of = [], []
    for s in load_final_segments(video_id):
        a, b = np.searchsorted(times, [s["start_s"], s["end_s"]])
        samples = [(float(t), *feats[float(t)]) for t in times[a:b]]
        tr = track_rally(samples)
        r = {"start_s": s["start_s"], "end_s": s["end_s"], **tr}
        _assigned_app(r, feats)
        rallies.append(r); samples_of.append(samples)
    group_games(rallies)
    corr = load_corrections(video_id)
    games = apply_corrections(rallies, corr)
    for g in games:                                   # 第 2 遍
        gp = _game_protos(rallies, g["rallies"])
        if gp["A"] is None or gp["B"] is None or app_dist(gp["A"], gp["B"]) < SPLIT:
            continue
        for i in g["rallies"]:
            keep = {k: v for k, v in rallies[i].items() if k.startswith("game")}
            r = {"start_s": rallies[i]["start_s"], "end_s": rallies[i]["end_s"], **track_rally(samples_of[i], [gp["A"], gp["B"]]), **keep}
            _assigned_app(r, feats)
            rallies[i] = r
    for t in corr["swap"]:
        i = _rally_index(rallies, t)
        if i is not None:
            _swap(rallies[i]); rallies[i]["swapped"] = True
    out = output_dir(video_id) / "near_tracks.json"
    out.write_text(json.dumps({"video_id": video_id, "corrections": corr, "games": games, "rallies": rallies}, ensure_ascii=False),
                   encoding="utf-8")
    return out


def run(video_id: str, refresh: bool = False) -> None:
    from .court import court_path
    out = output_dir(video_id)
    f = out / "near_feats.npz"
    deps = [p for p in (out / "persons.csv", out / "persons_far.csv", court_path(video_id)) if p.exists()]
    stale = f.exists() and any(p.stat().st_mtime > f.stat().st_mtime for p in deps)
    if stale:
        print("[身份] 人体检测或场地标定比外观特征新，重新提取", flush=True)
    if refresh or stale or not f.exists():
        print(f"[身份] 提取近端外观 → {extract_features(video_id)}", flush=True)
    print(f"[身份] 一分之内跟踪 → {build_tracks(video_id)}", flush=True)


def tracks_stale(video_id: str) -> bool:
    """近端轨迹要不要重算：没有、比分段旧，或者算的时候用的人工修正和现在的不一样（比如修正文件被删了）。"""
    out = output_dir(video_id)
    path, feats = out / "near_tracks.json", out / "near_feats.npz"
    if not feats.exists():
        return False
    if not path.exists():
        return True
    segs = [f for f in (out / "segments.json", LABELS_DIR / f"{video_id}_segments.json") if f.exists()]
    if any(f.stat().st_mtime > path.stat().st_mtime for f in segs):
        return True
    import re
    head = path.read_text(encoding="utf-8")[:20000]
    m = re.search(r'"corrections": (\{.*?\}), "games"', head)
    return m is None or json.loads(m.group(1)) != load_corrections(video_id)
