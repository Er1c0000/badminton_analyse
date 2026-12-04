"""原片像素坐标下的轨迹窗口；只控制显示连线，不修改球点。"""
from __future__ import annotations

import csv
import json
import math
from functools import lru_cache
from pathlib import Path

from .paths import LABELS_DIR, OUTPUTS_DIR, resolve_video


def _signature(path: Path) -> tuple[str, int, int]:
    stat = path.stat()
    return str(path), stat.st_mtime_ns, stat.st_size


@lru_cache(maxsize=4)
def _read_rows(path: str, mtime_ns: int, size: int) -> tuple[tuple, ...]:
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            source = row["source"]
            try:
                x, y = float(row["x"]), float(row["y"])
                if not math.isfinite(x) or not math.isfinite(y):
                    raise ValueError
            except ValueError:
                x = y = None
            if source not in ("detected", "interpolated") or x is None:
                source, x, y = "missing", None, None
            rows.append((int(row["frame_index"]), float(row["timestamp_s"]), x, y, source))
    return tuple(rows)


@lru_cache(maxsize=8)
def _video_geometry(path: str, mtime_ns: int, size: int) -> tuple[int, float]:
    import av
    with av.open(path) as container:
        stream = container.streams.video[0]
        return stream.codec_context.width, float(stream.average_rate or 30)


def _reviewed_hits(video_id: str, start: float, end: float) -> list[dict] | None:
    path = LABELS_DIR / f"{video_id}_hits.json"
    try:
        labels = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return None
    if not any(abs(start - done) < 0.05 for done in labels.get("done_rallies") or []):
        return None

    from .segment import load_final_segments

    try:
        segments = load_final_segments(video_id)
    except FileNotFoundError:
        return None
    if not any(seg["start_s"] == start and seg["end_s"] == end for seg in segments):
        return None
    return sorted((hit for hit in labels.get("hits") or [] if start <= hit["t"] < end),
                  key=lambda hit: hit["frame"])


def trajectory(video_id: str, start: float, end: float, *, mode: str = "raw") -> dict:
    if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end:
        raise ValueError("start 和 end 须为有限数字，且满足 0 ≤ start < end")
    csv_path = OUTPUTS_DIR / video_id / "shuttle.csv"
    if mode not in ("auto", "raw"):
        raise ValueError("mode must be auto or raw")
    rows = _read_rows(*_signature(csv_path))
    width, fps = _video_geometry(*_signature(resolve_video(video_id)))
    hits = _reviewed_hits(video_id, start, end)
    confirmed = mode == "auto" and hits is not None
    candidates = {}
    if confirmed and len(hits) >= 2:
        from .trajectory_confirmed import confirmed_points

        candidates = confirmed_points(video_id, start, end, fps, hits)
    points = []
    summary = dict(detected=0, interpolated=0, missing=0, jumps=0)
    previous = None
    for frame, t, x, y, source in rows:
        if not start <= t < end:
            continue
        track_id = None
        if confirmed:
            x, y, track_id = candidates.get(frame, (None, None, None))
            source = "missing" if x is None else "detected"
        link = jump = False
        if previous is not None and x is not None and previous[2] is not None and track_id == previous[4]:
            dt = t - previous[1]
            # 仅连续帧、正时间差且间隔不超过 0.2 秒参与连线。
            if frame == previous[0] + 1 and 0 < dt <= 0.2:
                jump = math.hypot(x - previous[2], y - previous[3]) > width * 0.1 * dt * 30
                link = not jump
        points.append(dict(frame=frame, t=t, x=x, y=y, source=source, link=link, jump=jump))
        summary[source] += 1
        summary["jumps"] += int(jump)
        previous = (frame, t, x, y, track_id)
    return dict(video_id=video_id, start_s=start, end_s=end, points=points, summary=summary,
                mode="confirmed" if confirmed else "raw", confirmed_available=hits is not None)
