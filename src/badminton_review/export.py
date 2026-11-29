"""导出：去掉空闲时间的合集视频、逐分短片、字幕。原片不动。

- outputs/<编号>/<编号>_rallies.mp4：只保留每一分的片段，按顺序拼接（重新编码，带声音）
- outputs/<编号>/<编号>_rallies.srt：合集视频的字幕，显示“第 N 分 / 共 M 分，原片 mm:ss”
- outputs/<编号>/<编号>.srt：原片字幕，回合中显示“第 N 分”，空闲时间显示“空闲”
- outputs/<编号>/rallies/r001_mm-ss.mp4：可选，每一分单独一个文件
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path

import av
import numpy as np

from .paths import output_dir, resolve_video
from .progress import Progress


def _ts(sec: float) -> str:
    ms = int(round(sec * 1000))
    h, rem = divmod(ms, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _mmss(sec: float) -> str:
    m, s = divmod(int(sec), 60)
    return f"{m:02d}:{s:02d}"


def write_srt_original(video_id: str, segments: list[dict], duration: float) -> Path:
    path = output_dir(video_id) / f"{video_id}.srt"
    lines, n, cursor = [], 1, 0.0
    total = len(segments)
    for seg in segments:
        if seg["start_s"] - cursor > 0.5:
            lines += [str(n), f"{_ts(cursor)} --> {_ts(seg['start_s'])}", "空闲", ""]
            n += 1
        lines += [str(n), f"{_ts(seg['start_s'])} --> {_ts(seg['end_s'])}", f"第 {seg['id']} 分 / 共 {total} 分", ""]
        n += 1
        cursor = seg["end_s"]
    if duration - cursor > 0.5:
        lines += [str(n), f"{_ts(cursor)} --> {_ts(duration)}", "空闲", ""]
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    return path


def write_srt_condensed(video_id: str, segments: list[dict]) -> Path:
    path = output_dir(video_id) / f"{video_id}_rallies.srt"
    lines, cursor = [], 0.0
    for i, seg in enumerate(segments, 1):
        dur = seg["end_s"] - seg["start_s"]
        lines += [str(i), f"{_ts(cursor)} --> {_ts(cursor + dur)}",
                  f"第 {seg['id']} 分 / 共 {len(segments)} 分　原片 {_mmss(seg['start_s'])}", ""]
        cursor += dur
    path.write_text("\n".join(lines), encoding="utf-8-sig")
    return path


def _cut(video_id: str, ranges: list[tuple[float, float]], out_path: Path, label: str,
         crf: int = 21, preset: str = "veryfast", show_progress: bool = True) -> Path:
    """把原片中的若干时间段按顺序拼成一个新视频（重新编码，带声音）。"""
    src = resolve_video(video_id)
    ranges = sorted(ranges)
    inp = av.open(str(src))
    vin = inp.streams.video[0]
    ain = inp.streams.audio[0] if inp.streams.audio else None
    v_start = float(vin.start_time * vin.time_base) if vin.start_time is not None else 0.0

    out = av.open(str(out_path), "w")
    rate = Fraction(vin.average_rate).limit_denominator(1001) if vin.average_rate else Fraction(30)
    vout = out.add_stream("libx264", rate=rate)
    vout.width, vout.height = vin.codec_context.width, vin.codec_context.height
    vout.pix_fmt = "yuv420p"
    vout.options = {"crf": str(crf), "preset": preset}
    vout.time_base = Fraction(1, 90000)
    aout = None
    if ain is not None:
        sr = ain.codec_context.sample_rate or 44100
        aout = out.add_stream("aac", rate=sr)
        aout.layout = "stereo"
        resampler = av.AudioResampler(format="fltp", layout="stereo", rate=sr)
        fifo = av.AudioFifo()
        a_written = 0

    starts = np.array([r[0] for r in ranges])
    offsets = np.cumsum([0.0] + [e - s for s, e in ranges])  # 每段在输出里的起点

    def map_time(t: float) -> float | None:
        k = np.searchsorted(starts, t, side="right") - 1
        if k < 0 or t >= ranges[k][1]:
            return None
        return offsets[k] + (t - ranges[k][0])

    total_out = float(offsets[-1])
    bar = Progress(label, total_out, unit="秒", rate_unit="帧/秒") if show_progress else None
    last_pts = -1
    streams = [vin] + ([ain] if ain is not None else [])
    for s, e in ranges:  # 跳到每段前面一点再解码，避免从头解码整段原片
        inp.seek(int(max(0.0, s - 2.0 + v_start) / vin.time_base), stream=vin, backward=True)
        for packet in inp.demux(*streams):
            done_range = False
            for frame in packet.decode():
                if frame.time is None:
                    continue
                t = float(frame.time) - v_start
                if t >= e:
                    if packet.stream.type == "video":
                        done_range = True
                    continue
                if t < s:
                    continue
                nt = map_time(t)
                if nt is None:
                    continue
                if packet.stream.type == "video":
                    pts = int(round(nt * 90000))
                    if pts <= last_pts:
                        continue
                    last_pts = pts
                    vf = frame.reformat(format="yuv420p")
                    vf.pts, vf.time_base = pts, Fraction(1, 90000)
                    for pkt in vout.encode(vf):
                        out.mux(pkt)
                    if bar:
                        bar.update(nt)
                elif aout is not None:
                    for rf in resampler.resample(frame):
                        rf.pts = None
                        fifo.write(rf)
                    while fifo.samples >= 1024:
                        af = fifo.read(1024)
                        af.pts, af.time_base = a_written, Fraction(1, aout.rate)
                        a_written += 1024
                        for pkt in aout.encode(af):
                            out.mux(pkt)
            if done_range:
                break
    for pkt in vout.encode():
        out.mux(pkt)
    if aout is not None:
        if fifo.samples:
            af = fifo.read()
            af.pts, af.time_base = a_written, Fraction(1, aout.rate)
            for pkt in aout.encode(af):
                out.mux(pkt)
        for pkt in aout.encode():
            out.mux(pkt)
    out.close()
    inp.close()
    if bar:
        bar.finish(f"-> {out_path}")
    return out_path


def export_condensed(video_id: str, segments: list[dict]) -> Path:
    out = output_dir(video_id) / f"{video_id}_rallies.mp4"
    return _cut(video_id, [(s["start_s"], s["end_s"]) for s in segments], out, f"导出合集 {video_id}")


def export_clips(video_id: str, segments: list[dict]) -> Path:
    folder = output_dir(video_id) / "rallies"
    folder.mkdir(exist_ok=True)
    bar = Progress(f"导出逐分短片 {video_id}", len(segments), unit="段", rate_unit="段/秒")
    for i, seg in enumerate(segments, 1):
        name = f"r{seg['id']:03d}_{_mmss(seg['start_s']).replace(':', '-')}.mp4"
        _cut(video_id, [(seg["start_s"], seg["end_s"])], folder / name, name, show_progress=False)
        bar.update(i)
    bar.finish(f"-> {folder}")
    return folder
