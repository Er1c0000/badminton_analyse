"""独立检验场地标定：把场地模型的每条线投到画面上，量它离画面里真实白线有多远。

做法：每个机位段取 25 帧求中位数（把走动的人抹掉，只剩场地），找出白色像素（亮、不饱和），
做距离变换；每条投影线采样 60 个点（只取落在画面内的），看这些点到最近白色像素的距离中位数。
线对上了，这个距离应该只有 1–3 像素；某条线偏大，说明标定在那一片不准（或者那条线被挡住了）。
同时输出叠加图 outputs/<编号>/court_check_<段>.jpg 方便目视检查。
"""
from __future__ import annotations

import json
import sys

import av
import cv2
import numpy as np

from .court import LINES, load_court, to_image
from .paths import output_dir, resolve_video


def background(video_id: str, t0: float, t1: float, n: int = 25) -> np.ndarray:
    ts = np.linspace(t0 + 2, t1 - 2, n)
    frames = []
    with av.open(str(resolve_video(video_id))) as c:
        s = c.streams.video[0]
        for t in ts:
            c.seek(int(t / s.time_base), stream=s)
            for fr in c.decode(s):
                if fr.time is not None and fr.time >= t:
                    frames.append(fr.to_ndarray(format="bgr24")); break
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


def white_mask(bgr: np.ndarray, floor: np.ndarray | None = None) -> np.ndarray:
    """场地线 = 比周围地面明显亮的细线。用局部对比度（白顶帽变换）而不是绝对亮度 / 饱和度：
    远端的线又细又淡、还带点地面的绿色（饱和度 40–80），按绝对阈值会整片漏掉（第一版就是这样，
    导致远端误报偏 20–40px）。只看场地附近的地面（floor），否则天花板灯、墙、网柱也会被当成线，
    掩码太密，什么线都“对得上”。
    局限：这个检验只能发现“垂直于线方向”的偏差；本机位下场地线大多接近水平，沿线方向的平移查不出来，
    要靠标定点之间的一致性（拟合残差）来保证。"""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    tophat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
    m = (tophat > 25).astype(np.uint8)
    return m if floor is None else m & floor


def check(video_id: str) -> list[dict]:
    cal = load_court(video_id)
    if not cal:
        raise SystemExit(f"{video_id} 还没有场地标定")
    cam = output_dir(video_id) / "camera.json"
    camsegs = json.loads(cam.read_text(encoding="utf-8"))["segments"] if cam.exists() else None
    out = []
    for k, seg in enumerate(sorted(cal["segments"], key=lambda s: s["from_s"])):
        if camsegs:
            cs = min(camsegs, key=lambda c: abs(c["from_s"] - seg["from_s"]) if seg["from_s"] > 0 else c["from_s"])
            t0, t1 = cs["from_s"], cs["to_s"]
        else:
            t0, t1 = 0.0, 600.0
        bg = background(video_id, t0, t1)
        h, w = bg.shape[:2]
        H = np.array(seg["H"])
        from .court import court_roi
        floor = np.zeros((h, w), np.uint8)
        cv2.fillPoly(floor, [np.array(court_roi(H, margin_side=1.5, margin_near=2.0, margin_far=2.0), np.int32)], 1)
        mask = white_mask(bg, floor)
        dist = cv2.distanceTransform((1 - mask).astype(np.uint8), cv2.DIST_L2, 3)
        vis = bg.copy()
        rows = []
        for name, (a, b) in LINES.items():
            if "网" in name:
                continue                                    # 网下没有画线
            ts = np.linspace(0, 1, 60)
            pts = to_image(H, np.outer(1 - ts, a) + np.outer(ts, b))
            inside = (pts[:, 0] >= 2) & (pts[:, 0] < w - 2) & (pts[:, 1] >= 2) & (pts[:, 1] < h - 2)
            if inside.sum() < 8:
                continue
            p = pts[inside]
            d = dist[p[:, 1].astype(int), p[:, 0].astype(int)]
            rows.append({"line": name, "median_px": round(float(np.median(d)), 1), "p80_px": round(float(np.percentile(d, 80)), 1), "n": int(inside.sum())})
            color = (0, 200, 0) if np.median(d) <= 3 else (0, 200, 255) if np.median(d) <= 6 else (0, 0, 255)
            cv2.polylines(vis, [p.astype(np.int32)], False, color, 2)
        cv2.imwrite(str(output_dir(video_id) / f"court_check_{k + 1}.jpg"), vis, [cv2.IMWRITE_JPEG_QUALITY, 85])
        out.append({"segment": k + 1, "from_s": seg["from_s"], "lines": rows})
        print(f"== {video_id} 机位段 {k + 1}（从 {seg['from_s']:.0f} 秒起，{len(seg['points'])} 个点）：投影线到最近白线的距离")
        for r in sorted(rows, key=lambda r: -r["median_px"]):
            flag = "✅" if r["median_px"] <= 3 else "⚠️" if r["median_px"] <= 6 else "❌"
            print(f"   {flag} {r['line']:10s} 中位 {r['median_px']:4.1f}px（80% 分位 {r['p80_px']:4.1f}px，{r['n']} 个采样点在画面内）")
    return out


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    check(sys.argv[1])
