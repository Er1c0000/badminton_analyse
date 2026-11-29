"""把 yolo11n-pose 导出为 ONNX（动态输入尺寸），给显卡（DirectML）用。

用 validation 环境里的 ultralytics 导出；onnx 包从 working/pydeps 读取，不装进 validation 环境。
"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "working" / "pydeps"))
os.environ.setdefault("YOLO_AUTOINSTALL", "false")      # 缺包时不要自动 pip 安装
os.environ.setdefault("YOLO_CONFIG_DIR", str(ROOT / "working" / "ultralytics"))

from ultralytics import YOLO  # noqa: E402

out = YOLO(str(ROOT / "models" / "yolo11n-pose.pt")).export(
    format="onnx", imgsz=960, dynamic=True, simplify=False, opset=17, half=False)
print("导出完成：", out, flush=True)
