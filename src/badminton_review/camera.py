"""检测摄像机有没有被碰动，把视频分成“机位稳定段”。

业余录像里手机被碰、支架下沉很常见（doubles03 在 5:04–5:14 被挪动过）。机位一变，
同一个主场选区就对不上画面了，所以每个稳定段要有自己的选区。

做法：每秒取一帧，只看画面上部（天花板和墙，没人走动），用相位相关算出和上一帧的平移；
平移突然变大的时间段记为“不稳定”，其余连续的时间段是稳定段。相邻稳定段之间整体位移很小（<3px）的合并。
输出 outputs/<编号>/camera.json。
"""
from __future__ import annotations

import json
from pathlib import Path

import av
import cv2
import numpy as np

from .paths import output_dir, resolve_video
from .progress import Progress

TOP_ROWS = 300          # 只用画面上部（720p 下约前 40%）
JUMP_PX = 3.0           # 相邻两秒平移超过这么多，算“在动”
MIN_STABLE_S = 10.0     # 稳定段至少这么长
SAME_PX = 3.0           # 两个稳定段之间整体位移小于这么多，视为同一个机位


def _shift(a: np.ndarray, b: np.ndarray, win: np.ndarray) -> tuple[float, float]:
    (dx, dy), _ = cv2.phaseCorrelate(a, b, win)
    return float(dx), float(dy)


def detect(video_id: str, step_s: float = 1.0) -> dict:
    path = resolve_video(video_id)
    with av.open(str(path)) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        duration = float(c.duration / 1e6)
        bar = Progress(f"机位检测 {video_id}", duration, unit="秒", rate_unit="次/秒")
        times, grays = [], []
        nxt = 0.0
        for fr in c.decode(s):
            if fr.time is None or fr.time < nxt:
                continue
            nxt += step_s
            g = fr.to_ndarray(format="gray")[:TOP_ROWS].astype(np.float32)
            times.append(float(fr.time)); grays.append(cv2.GaussianBlur(g, (5, 5), 0))
            bar.update(fr.time)
        bar.finish()
    win = cv2.createHanningWindow(grays[0].shape[::-1], cv2.CV_32F)
    steps = [(0.0, 0.0)] + [_shift(grays[i - 1], grays[i], win) for i in range(1, len(grays))]
    moving = np.array([np.hypot(dx, dy) > JUMP_PX for dx, dy in steps])
    # 连续不动的帧组成稳定段
    stable, i = [], 0
    while i < len(times):
        if moving[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(times) and not moving[j + 1]:
            j += 1
        if times[j] - times[i] >= MIN_STABLE_S:
            stable.append([i, j])
        i = j + 1
    # 每个稳定段相对第一段的整体位移（用段中间的帧比较）；位移很小的相邻段合并
    ref = grays[(stable[0][0] + stable[0][1]) // 2] if stable else grays[0]
    segs = []
    for a, b in stable:
        dx, dy = _shift(ref, grays[(a + b) // 2], win)
        if segs and np.hypot(dx - segs[-1]["shift_px"][0], dy - segs[-1]["shift_px"][1]) < SAME_PX:
            segs[-1]["to_s"] = times[b]
            continue
        segs.append({"from_s": times[a], "to_s": times[b], "shift_px": [round(dx, 1), round(dy, 1)]})
    # 稳定段之间（以及开头、结尾）不在任何段里的时间就是“摄像机在动”
    if segs:
        segs[0]["from_s"] = 0.0
        segs[-1]["to_s"] = duration
    unstable = [[segs[k]["to_s"], segs[k + 1]["from_s"]] for k in range(len(segs) - 1)
                if segs[k + 1]["from_s"] - segs[k]["to_s"] > step_s * 1.5]
    result = {"video_id": video_id, "duration_s": duration, "step_s": step_s,
              "segments": [{**sg, "from_s": round(sg["from_s"], 2), "to_s": round(sg["to_s"], 2)} for sg in segs],
              "unstable": [[round(a, 2), round(b, 2)] for a, b in unstable],
              "method": "画面上部相位相关；shift_px 是天花板区域的位移，地面因为视差会更大",
              "note": "只有 1 段表示整段录像机位没变"}
    out = output_dir(video_id) / "camera.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[机位] {video_id}：{len(segs)} 个稳定段" + "".join(
        f"\n   {sg['from_s']:7.1f}–{sg['to_s']:7.1f} 秒  相对第一段 ({sg['shift_px'][0]:+.1f}, {sg['shift_px'][1]:+.1f}) px" for sg in result["segments"])
        + (f"\n   摄像机在动：{result['unstable']}" if unstable else ""), flush=True)
    return result
