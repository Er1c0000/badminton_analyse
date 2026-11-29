# 模型权重

权重文件不进仓库，按下表下载后放在本目录。

| 文件 | 来源 | SHA256 |
| --- | --- | --- |
| `yolo11n-pose.pt` | https://github.com/ultralytics/assets/releases/download/v8.3.0/yolo11n-pose.pt | `869e83fcdffdc7371fa4e34cd8e51c838cc729571d1635e5141e3075e9319dc0` |

TrackNetV3 的 PyTorch 权重 `TrackNet_best.pt` 在 `validation/Badminton-Tracker/models/`，来源见 [TrackNetV3](https://github.com/qaz812345/TrackNetV3)。

## 显卡（DirectML）用的 ONNX 模型

由 `tools/export_tracknet.py` 从 `TrackNet_best.pt` 导出（需要 `onnx` 包，导出脚本从 `working/pydeps` 读取，不装进 validation 环境）：

| 文件 | 说明 |
| --- | --- |
| `tracknet.onnx` | 小数输入（0–1），和 PyTorch 结果的最大差 6e-7 |
| `tracknet_u8.onnx` | 整数像素输入（0–255），模型第一步在显卡上 /255；`tracknet_dml.py` 用这个 |

| `yolo11n-pose.onnx` | 人体姿态检测，动态输入尺寸，由 `tools/export_yolo.py` 从 `yolo11n-pose.pt` 导出 |

显卡推理环境见根目录 `requirements-dml.txt`。
