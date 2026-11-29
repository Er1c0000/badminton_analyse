"""显卡（DirectML）版命令入口，在 .venv-dml 里运行：gpu.bat <detect|track> <编号> [参数]

  gpu.bat detect doubles05                                     人体检测（整图）
  gpu.bat detect doubles05 --crop x0,y0,x1,y1 --imgsz 1280 --tag far   远端区域放大检测
  gpu.bat track  doubles05                                     球追踪（TrackNet）

结果和 CPU 版逐帧一致（见 docs/roadmap.md 的验证记录），格式也相同，后面的 segment 等命令不用改。
"""
import sys


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 2 or sys.argv[1] not in ("detect", "track"):
        print(__doc__)
        sys.exit(2)
    cmd = sys.argv.pop(1)
    if cmd == "detect":
        from .detect_dml import main as run
    else:
        from .tracknet_dml import main as run
    run()


if __name__ == "__main__":
    main()
