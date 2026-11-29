"""把 TrackNetV3 导出为 ONNX（用 validation 环境里的 PyTorch 加载权重，只读，不改第三方代码）。"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BT = ROOT / "validation" / "Badminton-Tracker"
sys.path.insert(0, str(BT / "src"))
sys.path.insert(0, str(ROOT / "working" / "pydeps"))  # 只给导出用的 onnx 包，不装进 validation 环境

import numpy as np
import torch
from badminton_tracker.tracknet import _load_model, HEIGHT, WIDTH

model, _, seq_len, bg_mode = _load_model(BT / "models" / "TrackNet_best.pt", "cpu")
in_ch = 3 * (seq_len + (bg_mode == "concat"))
print(f"seq_len={seq_len} bg_mode={bg_mode!r} 输入 (B, {in_ch}, {HEIGHT}, {WIDTH})", flush=True)
x = torch.rand(2, in_ch, HEIGHT, WIDTH)
out_path = ROOT / "models" / "tracknet.onnx"
t0 = time.time()
torch.onnx.export(model, x, str(out_path), dynamo=False, opset_version=17,
                  input_names=["frames"], output_names=["heatmaps"],
                  dynamic_axes={"frames": {0: "batch"}, "heatmaps": {0: "batch"}})
print(f"导出完成 {out_path}（{out_path.stat().st_size / 1e6:.1f} MB，{time.time() - t0:.1f} 秒）", flush=True)
# 保存一份参照输入输出，给 DirectML 版本对比用
with torch.inference_mode():
    ref = model(x).numpy()
np.savez_compressed(ROOT / "working" / "tracknet_ref.npz", x=x.numpy(), y=ref)
print("参照输出已保存 working/tracknet_ref.npz", flush=True)


class Uint8Input(torch.nn.Module):
    """输入整数像素 (0–255)，在显卡上转成小数：CPU 少一次转换，传给显卡的数据少 3/4。
    x.float() / 255.0 和原来在 CPU 上做的 astype(float32) / 255.0 是同一个 IEEE 运算，结果逐位相同。"""

    def __init__(self, inner):
        super().__init__()
        self.inner = inner

    def forward(self, x):
        return self.inner(x.float() / 255.0)


xu8 = torch.randint(0, 256, (2, in_ch, HEIGHT, WIDTH), dtype=torch.uint8)
out_u8 = ROOT / "models" / "tracknet_u8.onnx"
torch.onnx.export(Uint8Input(model).eval(), xu8, str(out_u8), dynamo=False, opset_version=17,
                  input_names=["frames_u8"], output_names=["heatmaps"],
                  dynamic_axes={"frames_u8": {0: "batch"}, "heatmaps": {0: "batch"}})
with torch.inference_mode():
    ref_u8 = model(xu8.float() / 255.0).numpy()
np.savez_compressed(ROOT / "working" / "tracknet_ref_u8.npz", x=xu8.numpy(), y=ref_u8)
print(f"整数输入版导出完成 {out_u8}", flush=True)
