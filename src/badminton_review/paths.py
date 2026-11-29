"""项目路径和视频编号解析。视频编号是 videos/raw 下文件名的第一段，如 doubles02。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RAW_DIR = ROOT / "videos" / "raw"
OUTPUTS_DIR = ROOT / "outputs"
LABELS_DIR = ROOT / "labels"
CONFIGS_DIR = ROOT / "configs"
MODELS_DIR = ROOT / "models"


def resolve_video(video_id: str) -> Path:
    matches = sorted(RAW_DIR.glob(f"{video_id}_*.mp4"))
    if len(matches) != 1:
        raise FileNotFoundError(f"在 {RAW_DIR} 下找到 {len(matches)} 个编号为 {video_id} 的视频，应为 1 个")
    return matches[0]


def output_dir(video_id: str) -> Path:
    path = OUTPUTS_DIR / video_id
    path.mkdir(parents=True, exist_ok=True)
    return path
