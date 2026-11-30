"""站位分析（analysis.py）的检查，只读：python tests/test_analysis.py（需要 PYTHONPATH=src，用 doubles03 的数据）。"""
import sys

sys.path.insert(0, "src")
from badminton_review.analysis import pair_shape, stats  # noqa: E402
from badminton_review.server import _frame_data, _near_tracks  # noqa: E402

fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print(f"{'通过' if ok else 'FAIL'}  {name}  {detail}")


# 两人相对位置的判断规则
s = pair_shape([0, 1.0, 3.0], [0, 4.0, 3.2])
check("并排 → 左右站位", s["kind"] == "lr", f"{s['ang']:.0f}°")
s = pair_shape([0, 3.0, 5.5], [0, 3.3, 1.5])
check("一前一后 → 前后站位，A 在前（y 大靠网）", s["kind"] == "fb" and s["front"] == "A", f"{s['ang']:.0f}°")
s = pair_shape([0, 1.0, 1.0], [0, 3.0, 3.0])
check("45° → 斜线", s["kind"] == "diag", f"{s['ang']:.0f}°")

vid = "doubles03"
pos, tr = _frame_data(vid, "court"), _near_tracks(vid)
a, r, i = (stats(vid, f, None, pos, tr) for f in ("all", "rally", "idle"))
check("回合内 + 空闲 = 全部（采样时刻）", r["samples"] + i["samples"] == a["samples"], f"{r['samples']} + {i['samples']} = {a['samples']}")
check("回合内 + 空闲 = 全部（近端脚点）", r["near"] + i["near"] == a["near"], f"{r['near']} + {i['near']} = {a['near']}")
pr = r["pair"]
check("三种站位加起来 = A、B 都在的时刻", pr["fb"] + pr["lr"] + pr["diag"] == pr["n"] > 1000, f"{pr['fb']}+{pr['lr']}+{pr['diag']} = {pr['n']}")
check("平均相距在 1–5 米之间", 1 < pr["dist_mean"] < 5, f"{pr['dist_mean']} 米")
check("空闲时没有 A、B（只在回合内分 A、B）", i["person"]["A"]["n"] == 0 and i["pair"]["n"] == 0)
G = r["grid"]
check("热度图大小 = nx × ny", all(len(r["heat"][k]) == G["nx"] * G["ny"] for k in ("all", "A", "B")), f"{G['nx']}×{G['ny']}")
sumA = sum(r["heat"]["A"]) / r["dt"]
check("A 的热度格子总时长 ≈ A 的点数 × dt", abs(sumA - r["person"]["A"]["n"]) <= r["person"]["A"]["n"] * 0.01, f"{sumA:.0f} vs {r['person']['A']['n']}")
t20 = (tr["rallies"][20]["start_s"] + tr["rallies"][20]["end_s"]) / 2
g, c = stats(vid, "game", t20, pos, tr), stats(vid, "cur", t20, pos, tr)
check("这一分 < 这一局 < 全部回合", 0 < c["samples"] < g["samples"] < r["samples"], f"{c['samples']} < {g['samples']} < {r['samples']}")
try:
    stats(vid, "bad", None, pos, tr); check("非法筛选报错", False)
except ValueError:
    check("非法筛选报错", True)
print(f"\n{'全部通过' if not fails else f'{fails} 项失败'}")
sys.exit(1 if fails else 0)
