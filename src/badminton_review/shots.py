"""从已确认击球生成接球人脚点之间的球路；不推算空中球的地面位置。"""
from __future__ import annotations

import json
import math

from .court import W, L, NET
from .paths import LABELS_DIR, OUTPUTS_DIR, CONFIGS_DIR
from .segment import load_final_segments


def _point(value):
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    try:
        x, y = map(float, value)
        return [round(x, 2), round(y, 2)] if math.isfinite(x) and math.isfinite(y) else None
    except (TypeError, ValueError):
        return None


def _side(who):
    return 'near' if who in ('A', 'B') else 'far' if who == 'far' else None


def _zone(point):
    """按近端视角划分半场；网线归远端，外侧边界包含在场内。"""
    if point is None:
        return None
    x, y = point
    if not (0 <= x <= W and 0 <= y <= L):
        return None
    side = 'near' if y < NET else 'far'
    depth = (NET - y) / NET if side == 'near' else (y - NET) / (L - NET)
    row = ('front', 'mid', 'back')[min(int(depth * 3), 2)]
    col = ('left', 'center', 'right')[min(int(x / W * 3), 2)]
    return f'{side}_{row}_{col}'


def _direction(start, end, start_zone, end_zone, hitter):
    if not start_zone or not end_zone:
        return None
    start_side, end_side = start_zone.split('_', 1)[0], end_zone.split('_', 1)[0]
    if start_side != _side(hitter) or start_side == end_side:
        return None
    dx, dy = end[0] - start[0], end[1] - start[1]
    return 'cross' if abs(dx) >= 0.5 * abs(dy) else 'straight'


def _near_point(hit, seg, tracks):
    pt = _point(hit.get('pos'))
    if pt is not None:
        return pt, 'annotation'
    who, t = hit.get('hitter'), hit['t']
    for rally in tracks.get('rallies', []):
        if not (rally['start_s'] <= t <= rally['end_s']):
            continue
        points = [p for p in rally.get(who, []) if seg['start_s'] <= p[0] <= seg['end_s']]
        if points:
            p = min(points, key=lambda p: abs(p[0] - t))
            if abs(p[0] - t) <= 0.15:
                return _point(p[1:3]), 'identity'
    return None, None


def _far_point(hit, events, people, H_at, seg, jump_positions):
    from .court import to_court
    import numpy as np
    matches = [e for e in events if e['side'] == 'far' and seg['start_s'] <= e['t'] <= seg['end_s']
               and abs(e['f'] - hit['frame']) <= 3]
    matches.sort(key=lambda e: (abs(e['f'] - hit['frame']), -e['score']))
    for event in matches:
        rows = people.at(event['t'])
        if not len(rows):
            continue
        box = np.asarray(event['box'])
        # 候选保存了被选中的人框；只接受同一帧中可明确对应的人。
        distances = np.max(np.abs(rows[:, 1:5] - box), axis=1)
        index = int(np.argmin(distances))
        if distances[index] > 1:
            continue
        jumping, ground_point = jump_positions.resolve(event, rows[index], H_at, seg['start_s'])
        if jumping:
            return (_point(ground_point), 'far_pre_jump') if ground_point is not None else (None, None)
        pt = _point(to_court(H_at(event['t']), rows[index:index + 1, 6:8])[0].tolist())
        if pt and 0 <= pt[0] <= W and NET <= pt[1] <= L:
            return pt, 'far_candidate'
    return None, None


def shots(video_id: str) -> dict:
    path = LABELS_DIR / f'{video_id}_hits.json'
    result = {'video_id': video_id, 'rallies': []}
    if not path.exists():
        return result
    labels = json.loads(path.read_text(encoding='utf-8'))
    done = labels.get('done_rallies') or []
    if not done:
        return result
    segments = load_final_segments(video_id)
    tracks_path = OUTPUTS_DIR / video_id / 'near_tracks.json'
    tracks = json.loads(tracks_path.read_text(encoding='utf-8')) if tracks_path.exists() else {}
    # 没有追球、检测或标定数据时保留空位置，避免为展示球路强制生成文件。
    base = OUTPUTS_DIR / video_id
    has_far = ((base / 'shuttle_blobs.csv').exists() and (CONFIGS_DIR / f'{video_id}_court.json').exists())
    people = H_at = blobs = jump_positions = None
    far_ready = has_far
    for index, seg in enumerate(segments, 1):
        if not any(abs(seg['start_s'] - d) < 0.05 for d in done):
            continue
        hits = sorted((h for h in labels.get('hits', []) if seg['start_s'] <= h['t'] <= seg['end_s']), key=lambda h: (h['frame'], h['t']))
        unique = []
        for h in hits:
            if unique and h['frame'] == unique[-1]['frame']:
                continue
            unique.append(h)
        events = []
        if far_ready and any(h.get('hitter') == 'far' for h in unique):
            try:
                from .hits import _People, _Blobs, _court_H, HitParams, candidates
                from .receiver import FarJumpPositions
                if people is None:
                    people, H_at, blobs = _People(video_id), _court_H(video_id), _Blobs(video_id)
                    jump_positions = FarJumpPositions(video_id)
                events = candidates(video_id, seg, people, H_at, HitParams(), blobs)
            except (FileNotFoundError, ValueError, IndexError, KeyError):
                far_ready = False
        shots_out = []
        for n, h in enumerate(unique, 1):
            who = h.get('hitter')
            pos, source = (None, None)
            if who in ('A', 'B'):
                pos, source = _near_point(h, seg, tracks)
            elif who == 'far' and events:
                pos, source = _far_point(h, events, people, H_at, seg, jump_positions)
            src = h.get('src', 'manual')
            shots_out.append({'shot_id': n, 'hit_time_s': h['t'], 'hit_frame': h['frame'], 'hitter': who,
                              'hitter_source': 'auto' if src == 'auto' else 'manual', 'start_m': pos,
                              'start_source': source, 'end_m': None, 'end_source': None, 'end_position_source': None})
        for a, b in zip(shots_out, shots_out[1:]):
            if _side(a['hitter']) and _side(b['hitter']) and _side(a['hitter']) != _side(b['hitter']) and b['start_m'] is not None:
                a['end_m'], a['end_source'] = b['start_m'], 'receiver'
                a['end_position_source'] = b['start_source']
        for shot in shots_out:
            shot['start_zone'] = _zone(shot['start_m'])
            shot['end_zone'] = _zone(shot['end_m'])
            shot['direction'] = _direction(shot['start_m'], shot['end_m'], shot['start_zone'], shot['end_zone'], shot['hitter'])
        result['rallies'].append({'rally_id': seg.get('id', index), 'start_s': seg['start_s'], 'end_s': seg['end_s'], 'shots': shots_out})
    return result
