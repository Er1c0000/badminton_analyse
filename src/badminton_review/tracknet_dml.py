"""TrackNetV3 球追踪：ONNX Runtime + DirectML（AMD 显卡）版本。

用 .venv-dml 运行：.venv-dml\\Scripts\\python -m badminton_review.tracknet_dml doubles03

算法逐步照搬 validation/Badminton-Tracker 的实现，输出格式也一样（outputs/<编号>/shuttle.csv），
后面的切割不用改：
- 每帧用 PIL 双三次插值缩放到 512×288
- 背景：确定性的蓄水池抽样（种子 0）抽 32 帧，在缩放后的分辨率上取中位数
- 不重叠的 8 帧窗口，最后不满一窗时重复最后一帧补齐、补出来的预测丢掉
- 热力图 > 0.5 的区域取面积最大的外接矩形中心，按原图尺寸换算（整数截断）
- 连续缺失 ≤ 2 帧、两端都是可信检出时，按时间线性插值补点（标为 interpolated）
模型由 tools/export_tracknet.py 从 TrackNet_best.pt 导出为 models/tracknet.onnx。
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
from PIL import Image

from .paths import MODELS_DIR, output_dir, resolve_video
from .progress import Progress

WIDTH, HEIGHT, SEQ = 512, 288, 8


def _resized(frame) -> np.ndarray:
    return np.asarray(Image.fromarray(frame.to_ndarray(format="rgb24")).resize((WIDTH, HEIGHT)), dtype=np.uint8)


def _frames(path: Path):
    """(index, 相对时间戳, av.VideoFrame)，时间戳规则同 Badminton-Tracker 的 iter_rgb_frames。"""
    with av.open(str(path)) as c:
        s = c.streams.video[0]
        s.thread_type = "AUTO"
        step = 1.0 / float(s.average_rate or 30)
        origin = None
        for i, fr in enumerate(c.decode(s)):
            absolute = float(fr.pts * fr.time_base) if fr.pts is not None else None
            if absolute is not None:
                if origin is None:
                    origin = absolute - i * step
                ts = absolute - origin
            else:
                ts = i * step
            yield i, max(0.0, ts), fr


def estimate_background(path: Path, n_frames: int, samples: int = 32) -> np.ndarray:
    reservoir: list[np.ndarray] = []
    rng = np.random.default_rng(0)
    bar = Progress("球追踪·估计背景", n_frames, unit="帧", rate_unit="帧/秒")
    for i, _, fr in _frames(path):
        if len(reservoir) < samples:
            reservoir.append(_resized(fr))
        else:
            r = int(rng.integers(0, i + 1))
            if r < samples:
                reservoir[r] = _resized(fr)
        if i % 300 == 0:
            bar.update(i, count_inc=300 if i else 1)
    bar.finish()
    return np.median(np.stack(reservoir), axis=0).astype(np.uint8)


def decode_heatmap(hm: np.ndarray, sw: int, sh: int, thr: float = 0.5):
    mask = (hm > thr).astype(np.uint8) * 255
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None, None, float(hm.max())
    x, y, w, h = max((cv2.boundingRect(c) for c in contours), key=lambda r: r[2] * r[3])
    score = float(hm[y:y + h, x:x + w].max())
    mx, my = int(x + w / 2), int(y + h / 2)
    return float(int(mx * sw / hm.shape[1])), float(int(my * sh / hm.shape[0])), score


def decode_blobs(hm: np.ndarray, sw: int, sh: int, thr: float = 0.3) -> list[tuple[float, float, float, int]]:
    """热力图里所有亮块（不只最大的那块）：[(x, y, 峰值, 面积像素), ...]，坐标换算到原片。
    画面里常有好几个球（邻场的、地上的），只取最大一块会在几个球之间来回跳；后面按轨迹连续性挑出本场的球。"""
    mask = (hm > thr).astype(np.uint8) * 255
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    out = []
    for c in contours:
        x, y, w, h = cv2.boundingRect(c)
        out.append((float(int((x + w / 2) * sw / hm.shape[1])), float(int((y + h / 2) * sh / hm.shape[0])),
                    round(float(hm[y:y + h, x:x + w].max()), 3), int(cv2.contourArea(c))))
    return out


def interpolate_short_gaps(rows: list[dict], max_gap: int = 2) -> None:
    i = 0
    while i < len(rows):
        if rows[i]["source"] != "missing":
            i += 1
            continue
        start = i
        while i < len(rows) and rows[i]["source"] == "missing":
            i += 1
        if start == 0 or i == len(rows) or i - start > max_gap:
            continue
        left, right = rows[start - 1], rows[i]
        if left["source"] != "detected" or right["source"] != "detected" or left["low_confidence"] or right["low_confidence"]:
            continue
        span = right["timestamp_s"] - left["timestamp_s"]
        for k in range(start, i):
            f = (rows[k]["timestamp_s"] - left["timestamp_s"]) / span
            rows[k].update(x=left["x"] + f * (right["x"] - left["x"]), y=left["y"] + f * (right["y"] - left["y"]),
                           confidence=None, source="interpolated", low_confidence=True)


def run(video_id: str, out_csv: Path | None = None, batch: int = 2, limit_frames: int | None = None,
        conf_thr: float = 0.5, heat_thr: float = 0.5, workers: int = 6, blobs_csv: Path | None = None) -> Path:
    path = resolve_video(video_id)
    with av.open(str(path)) as c:
        s = c.streams.video[0]
        n_total = s.frames or int(float(c.duration / 1e6) * float(s.average_rate))
        sw, sh = s.codec_context.width, s.codec_context.height
    # 背景总是用整段视频估计（和 CPU 全片结果一致）；limit 只限制推理的帧数
    n_frames = min(n_total, limit_frames) if limit_frames else n_total
    out_csv = out_csv or output_dir(video_id) / "shuttle.csv"
    t_start = time.time()

    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    # 整数输入版模型：/255 在显卡上做（和 CPU 上做结果逐位相同），CPU 少一次转换，传输量少 3/4
    sess = ort.InferenceSession(str(MODELS_DIR / "tracknet_u8.onnx"), opts, providers=["DmlExecutionProvider", "CPUExecutionProvider"])
    in_name = sess.get_inputs()[0].name
    device = sess.get_providers()[0]
    print(f"[球追踪] {video_id}：{n_frames} 帧，{sw}×{sh}，推理设备 {device}，缩放线程 {workers}", flush=True)

    bg = estimate_background(path, n_total)
    bg_ch = np.moveaxis(bg, -1, 0)

    # 三段流水线，三件事同时进行：
    #   ① 解码（本线程）+ 转 RGB 和缩放（线程池并行；PIL 缩放时释放全局锁）→ 按帧号顺序拼成整数批
    #   ② 显卡推理（单独线程；onnxruntime 推理时也释放全局锁）
    #   ③ 主线程从热力图里找球的位置
    batch_q: queue.Queue = queue.Queue(maxsize=6)
    heat_q: queue.Queue = queue.Queue(maxsize=6)
    errors: list[BaseException] = []

    def producer():
        try:
            pool = ThreadPoolExecutor(max_workers=workers)
            pending: deque = deque()
            seq_imgs, seq_rec, b_in, b_rec = [], [], [], []

            def flush_batch():
                if b_in:
                    batch_q.put((np.stack(b_in), list(b_rec)))
                    b_in.clear(); b_rec.clear()

            def add_seq(pad_n=0):
                b_in.append(np.concatenate([bg_ch] + [np.moveaxis(im, -1, 0) for im in seq_imgs], axis=0))
                b_rec.append([(i, ts, k >= len(seq_rec) - pad_n) for k, (i, ts) in enumerate(seq_rec)])
                seq_imgs.clear(); seq_rec.clear()
                if len(b_in) >= batch:
                    flush_batch()

            def take_one():
                i, ts, fut = pending.popleft()
                seq_imgs.append(fut.result()); seq_rec.append((i, ts))
                if len(seq_imgs) == SEQ:
                    add_seq()

            for i, ts, fr in _frames(path):
                if limit_frames and i >= limit_frames:
                    break
                pending.append((i, ts, pool.submit(_resized, fr)))
                while len(pending) > 4 * workers or (pending and pending[0][2].done()):
                    take_one()
            while pending:
                take_one()
            if seq_imgs:   # 最后不满 8 帧：重复最后一帧补齐，补出来的预测丢掉
                pad = SEQ - len(seq_imgs)
                seq_imgs.extend([seq_imgs[-1]] * pad); seq_rec.extend([seq_rec[-1]] * pad)
                add_seq(pad_n=pad)
            flush_batch()
            pool.shutdown()
        except BaseException as e:   # 交给主线程报出来
            errors.append(e)
        finally:
            batch_q.put(None)

    def gpu_worker():
        try:
            while (item := batch_q.get()) is not None:
                arr, recs = item
                heat_q.put((sess.run(None, {in_name: arr})[0], recs))
        except BaseException as e:
            errors.append(e)
        finally:
            heat_q.put(None)

    threading.Thread(target=producer, daemon=True).start()
    threading.Thread(target=gpu_worker, daemon=True).start()
    rows: list[dict] = []
    blobs_csv = blobs_csv or output_dir(video_id) / "shuttle_blobs.csv"
    blob_fh = blobs_csv.open("w", newline="", encoding="utf-8")
    blob_w = csv.writer(blob_fh)
    blob_w.writerow(["frame_index", "timestamp_s", "x", "y", "peak", "area"])
    bar = Progress(f"球追踪 {video_id}（显卡）", n_frames, unit="帧", rate_unit="帧/秒")
    while (item := heat_q.get()) is not None:
        hms, recs_batch = item
        for hm_seq, recs in zip(hms, recs_batch):
            for hm, (i, ts, pad) in zip(hm_seq, recs):
                if pad:
                    continue
                x, y, score = decode_heatmap(hm, sw, sh, heat_thr)
                for bx, by, bp, ba in decode_blobs(hm, sw, sh):
                    blob_w.writerow([i, f"{ts:.4f}", bx, by, bp, ba])
                missing = x is None
                rows.append({"frame_index": i, "timestamp_s": ts, "x": x, "y": y, "confidence": score,
                             "source": "missing" if missing else "detected",
                             "low_confidence": missing or score < conf_thr,
                             "raw_x": x, "raw_y": y, "raw_confidence": score})
        bar.update(len(rows), count_inc=sum(len(r) - sum(p for *_, p in r) for r in recs_batch))
    blob_fh.close()
    if errors:
        raise RuntimeError(f"球追踪中途出错：{errors[0]!r}") from errors[0]
    bar.finish()
    print(f"[球追踪] 每帧所有候选点 -> {blobs_csv}", flush=True)

    interpolate_short_gaps(rows)
    fields = ["frame_index", "timestamp_s", "x", "y", "confidence", "source", "low_confidence", "raw_x", "raw_y", "raw_confidence"]
    with out_csv.open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields)
        w.writeheader()
        for r in rows:
            w.writerow({k: ("" if r[k] is None else r[k]) for k in fields})
    counts = {k: sum(r["source"] == k for r in rows) for k in ("detected", "interpolated", "missing")}
    meta = {"video": path.name, "frames": len(rows), **counts, "device": device, "batch": batch,
            "model": "models/tracknet_u8.onnx（由 TrackNet_best.pt 导出，整数输入、显卡上 /255）", "workers": workers, "elapsed_s": round(time.time() - t_start, 1),
            "method": "照搬 Badminton-Tracker m1：PIL 双三次缩放、种子 0 蓄水池背景 32 帧、不重叠 8 帧窗口、最大轮廓框中心、≤2 帧插值"}
    out_csv.with_name(out_csv.stem + "_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[球追踪] 完成：检出 {counts['detected']}，插值 {counts['interpolated']}，缺失 {counts['missing']}，"
          f"总用时 {meta['elapsed_s']} 秒 -> {out_csv}", flush=True)
    return out_csv


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description="TrackNetV3 球追踪（DirectML 显卡）")
    ap.add_argument("video_id")
    ap.add_argument("--out", type=Path, default=None, help="输出 CSV 路径，默认 outputs/<编号>/shuttle.csv")
    ap.add_argument("--batch", type=int, default=2)
    ap.add_argument("--limit", type=int, default=None, help="只处理前 N 帧（试跑）")
    ap.add_argument("--blobs", type=Path, default=None, help="每帧所有候选点的输出路径，默认 outputs/<编号>/shuttle_blobs.csv")
    ap.add_argument("--workers", type=int, default=6, help="并行缩放的线程数")
    a = ap.parse_args()
    run(a.video_id, a.out, a.batch, a.limit, workers=a.workers, blobs_csv=a.blobs)


if __name__ == "__main__":
    main()
