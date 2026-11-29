"""长任务进度条：百分比、已用时间、预计剩余时间、速度。

在终端里用 \\r 原地刷新；输出到日志文件时，每隔一段时间打印一行，方便 tail 查看。
"""
from __future__ import annotations

import sys
import time


def _fmt(sec: float) -> str:
    sec = max(0, int(sec))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"


class Progress:
    def __init__(self, label: str, total: float, unit: str = "", rate_unit: str = "/秒",
                 log_every_s: float = 10.0, width: int = 24):
        self.label, self.total, self.unit, self.rate_unit = label, max(total, 1e-9), unit, rate_unit
        self.log_every_s, self.width = log_every_s, width
        if hasattr(sys.stdout, "reconfigure"):  # Windows 控制台默认 GBK，显示不了进度条字符
            sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        self.tty = sys.stdout.isatty()
        self.t0 = time.time()
        self.last_print = 0.0
        self.done = 0.0
        self.count = 0
        self.extra = ""
        print(f"[{label}] 开始，共 {total:g}{unit}", flush=True)

    def update(self, done: float, count_inc: int = 1, extra: str = "") -> None:
        self.done = min(done, self.total)
        self.count += count_inc
        self.extra = extra
        now = time.time()
        if self.tty or now - self.last_print >= self.log_every_s:
            self.last_print = now
            self._print(final=False)

    def _line(self) -> str:
        el = time.time() - self.t0
        frac = self.done / self.total
        filled = int(frac * self.width)
        bar = "█" * filled + "░" * (self.width - filled)
        eta = el / frac - el if frac > 0 else float("nan")
        rate = self.count / el if el > 0 else 0.0
        eta_s = _fmt(eta) if frac > 0 else "--:--"
        extra = f"  {self.extra}" if self.extra else ""
        return (f"[{self.label}] {bar} {frac * 100:5.1f}%  {self.done:.0f}/{self.total:.0f}{self.unit}  "
                f"已用 {_fmt(el)}  剩余约 {eta_s}  {rate:.1f}{self.rate_unit}{extra}")

    def _print(self, final: bool) -> None:
        line = self._line()
        if self.tty and not final:
            print("\r" + line, end="", flush=True)
        else:
            print(("\r" if self.tty else "") + line, flush=True)

    def finish(self, msg: str = "") -> None:
        self.done = self.total
        self._print(final=True)
        print(f"[{self.label}] 完成，用时 {_fmt(time.time() - self.t0)}" + (f"  {msg}" if msg else ""), flush=True)
