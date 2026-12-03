"""Ask the local agy CLI from an isolated directory; logs contain no image bytes."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import uuid

ROOT = Path(__file__).resolve().parent.parent
WORKING = (ROOT / "working").resolve()
PREFIX = {
    "advise": "你是技术与产品顾问。请给出结论、可行方案、权衡和待核实之处。",
    "ux": "你是前端视觉与交互顾问。请给出具体布局、交互和文案建议。",
    "vision": "你是视觉诊断顾问。请逐张观察图片，区分事实与假设，看不清时明确说明。",
}


def image_type(data: bytes) -> str:
    """Recognize JPEG and PNG signatures; this does not decode the image."""
    if (
        len(data) >= 45
        and data.startswith(b"\x89PNG\r\n\x1a\n")
        and data[12:16] == b"IHDR"
        and data.endswith(b"\x00\x00\x00\x00IEND\xaeB`\x82")
    ):
        return ".png"
    if len(data) >= 20 and data.startswith(b"\xff\xd8\xff") and data.endswith(b"\xff\xd9"):
        return ".jpg"
    raise ValueError("图片不是可识别的 JPEG 或 PNG")


def terminate(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=5,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    if proc.poll() is None:
        proc.kill()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description="在隔离目录中通过 agy 咨询 Gemini")
    parser.add_argument("--mode", choices=PREFIX, default="advise")
    parser.add_argument("--model", default="gemini-4-neon-high")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--prompt")
    group.add_argument("--prompt-file")
    group.add_argument("--stdin", action="store_true")
    parser.add_argument("--image", action="append", default=[])
    parser.add_argument("--allow-many-images", action="store_true")
    parser.add_argument("--timeout", type=int, default=240, help="硬超时秒数（默认 240）")
    args = parser.parse_args()
    try:
        if args.timeout <= 0:
            raise ValueError("超时必须是正整数")
        if args.prompt_file:
            task = Path(args.prompt_file).read_text(encoding="utf-8-sig")
        elif args.stdin:
            task = sys.stdin.buffer.read().decode("utf-8-sig")
        else:
            task = args.prompt
        task = task.strip()
        if not task:
            raise ValueError("任务说明不能为空")
        if args.mode == "vision" and not args.image:
            raise ValueError("vision 模式需要图片")
        if len(args.image) > 6 and not args.allow_many_images:
            raise ValueError("图片超过 6 张；需要显式指定 --allow-many-images")
        images = []
        for name in args.image:
            path = Path(name)
            path = (path if path.is_absolute() else ROOT / path).resolve(strict=True)
            if not path.is_relative_to(WORKING) or not path.is_file():
                raise ValueError(f"图片必须位于 working/ 内：{name}")
            data = path.read_bytes()
            images.append((data, image_type(data)))
        agy = shutil.which("agy") or str(Path.home() / "AppData/Local/agy/bin/agy.exe")
        if not Path(agy).is_file():
            raise ValueError("未找到 agy 可执行文件")
        if not WORKING.is_relative_to(ROOT) or WORKING == ROOT:
            raise ValueError("working/ 必须位于仓库内")
        log_dir = (WORKING / "agy_logs").resolve()
        if not log_dir.is_relative_to(WORKING):
            raise ValueError("日志目录必须位于 working/ 内")
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"{dt.datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex}_{args.mode}.json"
        with tempfile.TemporaryDirectory(prefix="agy-isolated-") as temp:
            base = Path(temp).resolve()
            if base.is_relative_to(ROOT):
                raise ValueError("临时目录必须位于仓库外，请调整系统临时目录")
            cwd = base / "cwd"
            cwd.mkdir()
            names = []
            for i, (data, suffix) in enumerate(images, 1):
                name = f"image_{i}{suffix}"
                (cwd / name).write_bytes(data)
                names.append(name)
            deny = [
                "write_file(*)",
                "command(*)",
                "mcp(*)",
                "read_url(*)",
                "execute_url(*)",
                f"read_file({ROOT.as_posix()})",
            ]
            if not images:
                deny.append("read_file(*)")
            settings = base / "settings.json"
            settings.write_text(json.dumps({"permissions": {"deny": deny}}, ensure_ascii=False), encoding="utf-8")
            prompt = PREFIX[args.mode] + "\n只回答问题，不要运行命令或修改文件。\n"
            if names:
                prompt += "请读取这些图片：\n" + "\n".join(names) + "\n"
            prompt += "【任务】\n" + task
            cmd = [
                agy,
                "--mode", "plan",
                "--settings", str(settings),
                "--model", args.model,
                "--output-format", "json",
                "--print-timeout", f"{args.timeout}s",
                "-p", prompt,
            ]
            start = time.monotonic()
            print(f"[agy_ask] 正在调用 Gemini，通常需 30–90 秒，最长 {args.timeout} 秒；日志：{log_path}", file=sys.stderr, flush=True)
            proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            timed_out = False
            try:
                while True:
                    remaining = args.timeout - (time.monotonic() - start)
                    if remaining <= 0:
                        timed_out = True
                        break
                    try:
                        out, err = proc.communicate(timeout=min(10, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        print(f"[agy_ask] 等待中，已用 {int(time.monotonic() - start)} 秒", file=sys.stderr, flush=True)
            except KeyboardInterrupt:
                terminate(proc)
                raise
            if timed_out:
                terminate(proc)
                out, err = proc.communicate()
            stdout, stderr = out.decode("utf-8", "replace"), err.decode("utf-8", "replace")
            try:
                response = json.loads(stdout)
            except json.JSONDecodeError:
                response = None
            staged_paths = [cwd / name for name in names]
            unchanged = set(cwd.iterdir()) == set(staged_paths) and all(
                not path.is_symlink() and path.is_file() and path.read_bytes() == data
                for path, (data, _) in zip(staged_paths, images)
            )
            record = {
                "mode": args.mode,
                "model": args.model,
                "prompt": task,
                "image_count": len(images),
                "exit_code": proc.returncode,
                "timed_out": timed_out,
                "isolated_cwd_unchanged": unchanged,
                "stdout": stdout,
                "stderr": stderr,
            }
            if isinstance(response, dict):
                record.update({key: response.get(key) for key in ("status", "response", "conversation_id", "denied_actions")})
            log_path.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[agy_ask] 日志：{log_path}", file=sys.stderr)
            if timed_out:
                raise ValueError("调用超时，已终止")
            if not unchanged:
                raise ValueError("隔离目录内容发生变化，请查看日志")
            if proc.returncode != 0:
                raise ValueError(f"agy 退出码 {proc.returncode}：{stderr.strip()}")
            if response is None:
                raise ValueError("agy 返回的不是有效 JSON")
            if isinstance(response, dict) and response.get("denied_actions"):
                raise ValueError("agy 报告操作被拒绝，请查看日志")
            if not isinstance(response, dict) or response.get("status") != "SUCCESS" or not isinstance(response.get("response"), str) or not response["response"].strip():
                raise ValueError("agy 未成功返回非空回答，请查看日志")
            print(response["response"].strip())
            if response.get("conversation_id"):
                print(f"[agy_ask] 会话 ID：{response['conversation_id']}", file=sys.stderr)
        return 0
    except (OSError, UnicodeError, ValueError) as exc:
        print(f"[agy_ask] 错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
