"""按固定采样率跑人体姿态检测，输出每个人的框和脚点。

输出 outputs/<编号>/persons.csv，时间为原片时间（秒，相对第一帧），frame_index 为原片帧号。
"""
from __future__ import annotations

import csv
import json
import time
from pathlib import Path

import av
import numpy as np

from .paths import MODELS_DIR, output_dir, resolve_video
from .progress import Progress

ANKLES = (15, 16)
FIELDS = ["t", "frame_index", "x1", "y1", "x2", "y2", "conf", "foot_x", "foot_y", "foot_source"]


def _foot_point(box: np.ndarray, kpts: np.ndarray | None, kpt_conf: float) -> tuple[float, float, str]:
    if kpts is not None:
        ankles = kpts[list(ANKLES)]
        good = ankles[ankles[:, 2] >= kpt_conf]
        if len(good):
            return float(good[:, 0].mean()), float(good[:, 1].mean()), "ankle"
    return float((box[0] + box[2]) / 2), float(box[3]), "bbox"


def run_detect(video_id: str, sample_fps: float = 10.0, imgsz: int = 960, conf: float = 0.25,
               kpt_conf: float = 0.3, batch: int = 8, threads: int = 8, limit_s: float | None = None,
               crop: tuple[int, int, int, int] | None = None, tag: str = "") -> Path:
    """crop=(x0, y0, x1, y1) 时只检测这块区域（放大检测远处的小人），输出坐标仍是原图像素。
    tag 非空时输出 persons_<tag>.csv，避免覆盖整图检测结果。"""
    import torch
    from ultralytics import YOLO

    torch.set_num_threads(threads)
    video = resolve_video(video_id)
    out_dir = output_dir(video_id)
    stem = f"persons_{tag}" if tag else "persons"
    out_csv = out_dir / f"{stem}.csv"
    ox, oy = (crop[0], crop[1]) if crop else (0, 0)
    model = YOLO(str(MODELS_DIR / "yolo11n-pose.pt"))

    container = av.open(str(video))
    stream = container.streams.video[0]
    stream.thread_type = "AUTO"
    start = float(stream.start_time * stream.time_base) if stream.start_time is not None else 0.0
    duration = float(container.duration / 1e6) if container.duration else None

    step = 1.0 / sample_fps
    next_t = 0.0
    pending: list[tuple[float, int, np.ndarray]] = []
    n_sampled = 0
    t0 = time.time()
    total_s = min(duration or 0.0, limit_s) if limit_s else (duration or 0.0)
    bar = Progress(f"检测 {video_id}", total_s, unit="秒", rate_unit="帧/秒")

    def flush(writer):
        nonlocal pending
        if not pending:
            return
        results = model.predict([p[2] for p in pending], imgsz=imgsz, conf=conf, classes=[0], verbose=False)
        for (t, idx, _), res in zip(pending, results):
            boxes = res.boxes.xyxy.cpu().numpy() if res.boxes is not None else np.zeros((0, 4))
            confs = res.boxes.conf.cpu().numpy() if res.boxes is not None else np.zeros(0)
            kpts = res.keypoints.data.cpu().numpy() if res.keypoints is not None else None
            if ox or oy:
                boxes = boxes + np.array([ox, oy, ox, oy])
                if kpts is not None:
                    kpts = kpts.copy()
                    kpts[:, :, 0] += ox
                    kpts[:, :, 1] += oy
            for i, box in enumerate(boxes):
                fx, fy, src = _foot_point(box, kpts[i] if kpts is not None else None, kpt_conf)
                writer.writerow([f"{t:.4f}", idx, *(f"{v:.1f}" for v in box), f"{confs[i]:.3f}",
                                 f"{fx:.1f}", f"{fy:.1f}", src])
        pending = []

    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(FIELDS)
        for idx, frame in enumerate(container.decode(stream)):
            t = float(frame.time) - start
            if limit_s is not None and t > limit_s:
                break
            if t + 1e-6 < next_t:
                continue
            next_t += step
            while next_t <= t:  # 源视频掉帧时跳过对应采样点
                next_t += step
            img = frame.to_ndarray(format="bgr24")
            if crop:
                img = np.ascontiguousarray(img[crop[1]:crop[3], crop[0]:crop[2]])
            pending.append((t, idx, img))
            n_sampled += 1
            if len(pending) >= batch:
                flush(writer)
            bar.update(t, extra=f"已采样 {n_sampled} 帧")
        flush(writer)
        bar.finish(f"共 {n_sampled} 帧 -> {out_csv}")

    meta = {
        "video": str(video.relative_to(video.parents[2])).replace("\\", "/"),
        "width": stream.codec_context.width, "height": stream.codec_context.height,
        "duration_s": duration, "sample_fps": sample_fps, "imgsz": imgsz, "conf": conf, "kpt_conf": kpt_conf,
        "model": "models/yolo11n-pose.pt", "sampled_frames": n_sampled, "elapsed_s": round(time.time() - t0, 1),
        "limit_s": limit_s, "crop": list(crop) if crop else None,
    }
    (out_dir / f"{stem}_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_csv
