"""标准羽毛球双打场地模型 + 场地标定（画面像素 ↔ 球场米制坐标）。

坐标约定（见 CLAUDE.md）：从近端（离摄像机近的一端）看，
  x：横向 0–6.10 米，0 = 左侧双打边线，6.10 = 右侧双打边线
  y：纵向 0–13.40 米，0 = 近端底线，13.40 = 远端底线，球网在 y = 6.70
场地线（BWF 标准）：单打边线距双打边线 0.46 米；前发球线距网 1.98 米；
双打后发球线距底线 0.76 米；中线连接两条前发球线和底线。

标定：用户在画面上点出若干场线交点（至少 4 个，建议 6 个以上、分散在近端和远端），
用单应矩阵（地面是平面）把像素和米对应起来。之后：
- 主场选区 = 场地外框外扩一圈余量后投到画面上，不用手画
- 叠加层可以把整个场地模型画回画面，所有线都对上才说明标定准
- 后面的俯视站位、球路都用这个换算
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .paths import CONFIGS_DIR

W, L, NET = 6.10, 13.40, 6.70
SINGLES = 0.46          # 单打边线到双打边线
SHORT = 1.98            # 前发球线到网
LONG_D = 0.76           # 双打后发球线到底线

XS = {"L": 0.0, "l": SINGLES, "c": W / 2, "r": W - SINGLES, "R": W}
YS = {"near_base": 0.0, "near_long": LONG_D, "near_short": NET - SHORT, "net": NET,
      "far_short": NET + SHORT, "far_long": L - LONG_D, "far_base": L}

# 场地线：每条是两个端点（米）
LINES: dict[str, tuple[tuple[float, float], tuple[float, float]]] = {
    "左双打边线": ((0, 0), (0, L)), "右双打边线": ((W, 0), (W, L)),
    "左单打边线": ((SINGLES, 0), (SINGLES, L)), "右单打边线": ((W - SINGLES, 0), (W - SINGLES, L)),
    "近端底线": ((0, 0), (W, 0)), "远端底线": ((0, L), (W, L)),
    "近端双打后发球线": ((0, LONG_D), (W, LONG_D)), "远端双打后发球线": ((0, L - LONG_D), (W, L - LONG_D)),
    "近端前发球线": ((0, NET - SHORT), (W, NET - SHORT)), "远端前发球线": ((0, NET + SHORT), (W, NET + SHORT)),
    "近端中线": ((W / 2, 0), (W / 2, NET - SHORT)), "远端中线": ((W / 2, NET + SHORT), (W / 2, L)),
    "球网（地面投影）": ((0, NET), (W, NET)),
}

Y_NAMES = {"near_base": "近端底线", "near_long": "近端双打后发球线", "near_short": "近端前发球线", "net": "网下",
           "far_short": "远端前发球线", "far_long": "远端双打后发球线", "far_base": "远端底线"}
X_NAMES = {"L": "左双打边线", "l": "左单打边线", "c": "中线", "r": "右单打边线", "R": "右双打边线"}


def keypoints() -> dict[str, dict]:
    """所有可点的场线交点：{id: {"m": [x, y], "label": "近端底线 × 左双打边线"}}。中线只在发球区里存在。"""
    pts = {}
    for yk, y in YS.items():
        for xk, x in XS.items():
            if xk == "c" and yk == "net":
                continue                                  # 网下中点不是场线交点
            if xk == "c" and yk not in ("near_base", "near_long", "near_short", "far_short", "far_long", "far_base"):
                continue
            if xk in "lr" and yk == "net":
                continue
            pts[f"{yk}_{xk}"] = {"m": [round(x, 3), round(y, 3)], "label": f"{Y_NAMES[yk]} × {X_NAMES[xk]}"}
    return pts


def fit_homography(img_pts: np.ndarray, court_pts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """米 → 像素 的单应矩阵 H（3×3）和每个点的重投影误差（像素）。点数 ≥ 4。"""
    import cv2
    if len(img_pts) < 4:
        raise ValueError("至少要 4 个点")
    method = cv2.RANSAC if len(img_pts) >= 6 else 0
    H, _ = cv2.findHomography(np.asarray(court_pts, np.float64), np.asarray(img_pts, np.float64), method, 4.0)
    if H is None:
        raise ValueError("这几个点算不出变换：可能几乎在一条直线上，换几个分散的点")
    proj = to_image(H, court_pts)
    return H, np.hypot(*(proj - np.asarray(img_pts)).T)


def to_image(H: np.ndarray, pts_m) -> np.ndarray:
    p = np.c_[np.asarray(pts_m, float), np.ones(len(pts_m))] @ H.T
    return p[:, :2] / p[:, 2:3]


def to_court(H: np.ndarray, pts_px) -> np.ndarray:
    p = np.c_[np.asarray(pts_px, float), np.ones(len(pts_px))] @ np.linalg.inv(H).T
    return p[:, :2] / p[:, 2:3]


def project_lines(H: np.ndarray, samples: int = 24) -> dict[str, list[list[float]]]:
    """每条场地线投到画面上（分段采样成折线，避免直线穿过画面外时出错）。"""
    out = {}
    for name, (a, b) in LINES.items():
        ts = np.linspace(0, 1, samples)
        pts = np.outer(1 - ts, a) + np.outer(ts, b)
        out[name] = to_image(H, pts).round(1).tolist()
    return out


def court_roi(H: np.ndarray, margin_side: float = 0.8, margin_near: float = 0.3, margin_far: float = 1.5,
              samples: int = 8) -> list[list[float]]:
    """主场选区：场地外框外扩一圈投到画面上。
    近端（靠摄像机）只外扩 0.3 米：doubles03 里近端球员几乎不退到底线后（前 5 分钟只有 21 个脚点），
    而摄像机旁常站着等着上场或看球的人（机位 2 有约 3800 个脚点在底线后 0.3–1.2 米），外扩多了会把他们算进来。
    远端外扩 1.5 米：远端球员会退到底线后救球，而且远端的位置换算误差更大。两侧 0.8 米。"""
    x0, x1, y0, y1 = -margin_side, W + margin_side, -margin_near, L + margin_far
    edge = np.linspace(0, 1, samples, endpoint=False)
    ring = ([[x0 + (x1 - x0) * s, y0] for s in edge] + [[x1, y0 + (y1 - y0) * s] for s in edge]
            + [[x1 - (x1 - x0) * s, y1] for s in edge] + [[x0, y1 - (y1 - y0) * s] for s in edge])
    return to_image(H, ring).round(1).tolist()


def court_path(video_id: str) -> Path:
    return CONFIGS_DIR / f"{video_id}_court.json"


def load_court(video_id: str) -> dict | None:
    p = court_path(video_id)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
