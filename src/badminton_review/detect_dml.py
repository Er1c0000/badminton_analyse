"""人体姿态检测：ONNX Runtime + DirectML（AMD 显卡）版本，输出和 detect.py 完全同格式。

用 .venv-dml 运行：.venv-dml\\Scripts\\python -m badminton_review.detect_dml doubles03 [--crop x0,y0,x1,y1 --imgsz 1280 --tag far]

前后处理照搬 Ultralytics 对 .pt 模型的做法，尽量和 CPU 结果一致：
- 预处理：等比缩放到长边 imgsz（双线性），短边补到 32 的倍数，补边灰度 114，BGR→RGB，/255
- 后处理：置信度 ≥ conf，NMS（IoU 0.7），框和关键点换算回原图（减补边、除缩放比、裁到画面内）
- 脚点：两个脚踝里置信度 ≥ 0.3 的取平均，否则取框底边中点
模型由 tools/export_yolo.py 导出为 models/yolo11n-pose.onnx（动态输入尺寸）。
"""
from __future__ import annotations

import argparse
import csv
import json
import queue
import sys
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import av
import cv2
import numpy as np
import onnxruntime as ort

from .paths import MODELS_DIR, output_dir, resolve_video
from .progress import Progress

ANKLES = (15, 16)
FIELDS = ["t", "frame_index", "x1", "y1", "x2", "y2", "conf", "foot_x", "foot_y", "foot_source"]


def letterbox_params(h: int, w: int, imgsz: int, stride: int = 32):
    r = min(imgsz / h, imgsz / w)
    new_w, new_h = int(round(w * r)), int(round(h * r))
    dw, dh = (imgsz - new_w) % stride / 2, (imgsz - new_h) % stride / 2
    top, bottom = int(round(dh - 0.1)), int(round(dh + 0.1))
    left, right = int(round(dw - 0.1)), int(round(dw + 0.1))
    return r, (new_w, new_h), (top, bottom, left, right)


def preprocess(bgr: np.ndarray, imgsz: int) -> tuple[np.ndarray, tuple]:
    h, w = bgr.shape[:2]
    r, (nw, nh), (top, bottom, left, right) = letterbox_params(h, w, imgsz)
    img = bgr if (nw, nh) == (w, h) else cv2.resize(bgr, (nw, nh), interpolation=cv2.INTER_LINEAR)
    img = cv2.copyMakeBorder(img, top, bottom, left, right, cv2.BORDER_CONSTANT, value=(114, 114, 114))
    chw = np.ascontiguousarray(img[:, :, ::-1].transpose(2, 0, 1))      # BGR→RGB，HWC→CHW，仍是 uint8
    return chw, (r, left, top, w, h)


def nms(boxes: np.ndarray, scores: np.ndarray, iou: float) -> list[int]:
    x1, y1, x2, y2 = boxes.T
    areas = (x2 - x1) * (y2 - y1)
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(int(i))
        xx1 = np.maximum(x1[i], x1[order[1:]]); yy1 = np.maximum(y1[i], y1[order[1:]])
        xx2 = np.minimum(x2[i], x2[order[1:]]); yy2 = np.minimum(y2[i], y2[order[1:]])
        inter = np.clip(xx2 - xx1, 0, None) * np.clip(yy2 - yy1, 0, None)
        ovr = inter / (areas[i] + areas[order[1:]] - inter + 1e-9)
        order = order[1:][ovr <= iou]
    return keep


def postprocess(pred: np.ndarray, meta: tuple, conf: float, iou: float = 0.7, max_det: int = 300):
    """pred: (56, N) = xywh(4) + 人的置信度(1) + 17 个关键点 × (x, y, conf)。返回 (boxes, scores, kpts) 原图坐标。"""
    r, left, top, w, h = meta
    p = pred.T
    p = p[p[:, 4] >= conf]
    if not len(p):
        return np.zeros((0, 4)), np.zeros(0), np.zeros((0, 17, 3))
    xy, wh = p[:, :2], p[:, 2:4]
    boxes = np.concatenate([xy - wh / 2, xy + wh / 2], axis=1)
    keep = nms(boxes, p[:, 4], iou)[:max_det]
    boxes, scores, k = boxes[keep], p[keep, 4], p[keep, 5:].reshape(-1, 17, 3).copy()
    boxes[:, [0, 2]] = ((boxes[:, [0, 2]] - left) / r).clip(0, w)
    boxes[:, [1, 3]] = ((boxes[:, [1, 3]] - top) / r).clip(0, h)
    k[:, :, 0] = ((k[:, :, 0] - left) / r).clip(0, w)
    k[:, :, 1] = ((k[:, :, 1] - top) / r).clip(0, h)
    return boxes, scores, k


def foot_point(box, kpts, kpt_conf):
    ank = kpts[list(ANKLES)]
    good = ank[ank[:, 2] >= kpt_conf]
    if len(good):
        return float(good[:, 0].mean()), float(good[:, 1].mean()), "ankle"
    return float((box[0] + box[2]) / 2), float(box[3]), "bbox"


def run(video_id: str, sample_fps: float = 10.0, imgsz: int = 960, conf: float = 0.25, kpt_conf: float = 0.3,
        batch: int = 4, workers: int = 4, limit_s: float | None = None,
        crop: tuple[int, int, int, int] | None = None, tag: str = "", out_csv: Path | None = None,
        start_s: float = 0.0, kpts_out: Path | None = None) -> Path:
    """kpts_out：另存每个人框的 17 个关节点（npz：t, frame, box, score, kpts[N,17,3] float16），给击球检测、骨架视图用。
    start_s：从这一秒开始（试跑某一段用）。"""
    video = resolve_video(video_id)
    stem = f"persons_{tag}" if tag else "persons"
    out_csv = out_csv or output_dir(video_id) / f"{stem}.csv"
    ox, oy = (crop[0], crop[1]) if crop else (0, 0)

    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    sess = ort.InferenceSession(str(MODELS_DIR / "yolo11n-pose.onnx"), opts, providers=["DmlExecutionProvider", "CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    device = sess.get_providers()[0]

    with av.open(str(video)) as c:
        s = c.streams.video[0]
        duration = float(c.duration / 1e6) if c.duration else 0.0
        width, height = s.codec_context.width, s.codec_context.height
    total_s = (min(duration, limit_s) if limit_s else duration) - start_s
    print(f"[检测] {video_id}：{total_s:.0f} 秒，每秒采样 {sample_fps:g} 帧，输入 {imgsz}，推理设备 {device}"
          + (f"，裁剪区域 {crop}" if crop else ""), flush=True)

    batch_q: queue.Queue = queue.Queue(maxsize=6)
    out_q: queue.Queue = queue.Queue(maxsize=6)
    errors: list[BaseException] = []

    def prep(frame):
        img = frame.to_ndarray(format="bgr24")
        if crop:
            img = np.ascontiguousarray(img[crop[1]:crop[3], crop[0]:crop[2]])
        return preprocess(img, imgsz)

    def producer():
        try:
            pool = ThreadPoolExecutor(max_workers=workers)
            pending: deque = deque()
            b_img, b_rec = [], []

            def take():
                t, idx, fut = pending.popleft()
                chw, meta = fut.result()
                b_img.append(chw); b_rec.append((t, idx, meta))
                if len(b_img) >= batch:
                    batch_q.put((np.stack(b_img), list(b_rec))); b_img.clear(); b_rec.clear()

            with av.open(str(video)) as c:
                st = c.streams.video[0]
                st.thread_type = "AUTO"
                start = float(st.start_time * st.time_base) if st.start_time is not None else 0.0
                step, next_t = 1.0 / sample_fps, start_s
                if start_s > 0:
                    c.seek(int(max(0.0, start_s - 1.0) / st.time_base), stream=st)
                for idx, frame in enumerate(c.decode(st)):
                    t = float(frame.time) - start
                    if start_s > 0:            # seek 之后帧序号要按时间算
                        idx = int(round(t * float(st.average_rate)))
                    if limit_s is not None and t > limit_s:
                        break
                    if t + 1e-6 < next_t:        # 采样规则和 detect.py 一样
                        continue
                    next_t += step
                    while next_t <= t:
                        next_t += step
                    pending.append((t, idx, pool.submit(prep, frame)))
                    while len(pending) > 4 * workers or (pending and pending[0][2].done()):
                        take()
            while pending:
                take()
            if b_img:
                batch_q.put((np.stack(b_img), list(b_rec)))
            pool.shutdown()
        except BaseException as e:
            errors.append(e)
        finally:
            batch_q.put(None)

    def gpu():
        try:
            while (item := batch_q.get()) is not None:
                arr, recs = item
                x = arr.astype(np.float32) / 255.0
                out_q.put((sess.run(None, {in_name: x})[0], recs))
        except BaseException as e:
            errors.append(e)
        finally:
            out_q.put(None)

    threading.Thread(target=producer, daemon=True).start()
    threading.Thread(target=gpu, daemon=True).start()
    bar = Progress(f"检测 {video_id}（显卡）", total_s, unit="秒", rate_unit="帧/秒")
    t0, n = time.time(), 0
    K = {"t": [], "frame": [], "box": [], "score": [], "kpts": []}
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(FIELDS)
        while (item := out_q.get()) is not None:
            preds, recs = item
            for pred, (t, idx, meta) in zip(preds, recs):
                boxes, scores, kpts = postprocess(pred, meta, conf)
                if ox or oy:
                    boxes = boxes + np.array([ox, oy, ox, oy])
                    kpts[:, :, 0] += ox; kpts[:, :, 1] += oy
                for b, sc, k in zip(boxes, scores, kpts):
                    fx, fy, src = foot_point(b, k, kpt_conf)
                    w.writerow([f"{t:.4f}", idx, *(f"{v:.1f}" for v in b), f"{sc:.3f}", f"{fx:.1f}", f"{fy:.1f}", src])
                    if kpts_out:
                        K["t"].append(t); K["frame"].append(idx); K["box"].append(b); K["score"].append(sc); K["kpts"].append(k)
                n += 1
            bar.update(recs[-1][0] - start_s, count_inc=len(recs), extra=f"已采样 {n} 帧")
    if errors:
        raise RuntimeError(f"检测中途出错：{errors[0]!r}") from errors[0]
    bar.finish(f"共 {n} 帧 -> {out_csv}")
    if kpts_out:
        np.savez_compressed(kpts_out, t=np.array(K["t"]), frame=np.array(K["frame"]), box=np.array(K["box"], np.float32).reshape(-1, 4),
                            score=np.array(K["score"], np.float32), kpts=np.array(K["kpts"], np.float16).reshape(-1, 17, 3))
        print(f"[检测] 关节点 -> {kpts_out}", flush=True)
    meta = {"video": f"videos/raw/{video.name}", "width": width, "height": height, "duration_s": duration,
            "sample_fps": sample_fps, "imgsz": imgsz, "conf": conf, "kpt_conf": kpt_conf,
            "model": "models/yolo11n-pose.onnx（DirectML）", "device": device, "sampled_frames": n,
            "elapsed_s": round(time.time() - t0, 1), "limit_s": limit_s, "crop": list(crop) if crop else None}
    out_csv.with_name(out_csv.stem + "_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return out_csv


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="人体姿态检测（DirectML 显卡）")
    ap.add_argument("video_id")
    ap.add_argument("--fps", type=float, default=10.0)
    ap.add_argument("--imgsz", type=int, default=960)
    ap.add_argument("--limit", type=float, default=None, help="只处理前 N 秒")
    ap.add_argument("--crop", type=str, default=None)
    ap.add_argument("--tag", type=str, default="")
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--batch", type=int, default=4)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--start", type=float, default=0.0, help="从第几秒开始")
    ap.add_argument("--kpts", type=Path, default=None, help="另存关节点的 npz 路径")
    a = ap.parse_args()
    crop = tuple(int(v) for v in a.crop.split(",")) if a.crop else None
    run(a.video_id, a.fps, a.imgsz, limit_s=a.limit, crop=crop, tag=a.tag, out_csv=a.out, batch=a.batch, workers=a.workers,
        start_s=a.start, kpts_out=a.kpts)


if __name__ == "__main__":
    main()
