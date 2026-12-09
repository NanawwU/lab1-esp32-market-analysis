"""天猫竞品与评论可视化。"""
import re
from collections import Counter

import jieba
import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

BASE = "/Users/fanke/Documents/Trae-CN/temp_20261125_01"
PROC = f"{BASE}/data/processed"
FIG = f"{BASE}/analysis/figures"
plt.rcParams["font.sans-serif"] = ["Arial Unicode MS", "Songti SC", "PingFang HK", "Heiti TC"]
plt.rcParams["axes.unicode_minus"] = False

STOP = set("的 了 是 也 都 就 很 和 与 在 有 我 你 他 这 那 个 就 还 不 没 好 一个 什么 可以 这个 那个".split())
STOP |= {"购买", "评价", "商品", "东西", "感觉", "觉得", "真的", "非常", "比较", "一下", "使用", "东西"}


def num(v) -> float:
    s = str(v)
    m = re.search(r"([\d.]+)\s*万", s)
    if m:
        return float(m.group(1)) * 10000
    m = re.search(r"([\d.]+)", s)
    return float(m.group(1)) if m else 0.0


def main() -> None:
    df = pd.read_csv(f"{PROC}/tmall_comments_clean.csv")
    print("评论行数", len(df))

    # 图1：各商品评价数
    g = (
        df.groupby("商品标题", dropna=False)
        .agg(评价数_数值=("评价数_数值", "max"), 好评率=("好评率", "first"), sku=("sku", "first"), 评论条数=("评论内容", "count"))
        .reset_index()
    )
    g = g[g["评价数_数值"] > 0].sort_values("评价数_数值").reset_index(drop=True)
    # 截断后可能出现同名（同款不同链接），用 sku 后 4 位区分，避免 y 轴合并
    g["短名"] = g["商品标题"].str.slice(0, 16) + "…"
    dup = g["短名"].duplicated(keep=False)
    g.loc[dup, "短名"] = g.loc[dup].apply(
        lambda r: f"{r['商品标题'][:14]}…({str(r['sku'])[-4:]})", axis=1
    )

    def short_rate(s) -> str:
        m = re.search(r"([\d.]+)%", str(s))
        return f"{m.group(1)}%" if m else ""

    g["好评率_短"] = g["好评率"].map(short_rate)

    fig, ax = plt.subplots(figsize=(11, 7))
    bars = ax.barh(g["短名"], g["评价数_数值"], color="#3b82f6")
    offset = g["评价数_数值"].max() * 0.012
    for b, r in zip(bars, g["好评率_短"]):
        if not r:
            continue
        ax.text(b.get_width() + offset, b.get_y() + b.get_height() / 2, r, va="center", fontsize=8, color="#475569")
    ax.set_xlim(0, g["评价数_数值"].max() * 1.15)
    ax.set_xlabel("累计评价数（条）；柱右为近 3 个月好评率")
    ax.set_title(f"天猫 ESP32 相关商品评价数分布（n={len(g)}，2026-11-26 采集）", fontsize=13)
    ax.grid(axis="x", alpha=0.25)
    fig.tight_layout()
    fig.savefig(f"{FIG}/fig4_tmall_products.png", dpi=160)
    plt.close(fig)

    # 图2：评论词频
    words: Counter = Counter()
    for text in df["评论内容"].dropna().astype(str):
        for w in jieba.cut(text):
            w = w.strip()
            if len(w) >= 2 and w not in STOP and not w.isdigit() and re.search(r"[\u4e00-\u9fa5]", w):
                words[w] += 1
    top = words.most_common(20)
    pd.DataFrame(top, columns=["词", "频次"]).to_csv(f"{PROC}/tmall_word_freq.csv", index=False, encoding="utf-8-sig")

    fig, ax = plt.subplots(figsize=(11, 6.5))
    ax.barh([w for w, _ in top][::-1], [c for _, c in top][::-1], color="#0ea5e9")
    ax.set_xlabel("出现次数")
    ax.set_title(f"天猫 ESP32 评论高频词 Top20（评论 {len(df)} 条）", fontsize=13)
    ax.grid(axis="x", alpha=0.25)
    fig.tight_layout()
    fig.savefig(f"{FIG}/fig5_tmall_words.png", dpi=160)
    plt.close(fig)

    print("商品数", len(g), "| 词表", len(words))
    print("fig4/fig5 已生成")


if __name__ == "__main__":
    main()
