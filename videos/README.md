# 视频素材清单

## 命名规则

`<类型><两位序号>_<机位>_<分辨率><帧率>.mp4`，例如 `doubles02_oblique_1080p30.mp4`。

- 类型：`doubles`（双打比赛）、`singles`（单打）、`drill`（单人练习或动作）
- 机位：`rear`（底线后方正中）、`side-rear`（侧后方）、`oblique`（斜侧）、`side`（正侧面，用于动作）
- 序号按加入顺序递增，不复用

## 目录

- `raw/`：原始素材，只读。不要覆盖或重新编码。
- `clips/`：从原始素材剪出的短片。命名为 `<原片名>_<起点秒>-<终点秒>.mp4`，旁边放一份同名的 `_provenance.json`，记录起点偏移。

## 素材

| 文件 | 原文件名 | 分辨率 / 帧率 | 时长 | 机位与特点 | SHA256 |
| --- | --- | --- | --- | --- | --- |
| `raw/doubles01_side-rear_720p30.mp4` | `oAbQiEAiKIT83eTwmQAeFzEOZPtzBvxCenn00j.mp4` | 1280×720 / 30 fps | 18:56 | 固定侧后方，邻场入镜。元数据显示来自抖音导出 | `4106e2233fe738a6bde213699e0714bc68abe5cfb4f0505028ed7160ac979a78` |
| `raw/doubles02_oblique_1080p30.mp4` | `喊男生过来是陪练也是打对抗.mp4` | 1920×1080 / 30 fps | 2:06 | 固定斜侧，四人较清楚，部分底线角点出画，邻场入镜。元数据显示经 B 站转码 | `d3be554c1634eec50a08ee99a74c8d36be305864a71959a469902cc36a370c4a` |

## 派生文件

- `../outputs/doubles01/review-frames.jpg`：doubles01 的 12 张复盘画面，原名 `badminton-review-frames.jpg`。
- `../validation/Badminton-Tracker/data/new-doubles-62-67.mp4`：doubles02 的 62–67 秒短片，首轮验证用。它的 provenance 文件里记录的是改名前的路径，用上表的 SHA256 对应。
