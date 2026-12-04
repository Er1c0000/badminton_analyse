"""Select tracked observations supported by two consecutive reviewed hits."""
from __future__ import annotations

import math

import numpy as np

from .court import NET, load_court, to_court, to_image
from .hits import HitParams, _People, _court_H, _reach_dist
from .shuttle_track import link_tracks, load_blobs, remove_static, stitch_tracks


_ANCHOR_FRAMES = 3
_SIDE = {"A": "near", "B": "near", "far": "far"}


def _hit_boxes(hit: dict, people: _People, homography_at) -> np.ndarray:
    boxes = people.at(hit["t"])
    if not len(boxes):
        return boxes
    homography = homography_at(hit["t"])
    is_far = hit["hitter"] == "far"
    sides = to_court(homography, boxes[:, 6:8])[:, 1] >= NET
    boxes = boxes[sides == is_far]
    if not is_far and len(boxes) and hit.get("pos") is not None:
        foot = to_image(homography, [hit["pos"]])[0]
        index = np.argmin(np.linalg.norm(boxes[:, 6:8] - foot, axis=1))
        boxes = boxes[index:index + 1]
    return boxes


def _anchor(track: dict, hit: dict, boxes: np.ndarray, params: HitParams) -> tuple[int, float] | None:
    choices = []
    for frame, point in zip(track["f"], track["xy"]):
        gap = abs(frame - hit["frame"])
        if gap > _ANCHOR_FRAMES:
            continue
        for box in boxes:
            if _reach_dist(point, box, params, near=hit["hitter"] != "far") <= params.near_px:
                x1, y1, x2, y2 = box[1:5]
                upper_body = ((x1 + x2) / 2, y1 + (y2 - y1) / 4)
                choices.append((gap, math.dist(upper_body, point)))
    return min(choices, default=None)


def confirmed_points(video_id: str, start: float, end: float, fps: float,
                     hits: list[dict]) -> dict[int, tuple[float, float, int]]:
    margin = max(0.3, _ANCHOR_FRAMES / fps)
    params = HitParams()
    try:
        if not (load_court(video_id) or {}).get("segments"):
            return {}
        frames, _ = load_blobs(video_id, start - margin, end + margin)
        if not frames:
            return {}
        homography_at = _court_H(video_id)
        people = _People(video_id, window=(start - 0.11, end + 0.11))
    except FileNotFoundError:
        return {}

    tracks = link_tracks(remove_static(frames, fps, params.track), params.track)
    tracks = [track for track in stitch_tracks(tracks, params.track) if len(track["f"]) >= params.track.min_len]
    sides = [_SIDE.get(hit.get("hitter")) for hit in hits]
    matches = []
    for hit, side in zip(hits, sides):
        boxes = _hit_boxes(hit, people, homography_at) if side is not None else ()
        matches.append({i: match for i, track in enumerate(tracks)
                        if len(boxes) and (match := _anchor(track, hit, boxes, params)) is not None})

    selected = {}
    for i, (left, right) in enumerate(zip(hits, hits[1:])):
        first, last = left["frame"], right["frame"]
        if first >= last or sides[i] is None or sides[i + 1] is None or sides[i] == sides[i + 1]:
            continue
        starts, ends = matches[i:i + 2]
        shared = starts.keys() & ends.keys()
        if not shared:
            continue

        def rank(index: int) -> tuple:
            covered = sum(first <= frame <= last for frame in tracks[index]["f"])
            return -covered, starts[index][0] + ends[index][0], starts[index][1] + ends[index][1], index

        best = min(shared, key=rank)
        track = tracks[best]
        for frame, (x, y) in zip(track["f"], track["xy"]):
            if first <= frame <= last:
                selected[frame] = (x, y, best)
    return selected
