"""双击“启动工作台.bat”时运行：托管工作台服务，页面上可以一键重启后端。

- 端口上已经有最新版本的工作台：直接打开浏览器。
- 已有托管的旧版本：请它自己重启。
- 已有没托管的旧版本（比如用 run.bat web 在终端里启动的）：确认是本工具后停掉它，再由这里启动。
- 服务以退出码 3 退出表示“请重启”（页面上点了“重启后端”），这里会马上再启动一次。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import urllib.request
import webbrowser

RESTART_EXIT_CODE = 3


def _get(url: str, timeout: float = 1.5):
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception:
        return None, None


def _post(url: str, timeout: float = 2.0) -> bool:
    try:
        req = urllib.request.Request(url, data=b"{}", method="POST", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _pids_on_port(port: int) -> set[int]:
    out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, errors="replace").stdout
    pids = set()
    for line in out.splitlines():
        m = re.search(rf"127\.0\.0\.1:{port}\s+\S+\s+LISTENING\s+(\d+)", line)
        if m:
            pids.add(int(m.group(1)))
    return pids


def _wait_up(base: str, seconds: float = 30) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        code, info = _get(f"{base}/api/version", timeout=1)
        if code == 200 and info and info.get("running") == info.get("on_disk"):
            return True
        time.sleep(0.4)
    return False


def launch(video_id: str | None = None, port: int = 8000, open_browser: bool = True) -> None:
    base = f"http://127.0.0.1:{port}"
    url = f"http://localhost:{port}/" + (f"?video={video_id}" if video_id else "")

    code, info = _get(f"{base}/api/version")
    if code == 200 and info and info.get("app") == "badminton-review" and info.get("can_restart"):
        # 已经有一个托管的工作台（另一个“启动工作台.bat”窗口）：最新就直接用，旧了就让它自己重启
        if info["running"] != info["on_disk"] and _post(f"{base}/api/restart"):
            print("工作台在运行但是旧版本，已让它自己重启…", flush=True)
            _wait_up(base)
        print(f"工作台已经在另一个窗口里运行，直接打开 {url}", flush=True)
        open_browser and webbrowser.open(url)
        return
    if code is not None:   # 端口上有没托管的服务：确认是本工具（旧版本没有 /api/version，用 /api/videos 认）后接管
        vcode, vinfo = _get(f"{base}/api/videos")
        if not (vcode == 200 and isinstance(vinfo, dict) and "videos" in vinfo):
            print(f"端口 {port} 被别的程序占用了，没有动它。可以关掉那个程序，或者用其他端口：run.bat web --port 8001", flush=True)
            _pause()
            return
        for pid in _pids_on_port(port):
            print(f"停掉用命令行启动的工作台（进程 {pid}），改由这个窗口托管…", flush=True)
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        time.sleep(1.0)

    env = {**os.environ, "BR_SUPERVISED": "1"}
    cmd = [sys.executable, "-m", "badminton_review", "web", *([video_id] if video_id else []),
           "--port", str(port), "--no-browser"]
    opened = False
    print("工作台启动中。这个窗口要一直开着；关掉窗口或按 Ctrl+C 就会停止。", flush=True)
    while True:
        proc = subprocess.Popen(cmd, env=env)
        if not opened:
            if _wait_up(base):
                open_browser and webbrowser.open(url)
                print(f"已在浏览器打开 {url}", flush=True)
            else:
                print("工作台没有正常启动，请看上面的报错信息。", flush=True)
            opened = True
        try:
            rc = proc.wait()
        except KeyboardInterrupt:
            proc.terminate()
            print("已停止。", flush=True)
            return
        if rc == RESTART_EXIT_CODE:
            print("\n—— 页面请求重启后端，正在重启 ——", flush=True)
            continue
        print(f"工作台已退出（代码 {rc}）。", flush=True)
        if rc != 0:
            _pause()
        return


def _pause() -> None:
    """出错时让双击打开的窗口停住，方便看报错；没有交互输入时（比如被脚本调用）直接返回。"""
    try:
        input("按回车关闭…")
    except EOFError:
        pass
