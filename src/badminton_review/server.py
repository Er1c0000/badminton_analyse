"""本地工作台服务器：.\\run.bat web [编号]

只监听 127.0.0.1。页面只通过下面这些接口读写数据（见 docs/frontend.md）：

GET  /                              工作台页面（web/index.html）
GET  /static/<路径>                  web/ 下的静态文件
GET  /media/<编号>                   原片，支持 Range（拖动进度条）
GET  /api/videos                    视频列表和各自已有的数据
GET  /api/<编号>/segments            当前用的切片：有人工修正用人工的，否则用自动的
POST /api/<编号>/segments            保存人工修正到 labels/<编号>_segments.json
GET  /api/<编号>/roi                 主场选区
POST /api/<编号>/roi                 保存手动调整后的主场选区到 configs/<编号>_roi.json（configs 在 git 里，可回退）
GET  /api/<编号>/data/<名字>          outputs/<编号>/web/<名字>.json（build-web 生成）
GET  /api/<编号>/court               场地模型、已保存的标定（投影出的场地线、自动选区）、机位段
GET  /api/<编号>/frames/persons      叠加层用：各采样时刻的人框和脚点
GET  /api/<编号>/frames/shuttle      叠加层用：每帧的球位置（检出 / 插值 / 缺失）
GET  /api/<编号>/trajectory         原片像素轨迹窗口（start、end）
GET  /api/<编号>/frames/court        俯视站位用：各采样时刻主场内的人脚点（球场坐标，米）
GET  /api/<编号>/near_tracks         近端两人每一分的轨迹 A、B、分局、两人相对位置（identity 命令生成）
GET  /api/<编号>/stats?filter=&t=    站位分析：三张热度图（所有人 / A / B）、分区占比、两人站位统计（analysis.py）
GET  /api/<编号>/hits                人工标注的击球（labels/<编号>_hits.json）
POST /api/<编号>/hits                保存人工标注的击球（整份覆盖）
GET  /api/<编号>/hits_auto           自动检测的击球（hits 命令生成）
POST /api/<编号>/games               {action: split|join|swap, t}：修正分局 / 对调 A、B，存到 labels/<编号>_games.json
POST /api/<编号>/court               {from_s, points, dry_run}：拟合并保存场地标定到 configs/<编号>_court.json
"""
from __future__ import annotations

import json
import mimetypes
import os
import re
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .paths import CONFIGS_DIR, LABELS_DIR, OUTPUTS_DIR, RAW_DIR, ROOT, resolve_video

WEB_DIR = ROOT / "web"
ID_RE = r"([A-Za-z0-9]+)"


def code_version() -> str:
    """后端代码版本：src/badminton_review 下 .py 文件的最新修改时间。
    页面拿它和服务器启动时的版本比较，不一致就提示重启（Python 服务器不会自动加载新代码）。"""
    pkg = Path(__file__).parent
    return str(int(max(p.stat().st_mtime for p in pkg.glob("*.py"))))


def web_version() -> str:
    """前端文件版本：web/ 下文件的最新修改时间。页面加载时记下它，之后变了就提示刷新。"""
    return str(int(max((p.stat().st_mtime for p in WEB_DIR.rglob("*") if p.is_file()), default=0)))


STARTED_VERSION = code_version()
RESTART_EXIT_CODE = 3          # 由“启动工作台.bat”（launcher.py）托管时，用这个退出码表示“请重启我”
SUPERVISED = os.environ.get("BR_SUPERVISED") == "1"

mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")


def video_ids() -> list[str]:
    return sorted({p.name.split("_")[0] for p in RAW_DIR.glob("*.mp4")})


def _duration(vid: str) -> float | None:
    for name in ("persons_meta.json", "persons_far_meta.json"):
        p = OUTPUTS_DIR / vid / name
        if p.exists():
            d = json.loads(p.read_text(encoding="utf-8")).get("duration_s")
            if d:
                return float(d)
    try:
        import av
        with av.open(str(resolve_video(vid))) as c:
            return c.duration / 1e6 if c.duration else None
    except Exception:
        return None


def video_info(vid: str) -> dict:
    out = OUTPUTS_DIR / vid
    path = resolve_video(vid)
    return {
        "id": vid,
        "file": path.name,
        "duration_s": _duration(vid),
        "has": {
            "segments_auto": (out / "segments.json").exists(),
            "segments_manual": (LABELS_DIR / f"{vid}_segments.json").exists(),
            "persons": (out / "persons.csv").exists(),
            "persons_far": (out / "persons_far.csv").exists(),
            "shuttle": (out / "shuttle.csv").exists(),
            "court": (CONFIGS_DIR / f"{vid}_court.json").exists(),
            "near_tracks": (out / "near_tracks.json").exists() or (out / "near_feats.npz").exists(),
            "hits_manual": (LABELS_DIR / f"{vid}_hits.json").exists(),
            "hits_auto": (out / "hits_auto.json").exists(),
            "signals": (out / "signals.csv").exists(),
            "roi": (CONFIGS_DIR / f"{vid}_roi.json").exists(),
            "web_data": sorted(p.stem for p in (out / "web").glob("*.json")) if (out / "web").exists() else [],
        },
    }


_FRAME_CACHE: dict[tuple, dict] = {}


def _frame_data(vid: str, kind: str) -> dict:
    """叠加层用的逐帧数据（按文件修改时间缓存）：
    persons：{t: [采样时刻...], p: [[[x1,y1,x2,y2,conf,foot_x,foot_y,far], ...], ...]}（远端放大检测 far=1）
    shuttle：{fps, x: [...], y: [...], s: "dim..."}（每帧一个：d=模型检出 i=插值补点 m=缺失）"""
    import csv
    out = OUTPUTS_DIR / vid
    files = {"persons": [out / "persons.csv", out / "persons_far.csv"], "shuttle": [out / "shuttle.csv"],
             "court": [out / "persons.csv"]}[kind]
    files = [f for f in files if f.exists()]
    if not files:
        raise FileNotFoundError(f"还没有 {kind} 数据，先运行 .\\run.bat process {vid}")
    if kind == "court":   # 选区、标定、机位、切割参数变了都要重算
        files += [f for f in (out / "persons_far.csv", out / "camera.json", CONFIGS_DIR / f"{vid}_court.json",
                              CONFIGS_DIR / f"{vid}_roi.json", CONFIGS_DIR / f"{vid}_segment.json") if f.exists()]
    key = (vid, kind, tuple((str(f), f.stat().st_mtime) for f in files))
    if key in _FRAME_CACHE:
        return _FRAME_CACHE[key]
    if kind == "court":
        from .positions import court_positions
        data = court_positions(vid)
    elif kind == "persons":
        groups: dict[float, list] = {}
        for f in files:
            far = 1 if f.name.endswith("_far.csv") else 0
            with f.open(encoding="utf-8") as fh:
                for r in csv.DictReader(fh):
                    groups.setdefault(round(float(r["t"]), 3), []).append(
                        [round(float(r[k]), 1) for k in ("x1", "y1", "x2", "y2")] + [round(float(r["conf"]), 2),
                         round(float(r["foot_x"]), 1), round(float(r["foot_y"]), 1), far])
        ts = sorted(groups)
        data = {"t": ts, "p": [groups[t] for t in ts]}
    else:
        xs, ys, ss, ts = [], [], [], []
        with files[0].open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                ts.append(float(r["timestamp_s"]))
                ok = r["x"] not in ("", "nan")
                xs.append(round(float(r["x"]), 1) if ok else None); ys.append(round(float(r["y"]), 1) if ok else None)
                ss.append({"detected": "d", "interpolated": "i"}.get(r["source"], "m"))
        fps = (len(ts) - 1) / (ts[-1] - ts[0]) if len(ts) > 1 and ts[-1] > ts[0] else 30.0
        data = {"fps": round(fps, 4), "t0": ts[0] if ts else 0.0, "x": xs, "y": ys, "s": "".join(ss)}
    _FRAME_CACHE.clear() if len(_FRAME_CACHE) > 8 else None
    _FRAME_CACHE[key] = data
    return data


_TRACKS_CACHE: dict[str, tuple[float, dict]] = {}


def _near_tracks(vid: str) -> dict | None:
    """近端 A、B 轨迹和分局（outputs/<编号>/near_tracks.json），每一分加上两人相对位置的逐时刻结果 pair。
    分段或分局修正变了先重算（约 3 秒）。没有数据返回 None。"""
    from .analysis import pair_series
    from .identity import build_tracks, tracks_stale
    if tracks_stale(vid):
        build_tracks(vid)
    path = OUTPUTS_DIR / vid / "near_tracks.json"
    if not path.exists():
        return None
    mt = path.stat().st_mtime
    if vid in _TRACKS_CACHE and _TRACKS_CACHE[vid][0] == mt:
        return _TRACKS_CACHE[vid][1]
    data = json.loads(path.read_text(encoding="utf-8"))
    for r in data.get("rallies", []):
        r["pair"] = pair_series(r)
    _TRACKS_CACHE[vid] = (mt, data)
    return data


class Handler(BaseHTTPRequestHandler):
    server_version = "badminton-review/1"

    def log_message(self, fmt, *args):
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    # ---------- 工具 ----------
    def _json(self, obj, code: int = 200) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _error(self, code: int, msg: str) -> None:
        self._json({"error": msg}, code)

    def _file(self, path: Path, cache: bool = False) -> None:
        if not path.is_file():
            return self._error(404, f"找不到 {path.name}")
        size = path.stat().st_size
        ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        if ctype.startswith("text/") or ctype.endswith("javascript") or ctype.endswith("json"):
            ctype += "; charset=utf-8"
        rng = self.headers.get("Range")
        start, end = 0, size - 1
        if rng:
            m = re.match(r"bytes=(\d*)-(\d*)", rng)
            if m and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = int(m.group(2)) if m.group(2) else size - 1
                else:  # bytes=-N：最后 N 字节
                    start = max(0, size - int(m.group(2)))
                end = min(end, size - 1)
        length = end - start + 1
        self.send_response(206 if rng else 200)
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(length))
        if rng:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
        self.end_headers()
        if self.command == "HEAD":
            return
        with path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            try:
                while remaining > 0:
                    chunk = fh.read(min(1 << 20, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            except (ConnectionResetError, BrokenPipeError, ConnectionAbortedError):
                pass  # 浏览器拖动进度条时会主动断开旧请求

    # ---------- 路由 ----------
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        p = url.path
        if p in ("/", "/index.html"):
            return self._file(WEB_DIR / "index.html")
        if p.startswith("/static/"):
            target = (WEB_DIR / p[len("/static/"):]).resolve()
            if not target.is_relative_to(WEB_DIR.resolve()):
                return self._error(403, "禁止访问")
            return self._file(target)
        if m := re.fullmatch(rf"/media/{ID_RE}", p):
            try:
                return self._file(resolve_video(m.group(1)), cache=True)
            except FileNotFoundError as exc:
                return self._error(404, str(exc))
        if p == "/api/version":
            return self._json({"running": STARTED_VERSION, "on_disk": code_version(), "web": web_version(),
                               "can_restart": SUPERVISED, "app": "badminton-review"})
        if p == "/api/videos":
            return self._json({"videos": [video_info(v) for v in video_ids()]})
        if m := re.fullmatch(rf"/api/{ID_RE}/segments", p):
            return self._get_segments(m.group(1), parse_qs(url.query))
        if m := re.fullmatch(rf"/api/{ID_RE}/roi", p):
            path = CONFIGS_DIR / f"{m.group(1)}_roi.json"
            if not path.exists():
                return self._error(404, f"还没有主场选区 configs/{path.name}")
            data = json.loads(path.read_text(encoding="utf-8"))
            cam = OUTPUTS_DIR / m.group(1) / "camera.json"
            data["camera"] = json.loads(cam.read_text(encoding="utf-8")) if cam.exists() else None
            return self._json(data)
        if m := re.fullmatch(rf"/api/{ID_RE}/court", p):
            return self._json(self._court_payload(m.group(1)))
        if m := re.fullmatch(rf"/api/{ID_RE}/frames/(persons|shuttle|court)", p):
            try:
                return self._json(_frame_data(m.group(1), m.group(2)))
            except FileNotFoundError as exc:
                return self._error(404, str(exc))
        if m := re.fullmatch(rf"/api/{ID_RE}/trajectory", p):
            from .trajectory import trajectory
            q = parse_qs(url.query, keep_blank_values=True)
            try:
                if len(q.get("start", [])) != 1 or len(q.get("end", [])) != 1:
                    raise ValueError("需要各提供一个 start 和 end")
                modes = q.get("mode", ["raw"])
                if len(modes) != 1:
                    raise ValueError("只能提供一个 mode")
                return self._json(trajectory(m.group(1), float(q["start"][0]), float(q["end"][0]), mode=modes[0]))
            except (ValueError, FileNotFoundError) as exc:
                return self._error(404 if isinstance(exc, FileNotFoundError) else 400, str(exc))
        if m := re.fullmatch(rf"/api/{ID_RE}/near_tracks", p):
            data = _near_tracks(m.group(1))
            if data is None:
                return self._error(404, f"还没有近端身份数据，先运行 .\\run.bat identity {m.group(1)}")
            return self._json(data)
        if m := re.fullmatch(rf"/api/{ID_RE}/hits", p):
            path = LABELS_DIR / f"{m.group(1)}_hits.json"
            data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"video_id": m.group(1), "hits": [], "done_rallies": []}
            return self._json(data)
        if m := re.fullmatch(rf"/api/{ID_RE}/shots", p):
            from .shots import shots
            try:
                return self._json(shots(m.group(1)))
            except FileNotFoundError as exc:
                return self._error(404, str(exc))
        if m := re.fullmatch(rf"/api/{ID_RE}/hits_auto", p):
            path = OUTPUTS_DIR / m.group(1) / "hits_auto.json"
            if not path.exists():
                return self._error(404, f"还没有自动击球结果，先运行 .\\run.bat hits {m.group(1)}")
            return self._file(path)
        if m := re.fullmatch(rf"/api/{ID_RE}/stats", p):
            from .analysis import stats
            vid, q = m.group(1), parse_qs(urlparse(self.path).query)
            flt = (q.get("filter") or ["rally"])[0]
            t = float(q["t"][0]) if q.get("t") and q["t"][0] not in ("", "null") else None
            try:
                return self._json(stats(vid, flt, t, _frame_data(vid, "court"), _near_tracks(vid)))
            except (FileNotFoundError, ValueError) as exc:
                return self._error(404 if isinstance(exc, FileNotFoundError) else 400, str(exc))
        if m := re.fullmatch(rf"/api/{ID_RE}/data/([A-Za-z0-9_]+)", p):
            path = OUTPUTS_DIR / m.group(1) / "web" / f"{m.group(2)}.json"
            if not path.exists():
                return self._error(404, f"还没有 {m.group(2)} 数据，先运行 .\\run.bat build-web {m.group(1)}")
            return self._file(path)
        return self._error(404, "not found")

    def do_POST(self):
        p = urlparse(self.path).path
        if p == "/api/restart":
            if not SUPERVISED:
                return self._error(409, "这个服务不是用“启动工作台.bat”启动的，没法在页面里重启。"
                                        "请在终端按 Ctrl+C 后重新运行，或者关掉终端后双击“启动工作台.bat”")
            self._json({"restarting": True})
            threading.Timer(0.3, lambda: os._exit(RESTART_EXIT_CODE)).start()
            return None
        if m := re.fullmatch(rf"/api/{ID_RE}/roi", p):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            return self._save_roi(m.group(1), data)
        if m := re.fullmatch(rf"/api/{ID_RE}/court", p):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            return self._save_court(m.group(1), data)
        if m := re.fullmatch(rf"/api/{ID_RE}/hits", p):
            return self._save_hits(m.group(1), json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")))
        if m := re.fullmatch(rf"/api/{ID_RE}/games", p):
            return self._edit_games(m.group(1), json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8")))
        if m := re.fullmatch(rf"/api/{ID_RE}/segments", p):
            vid = m.group(1)
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            for k in ("loaded_from", "video_url", "sources"):
                data.pop(k, None)
            LABELS_DIR.mkdir(exist_ok=True)
            path = LABELS_DIR / f"{vid}_segments.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return self._json({"saved": path.relative_to(ROOT).as_posix()})
        return self._error(404, "not found")

    def _save_hits(self, vid: str, data: dict) -> None:
        """人工标注的击球：{fps, hits: [{t, frame, hitter: A|B|far|null, pos: [x, y]|null, src: manual|auto|auto-edited}],
        done_rallies: [起点...], review_s: {起点: 这一分确认花的秒数}}。
        整份覆盖保存到 labels/<编号>_hits.json（页面每次改动自动保存）。"""
        hits = data.get("hits")
        if not isinstance(hits, list) or any(not isinstance(h.get("t"), (int, float)) for h in hits):
            return self._error(400, "hits 格式不对：需要 [{t, frame, hitter}]")
        out = {"video_id": vid, "fps": data.get("fps"), "edited": data.get("edited"),
               "hits": sorted(hits, key=lambda h: h["t"]), "done_rallies": sorted(set(data.get("done_rallies") or [])),
               "review_s": data.get("review_s") or {}}
        LABELS_DIR.mkdir(exist_ok=True)
        path = LABELS_DIR / f"{vid}_hits.json"
        path.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
        return self._json({"saved": path.relative_to(ROOT).as_posix(), "count": len(hits)})

    def _edit_games(self, vid: str, data: dict) -> None:
        """{action: split|join|swap, t: 这一分的起点}：再点一次同样的操作就撤销。存到 labels/<编号>_games.json 并重算。"""
        from .identity import build_tracks, corrections_path, load_corrections
        action, t = data.get("action"), data.get("t")
        if action not in ("split", "join", "swap") or not isinstance(t, (int, float)):
            return self._error(400, "参数不对：需要 action（split / join / swap）和 t（这一分的起点）")
        corr = load_corrections(vid)
        hit = [x for x in corr[action] if abs(x - t) < 0.05]
        if hit:
            corr[action] = [x for x in corr[action] if x not in hit]
        else:
            corr[action].append(round(float(t), 2))
            other = {"split": "join", "join": "split"}.get(action)
            if other:      # 拆和合是相反的操作，同一分只留最后一次
                corr[other] = [x for x in corr[other] if abs(x - t) >= 0.05]
        LABELS_DIR.mkdir(exist_ok=True)
        path = corrections_path(vid)
        path.write_text(json.dumps({"video_id": vid, **corr}, ensure_ascii=False, indent=2), encoding="utf-8")
        build_tracks(vid)
        return self._json({"saved": path.relative_to(ROOT).as_posix(), "undone": bool(hit)})

    def _get_segments(self, vid: str, query: dict) -> None:
        from .segment import merged_segments
        want = (query.get("source") or ["final"])[0]
        auto = OUTPUTS_DIR / vid / "segments.json"
        if want == "auto":
            if not auto.exists():
                return self._error(404, f"还没有切片结果，先运行 .\\run.bat segment {vid}")
            data = json.loads(auto.read_text(encoding="utf-8"))
            data["sources"] = [auto.relative_to(ROOT).as_posix()]
            return self._json(data)
        try:
            return self._json(merged_segments(vid))
        except FileNotFoundError as exc:
            return self._error(404, str(exc))

    def _court_payload(self, vid: str) -> dict:
        """场地模型（可点的交点）+ 已保存的标定（每个机位段一份，附投影出来的场地线和自动选区）+ 机位段信息。"""
        import numpy as np
        from .court import court_roi, keypoints, load_court, project_lines
        cal = load_court(vid) or {"segments": []}
        segs = []
        for s in cal.get("segments", []):
            H = np.array(s["H"])
            segs.append({**s, "lines": project_lines(H), "roi": court_roi(H)})
        cam = OUTPUTS_DIR / vid / "camera.json"
        return {"keypoints": keypoints(), "segments": segs,
                "camera": json.loads(cam.read_text(encoding="utf-8")) if cam.exists() else None}

    def _save_court(self, vid: str, data: dict) -> None:
        """data = {from_s, points: {交点 id: [x, y]}, dry_run}。拟合单应、算每点误差；dry_run 时只算不存。"""
        import numpy as np
        from .court import court_path, court_roi, fit_homography, keypoints, load_court, project_lines
        kp = keypoints()
        pts = {k: v for k, v in (data.get("points") or {}).items() if k in kp}
        if len(pts) < 4:
            return self._error(400, f"至少点 4 个交点，现在只有 {len(pts)} 个")
        ids = list(pts)
        try:
            H, err = fit_homography(np.array([pts[k] for k in ids], float), np.array([kp[k]["m"] for k in ids], float))
        except ValueError as exc:
            return self._error(400, str(exc))
        seg = {"from_s": float(data.get("from_s") or 0.0), "points": pts, "H": H.round(8).tolist(),
               "error_px": {k: round(float(e), 2) for k, e in zip(ids, err)}, "edited": data.get("edited")}
        result = {**seg, "lines": project_lines(H), "roi": court_roi(H),
                  "max_error_px": round(float(err.max()), 2), "mean_error_px": round(float(err.mean()), 2)}
        if data.get("dry_run"):
            return self._json(result)
        cal = load_court(vid) or {"video_id": vid, "segments": []}
        cal["segments"] = sorted([s for s in cal["segments"] if abs(s["from_s"] - seg["from_s"]) > 0.01] + [seg],
                                 key=lambda s: s["from_s"])
        path = court_path(vid)
        path.write_text(json.dumps(cal, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._json({**result, "saved": path.relative_to(ROOT).as_posix()})

    def _save_roi(self, vid: str, data: dict) -> None:
        path = CONFIGS_DIR / f"{vid}_roi.json"
        old = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {"video_id": vid}
        poly = data.get("polygon_px")
        if not isinstance(poly, list) or len(poly) < 3 or not all(
                isinstance(p, list) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p) for p in poly):
            return self._error(400, "选区至少要 3 个点，每个点是 [x, y]")
        w, h = data.get("image_size") or old.get("image_size") or [None, None]
        if w and h:
            poly = [[round(min(max(x, 0), w), 1), round(min(max(y, 0), h), 1)] for x, y in poly]
        from_s = float(data.get("from_s") or 0.0)
        if from_s > 0:   # 后面某个机位段的选区（摄像机被碰动过）
            rois = [r for r in old.get("camera_rois", []) if abs(r["from_s"] - from_s) > 0.01]
            rois.append({"from_s": from_s, "polygon_px": poly, "source": "manual (workbench)", "edited": data.get("edited")})
            old["camera_rois"] = sorted(rois, key=lambda r: r["from_s"])
        else:
            old.update({"polygon_px": poly, "edited": data.get("edited"), "edited_by": "manual (workbench)"})
        if w and h:
            old["image_size"] = [w, h]
        path.write_text(json.dumps(old, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._json({"saved": path.relative_to(ROOT).as_posix(), "polygon_px": poly, "from_s": from_s})


class _ExclusiveServer(ThreadingHTTPServer):
    # Windows 上 SO_REUSEADDR 会让两个进程同时绑定同一端口，旧服务没停时新服务也能“启动成功”。关掉它。
    allow_reuse_address = False
    daemon_threads = True


def serve(video_id: str | None = None, view: str | None = None, port: int = 8000, open_browser: bool = True) -> None:
    for attempt in range(20):   # 重启时旧进程可能还没完全释放端口，等一下再试
        try:
            server = _ExclusiveServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            if attempt == 19:
                raise
            time.sleep(0.5)
    query = "&".join(f"{k}={v}" for k, v in (("video", video_id), ("view", view)) if v)
    url = f"http://localhost:{port}/" + (f"?{query}" if query else "")
    print(f"工作台：{url}   （按 Ctrl+C 停止）", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
