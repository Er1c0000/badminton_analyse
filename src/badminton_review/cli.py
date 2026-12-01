"""命令行入口：python -m badminton_review <子命令> <视频编号>

新视频最简单的用法：
  process  doubles05                                  一键：机位检测 → 人体检测 → 球追踪 → 切割（有标定时）

分步（以 doubles01 为例）：
  detect   doubles01                                  整图人体检测
  detect   doubles01 --crop x0,y0,x1,y1 --imgsz 1280 --tag far   远端放大检测（可选）
  segment  doubles01                                  切出每一分 -> outputs/doubles01/segments.json
  web      [doubles01] [--view heatmap]               打开工作台
  review   doubles01                                  打开工作台的片段视图，检查和修正 -> labels/doubles01_segments.json
  export   doubles01 [--clips]                        导出去掉空闲时间的合集视频和字幕
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(prog="badminton_review")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("detect", help="采样跑人体姿态检测")
    p.add_argument("video_id")
    p.add_argument("--fps", type=float, default=10.0)
    p.add_argument("--imgsz", type=int, default=960)
    p.add_argument("--threads", type=int, default=8)
    p.add_argument("--limit", type=float, default=None, help="只处理前 N 秒，用于试跑")
    p.add_argument("--crop", type=str, default=None, help="只检测区域 x0,y0,x1,y1（原图像素），用于放大远处的人")
    p.add_argument("--tag", type=str, default="", help="输出文件后缀，如 far -> persons_far.csv")

    p = sub.add_parser("segment", help="切出每一分（发球到死球）")
    p.add_argument("video_id")
    p.add_argument("--no-audio", action="store_true", help="不用音频击球声")
    p.add_argument("--set", nargs="*", default=[], metavar="参数=值", help="覆盖 SegmentParams，如 on_threshold=1.5")

    p = sub.add_parser("process", help="一键处理新视频：机位检测 → 人体检测 → 球追踪 → 切割（能续跑）")
    p.add_argument("video_id")
    p.add_argument("--force", action="store_true", help="已有结果也重新做")

    p = sub.add_parser("camera", help="检测摄像机有没有被碰动，分出机位稳定段（outputs/<编号>/camera.json）")
    p.add_argument("video_id")

    p = sub.add_parser("identity", help="近端两人身份：外观特征 + 一分之内的跟踪（outputs/<编号>/near_tracks.json）")
    p.add_argument("video_id")
    p.add_argument("--refresh", action="store_true", help="重新提取外观特征")

    p = sub.add_parser("hits", help="自动检测每一拍的击球（outputs/<编号>/hits_auto.json），需要先有 shuttle_blobs.csv")
    p.add_argument("video_id")

    p = sub.add_parser("launch", help="托管启动工作台（启动工作台.bat 调用它），页面上可一键重启后端")
    p.add_argument("video_id", nargs="?")
    p.add_argument("--port", type=int, default=8000)
    p.add_argument("--no-browser", action="store_true")

    p = sub.add_parser("tune", help="在人工标注过的时间段上网格搜索切割参数（目标：修正操作最少）")
    p.add_argument("video_id")
    p.add_argument("--win", nargs=2, type=float, metavar=("开始秒", "结束秒"), required=True)
    p.add_argument("--exclude", nargs=2, type=float, action="append", default=[], metavar=("起", "止"),
                   help="排除某条标注（比如误操作留下的段），可重复")
    p.add_argument("--save", action="store_true", help="把最优参数写到 configs/<编号>_segment.json，segment 会自动使用")

    for name, helptext in (("web", "打开工作台"), ("review", "打开工作台的片段视图（等同 web --view segments）")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("video_id", nargs="?" if name == "web" else None)
        p.add_argument("--view", default=None if name == "web" else "segments")
        p.add_argument("--port", type=int, default=8000)
        p.add_argument("--no-browser", action="store_true")

    p = sub.add_parser("export", help="导出合集视频、字幕（人工修正优先）")
    p.add_argument("video_id")
    p.add_argument("--clips", action="store_true", help="同时导出每一分的单独短片")
    p.add_argument("--srt-only", action="store_true", help="只生成字幕，不导出视频")

    args = parser.parse_args(argv)
    if args.cmd == "detect":
        from .detect import run_detect
        crop = tuple(int(v) for v in args.crop.split(",")) if args.crop else None
        run_detect(args.video_id, sample_fps=args.fps, imgsz=args.imgsz, threads=args.threads, limit_s=args.limit,
                   crop=crop, tag=args.tag)

    elif args.cmd == "segment":
        from dataclasses import fields
        from .paths import output_dir
        from .segment import SegmentParams, compute_signals, find_segments, save_segments, save_signals_csv
        from .export import write_srt_original
        params = SegmentParams()
        types = {f.name: f.type for f in fields(SegmentParams)}
        from .paths import CONFIGS_DIR
        tuned = CONFIGS_DIR / f"{args.video_id}_segment.json"
        if tuned.exists():
            saved = json.loads(tuned.read_text(encoding="utf-8"))["params"]
            for k, v in saved.items():
                if k in types:
                    setattr(params, k, v)
            print(f"[segment] 使用调好的参数 {tuned.name}", flush=True)
        for kv in args.set:
            k, v = kv.split("=", 1)
            if k not in types:
                raise SystemExit(f"未知参数 {k}，可用：{', '.join(types)}")
            setattr(params, k, int(v) if types[k] in (int, "int") else float(v))
        meta = json.loads((output_dir(args.video_id) / "persons_meta.json").read_text(encoding="utf-8"))
        duration = float(meta["duration_s"])
        print(f"[segment] 计算运动量{'' if args.no_audio else '和击球声'}…", flush=True)
        sig = compute_signals(args.video_id, params, use_audio=not args.no_audio)
        segs = find_segments(sig, params, duration)
        save_signals_csv(args.video_id, sig)
        path = save_segments(args.video_id, segs, params, duration)
        write_srt_original(args.video_id, segs, duration)
        kept = sum(s["end_s"] - s["start_s"] for s in segs)
        print(f"[segment] 切出 {len(segs)} 分，保留 {kept / 60:.1f} 分钟 / 原片 {duration / 60:.1f} 分钟"
              f"（{kept / duration * 100:.0f}%）-> {path}", flush=True)

    elif args.cmd == "process":
        from .process import process
        process(args.video_id, force=args.force)

    elif args.cmd == "camera":
        from .camera import detect
        detect(args.video_id)

    elif args.cmd == "identity":
        from .identity import run
        run(args.video_id, refresh=args.refresh)

    elif args.cmd == "hits":
        from .hits import run as run_hits
        print(f"[击球] -> {run_hits(args.video_id)}", flush=True)

    elif args.cmd == "launch":
        from .launcher import launch
        launch(args.video_id, port=args.port, open_browser=not args.no_browser)

    elif args.cmd == "tune":
        from datetime import datetime
        from .paths import CONFIGS_DIR
        from .tune import run_tune
        res = run_tune(args.video_id, tuple(args.win), [tuple(e) for e in args.exclude])
        if args.save:
            path = CONFIGS_DIR / f"{args.video_id}_segment.json"
            path.write_text(json.dumps({
                "params": res["best"], "tuned_on": {"window_s": args.win, "excluded": args.exclude,
                                                    "truth_rallies": res["truth_rallies"]},
                "cost": res["cost"], "tuned_at": datetime.now().isoformat(timespec="seconds"),
                "note": "调参用的是开发集；效果要在没参与调参的留出集上检验",
            }, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"[tune] 最优参数已写入 {path}", flush=True)

    elif args.cmd in ("web", "review"):
        from .server import serve
        serve(args.video_id, view=args.view, port=args.port, open_browser=not args.no_browser)

    elif args.cmd == "export":
        from .export import export_clips, export_condensed, write_srt_condensed, write_srt_original
        from .paths import output_dir
        from .segment import load_final_segments
        segs = sorted(load_final_segments(args.video_id), key=lambda s: s["start_s"])
        for i, s in enumerate(segs, 1):
            s["id"] = i
        meta = json.loads((output_dir(args.video_id) / "persons_meta.json").read_text(encoding="utf-8"))
        write_srt_original(args.video_id, segs, float(meta["duration_s"]))
        write_srt_condensed(args.video_id, segs)
        print(f"[export] 字幕已生成，共 {len(segs)} 分", flush=True)
        if not args.srt_only:
            export_condensed(args.video_id, segs)
            if args.clips:
                export_clips(args.video_id, segs)


if __name__ == "__main__":
    main()
