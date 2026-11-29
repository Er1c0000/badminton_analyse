"""本地复盘页服务器：python -m badminton_review review <编号>

- 浏览器打开 http://localhost:8000/review/<编号>
- 支持视频 Range 请求（拖动进度条）
- POST /api/segments/<编号> 把人工修正存到 labels/<编号>_segments.json，不覆盖自动结果
"""
from __future__ import annotations

import json
import mimetypes
import re
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .paths import LABELS_DIR, ROOT, output_dir, resolve_video

PAGE = Path(__file__).with_name("review.html")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def log_message(self, fmt, *args):  # 安静一点，只记错误
        if args and str(args[1]).startswith(("4", "5")):
            super().log_message(fmt, *args)

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        m = re.fullmatch(r"/review/(\w+)/?", self.path)
        if m:
            body = PAGE.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        m = re.fullmatch(r"/api/segments/(\w+)", self.path)
        if m:
            vid = m.group(1)
            auto = output_dir(vid) / "segments.json"
            manual = LABELS_DIR / f"{vid}_segments.json"
            src = manual if manual.exists() else auto
            if not src.exists():
                return self._json({"error": f"还没有 {auto}，先运行 segment"}, 404)
            data = json.loads(src.read_text(encoding="utf-8"))
            data["video_url"] = "/" + resolve_video(vid).relative_to(ROOT).as_posix()
            data["loaded_from"] = src.relative_to(ROOT).as_posix()
            return self._json(data)
        return self._serve_with_range()

    def do_POST(self):
        m = re.fullmatch(r"/api/segments/(\w+)", self.path)
        if not m:
            return self._json({"error": "not found"}, 404)
        vid = m.group(1)
        data = json.loads(self.rfile.read(int(self.headers["Content-Length"])).decode("utf-8"))
        LABELS_DIR.mkdir(exist_ok=True)
        path = LABELS_DIR / f"{vid}_segments.json"
        data.pop("video_url", None)
        data.pop("loaded_from", None)
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._json({"saved": path.relative_to(ROOT).as_posix()})

    def _serve_with_range(self):
        path = Path(self.translate_path(self.path))
        rng = self.headers.get("Range")
        if not rng or not path.is_file():
            return super().do_GET()
        size = path.stat().st_size
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        start = int(m.group(1)) if m and m.group(1) else 0
        end = int(m.group(2)) if m and m.group(2) else size - 1
        end = min(end, size - 1)
        length = end - start + 1
        self.send_response(206)
        self.send_header("Content-Type", mimetypes.guess_type(str(path))[0] or "application/octet-stream")
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.send_header("Content-Length", str(length))
        self.end_headers()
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


def serve(video_id: str, port: int = 8000, open_browser: bool = True) -> None:
    url = f"http://localhost:{port}/review/{video_id}"
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"复盘页：{url}   （按 Ctrl+C 停止）", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
