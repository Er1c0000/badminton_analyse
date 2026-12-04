"""保守地回溯远端起跳者的最后可靠地面脚点。"""
from __future__ import annotations

import numpy as np

from .court import L, NET, W, to_court
from .paths import output_dir
from .segment import _iou, _load_persons


class FarJumpPositions:
    """每次分析加载一次原始人框；只在强竞争者可追溯至本场时介入。"""

    def __init__(self, video_id: str):
        out = output_dir(video_id)
        rows = np.vstack([_load_persons(out / 'persons.csv'),
                          _load_persons(out / 'persons_far.csv')])
        rows[:, 0] = np.round(rows[:, 0], 3)
        rows = rows[np.argsort(rows[:, 0], kind='stable')]
        splits = np.flatnonzero(np.diff(rows[:, 0])) + 1
        self.groups = {}
        for group in np.split(rows, splits) if len(rows) else ():
            t = group[0, 0]
            group = group[np.argsort(-group[:, 5])]
            keep = []
            for i in range(len(group)):
                if not keep or _iou(group[i:i + 1, 1:5], group[keep, 1:5]).max() <= 0.5:
                    keep.append(i)
            self.groups[float(t)] = group[keep]
        self.times = np.array(sorted(self.groups))

    def resolve(self, event, incumbent_row, H_at, rally_start_s):
        """返回 (是否应替换原结果, 起跳前场地坐标或 None)。"""
        from .hits import HitParams, _reach_dist

        if not len(self.times) or event.get('xy') is None:
            return False, None
        incumbent = np.asarray(incumbent_row)
        xy = event['xy']
        params = HitParams()
        if _reach_dist(xy, incumbent, params) < max(8.0, 0.06 * (incumbent[4] - incumbent[2])):
            return False, None
        idx = int(np.argmin(abs(self.times - incumbent[0])))
        t = self.times[idx]
        if abs(t - incumbent[0]) > 0.04 or t < rally_start_s:
            return False, None
        H = H_at(float(t))
        if H is None:
            return False, None
        rows = self.groups[t]
        points = to_court(H, rows[:, 6:8])
        competing = [row for row, pt in zip(rows, points)
                     if np.isfinite(pt).all() and pt[1] > L + 0.3
                     and _reach_dist(xy, row, params) <= 1.0
                     and _iou(row[None, 1:5], incumbent[None, 1:5])[0, 0] < 0.3]
        if len(competing) != 1:
            return False, None
        current = competing[0]
        airborne_foot = current[7]
        track = []
        for j in range(idx - 1, -1, -1):
            prev_t = float(self.times[j])
            if t - prev_t > 0.45 or prev_t < rally_start_s:
                break
            if self.times[j + 1] - prev_t > 0.15:
                break
            prev_H = H_at(prev_t)
            if prev_H is None or not np.allclose(H, prev_H, rtol=1e-7, atol=1e-7):
                break
            prev = self.groups[prev_t]
            overlaps = _iou(current[None, 1:5], prev[:, 1:5])[0]
            choices = np.flatnonzero(overlaps >= 0.3)
            if len(choices) != 1:
                break
            current = prev[choices[0]]
            pt = to_court(H, current[None, 6:8])[0]
            if not np.isfinite(pt).all():
                break
            track.append((current, pt))
        # 只有连续两帧都落在远端场内，且相对于击球帧有可见的脚部抬升，
        # 才将较近的那帧作为起跳前的地面位置。
        def in_far(p):
            return 0 <= p[0] <= W and NET <= p[1] <= L

        for (row, pt), (_, older_pt) in zip(track, track[1:]):
            if (in_far(pt) and in_far(older_pt)
                    and row[7] - airborne_foot >= max(5.0, 0.04 * (row[4] - row[2]))
                    and np.linalg.norm(pt - older_pt) <= 0.8):
                return True, [float(pt[0]), float(pt[1])]
        # 有连续轨迹接近本场，才认为缺失锚点需要留空；邻场人不触发。
        if len(track) >= 2 and any(-0.3 <= pt[0] <= W + 0.3 and NET <= pt[1] <= L + 2.0
                                   for _, pt in track):
            return True, None
        return False, None
