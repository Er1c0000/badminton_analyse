"""俯视站位：把每个采样时刻主场内的人的脚点换算成球场坐标（米）。

- 人的筛选和切割用的一样：主场选区（有标定就用场地外扩一圈）、两路检测去重、去掉贴着画面下沿的框、
  摄像机在动的时间段不算（load_people_in_court）。
- 换算用该时刻所在机位段的标定单应矩阵。没标定的视频不能算。
- 还不区分是谁（阶段 3 再做），按脚点在网的哪一侧分近端 / 远端。
"""
from __future__ import annotations

import numpy as np

from .court import load_court, to_court
from .segment import load_people_in_court
from .tune import _base_params


def court_positions(video_id: str) -> dict:
    """{dt, t: [采样时刻...], p: [[[x_m, y_m], ...], ...]}，坐标保留 2 位小数。"""
    cal = load_court(video_id)
    if not cal or not cal.get("segments"):
        raise FileNotFoundError(f"{video_id} 还没有场地标定，先在工作台的“标定”视图里标定")
    segs = sorted(cal["segments"], key=lambda s: s["from_s"])
    starts = np.array([s["from_s"] for s in segs], float)
    starts[0] = 0.0
    Hs = [np.array(s["H"], float) for s in segs]
    people = load_people_in_court(video_id, _base_params(video_id))
    ts, ps = [], []
    for t, arr in people.items():
        ts.append(t)
        if not len(arr):
            ps.append([])
            continue
        k = int(np.searchsorted(starts, t, side="right") - 1)
        m = to_court(Hs[max(k, 0)], arr[:, :2])
        ps.append(np.round(m, 2).tolist())
    dt = float(np.median(np.diff(ts))) if len(ts) > 1 else 0.1
    return {"dt": round(dt, 4), "t": ts, "p": ps}
