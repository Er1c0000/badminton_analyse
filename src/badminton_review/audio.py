"""音频击球声检测：高频段频谱通量 + 自适应阈值挑峰。

击球声是短促、偏高频的瞬态。邻场击球同样会被检到，所以这个信号只作为辅助，
需要和主场球员的运动量一起用。
"""
from __future__ import annotations

import av
import numpy as np
from scipy.ndimage import median_filter
from scipy.signal import find_peaks, stft

from .paths import resolve_video


def load_audio(video_id: str, target_sr: int = 22050) -> tuple[np.ndarray, int, float]:
    """读取单声道音频，返回 (samples, sr, start_offset_s)。时间相对视频第一帧。"""
    container = av.open(str(resolve_video(video_id)))
    vstream = container.streams.video[0]
    v_start = float(vstream.start_time * vstream.time_base) if vstream.start_time is not None else 0.0
    astream = container.streams.audio[0]
    resampler = av.AudioResampler(format="flt", layout="mono", rate=target_sr)
    chunks = []
    first_t = None
    for frame in container.decode(astream):
        if first_t is None and frame.time is not None:
            first_t = float(frame.time)
        for out in resampler.resample(frame):
            chunks.append(out.to_ndarray().reshape(-1))
    for out in resampler.resample(None):
        chunks.append(out.to_ndarray().reshape(-1))
    samples = np.concatenate(chunks).astype(np.float32)
    offset = (first_t or 0.0) - v_start
    return samples, target_sr, offset


def onset_curve(samples: np.ndarray, sr: int, band: tuple[float, float] = (1500.0, 8000.0),
                hop_s: float = 0.01) -> tuple[np.ndarray, np.ndarray]:
    """返回 (times, flux)，flux 为高频段对数谱的正向差分之和。"""
    hop = int(sr * hop_s)
    nper = hop * 4
    f, t, z = stft(samples, fs=sr, nperseg=nper, noverlap=nper - hop, boundary=None, padded=False)
    mag = np.log1p(np.abs(z[(f >= band[0]) & (f <= band[1])]) * 100)
    flux = np.maximum(np.diff(mag, axis=1), 0).sum(axis=0)
    return t[1:], flux


def detect_hits(video_id: str, min_gap_s: float = 0.25, k: float = 4.0, window_s: float = 3.0):
    """返回 dict：times、flux（曲线）、hit_times、hit_strength。

    阈值 = 滑动中位数 + k × 滑动 MAD，k 和窗口在开发集上调。
    """
    samples, sr, offset = load_audio(video_id)
    times, flux = onset_curve(samples, sr)
    times = times + offset
    hop = times[1] - times[0]
    win = max(3, int(window_s / hop) | 1)
    med = median_filter(flux, size=win, mode="nearest")
    mad = median_filter(np.abs(flux - med), size=win, mode="nearest") + 1e-6
    score = (flux - med) / mad
    peaks, _ = find_peaks(score, height=k, distance=max(1, int(min_gap_s / hop)))
    return {"times": times, "flux": flux, "score": score,
            "hit_times": times[peaks], "hit_strength": score[peaks]}
