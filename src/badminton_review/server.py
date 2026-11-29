"""本地工作台服务器：.\\run.bat web [编号]

只监听 127.0.0.1。页面只通过下面这些接口读写数据（见 docs/frontend.md）：

GET  /                              工作台页面（web/index.html）
GET  /static/<路径>                  web/ 下的静态文件
GET  /media/<编号>                   原片，支持 Range（拖动进度条）
GET  /api/videos                    视频列表和各自已有的数据
GET  /api/<编号>/segments            当前用的切片：有人工修正用人工的，否则用自动的
POST /api/<编号>/segments            保存人工修正到 labels/<编号>_segments.json
GET  /api/<编号>/roi                 主场选区
GET  /api/<编号>/data/<名字>          outputs/<编号>/web/<名字>.json（build-web 生成）
"""
from __future__ import annotations

import json
import mimetypes
import re
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .paths import CONFIGS_DIR, LABELS_DIR, OUTPUTS_DIR, RAW_DIR, ROOT, resolve_video

WEB_DIR = ROOT / "web"
ID_RE = r"([A-Za-z0-9]+)"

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
            "signals": (out / "signals.csv").exists(),
            "roi": (CONFIGS_DIR / f"{vid}_roi.json").exists(),
            "web_data": sorted(p.stem for p in (out / "web").glob("*.json")) if (out / "web").exists() else [],
        },
    }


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
        if p == "/api/videos":
            return self._json({"videos": [video_info(v) for v in video_ids()]})
        if m := re.fullmatch(rf"/api/{ID_RE}/segments", p):
            return self._get_segments(m.group(1), parse_qs(url.query))
        if m := re.fullmatch(rf"/api/{ID_RE}/roi", p):
            path = CONFIGS_DIR / f"{m.group(1)}_roi.json"
            if not path.exists():
                return self._error(404, f"还没有主场选区 configs/{path.name}")
            return self._json(json.loads(path.read_text(encoding="utf-8")))
        if m := re.fullmatch(rf"/api/{ID_RE}/data/([A-Za-z0-9_]+)", p):
            path = OUTPUTS_DIR / m.group(1) / "web" / f"{m.group(2)}.json"
            if not path.exists():
                return self._error(404, f"还没有 {m.group(2)} 数据，先运行 .\\run.bat build-web {m.group(1)}")
            return self._file(path)
        return self._error(404, "not found")

    def do_POST(self):
        p = urlparse(self.path).path
        if m := re.fullmatch(rf"/api/{ID_RE}/segments", p):
            vid = m.group(1)
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
            for k in ("loaded_from", "video_url"):
                data.pop(k, None)
            LABELS_DIR.mkdir(exist_ok=True)
            path = LABELS_DIR / f"{vid}_segments.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            return self._json({"saved": path.relative_to(ROOT).as_posix()})
        return self._error(404, "not found")

    def _get_segments(self, vid: str, query: dict) -> None:
        auto = OUTPUTS_DIR / vid / "segments.json"
        manual = LABELS_DIR / f"{vid}_segments.json"
        want = (query.get("source") or ["final"])[0]
        src = auto if want == "auto" else (manual if manual.exists() else auto)
        if not src.exists():
            return self._error(404, f"还没有切片结果，先运行 .\\run.bat segment {vid}")
        data = json.loads(src.read_text(encoding="utf-8"))
        data["loaded_from"] = src.relative_to(ROOT).as_posix()
        return self._json(data)


def serve(video_id: str | None = None, view: str | None = None, port: int = 8000, open_browser: bool = True) -> None:
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    query = "&".join(f"{k}={v}" for k, v in (("video", video_id), ("view", view)) if v)
    url = f"http://localhost:{port}/" + (f"?{query}" if query else "")
    print(f"工作台：{url}   （按 Ctrl+C 停止）", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
