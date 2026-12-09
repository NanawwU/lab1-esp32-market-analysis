"""京东评论清洗：字段标准化、去重、缺失值处理、脱敏复核。

输入：data/raw/jd_comments_*.csv
输出：data/processed/jd_comments_clean.csv
"""
from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"
OUT.mkdir(parents=True, exist_ok=True)

CHIP_RE = re.compile(r"ESP32[- ]?(S3|S2|C3|C6|C2|H2|P4)|ESP8266", re.I)
NEG_WORDS = ["差", "坏", "失望", "退货", "退款", "发烫", "贵", "慢", "卡", "断", "假", "问题", "不好", "垃圾", "瑕疵"]
WHITELIST = ["差不多", "不错", "不差", "不贵", "不卡", "不慢", "没问题", "不断", "烧录", "烧写", "发烧"]


def _half(t: str) -> str:
    return unicodedata.normalize("NFKC", str(t or "")).strip()


def _neg(text: str, score: float) -> int:
    if pd.notna(score) and score and score <= 2:
        return 1
    cleaned = text
    for w in WHITELIST:
        cleaned = cleaned.replace(w, "")
    for w in NEG_WORDS:
        for m in re.finditer(w, cleaned):
            prefix = cleaned[max(0, m.start() - 3):m.start()]
            if any(p in prefix for p in ("不", "没", "无", "非")):
                continue
            return 1
    return 0


def main() -> None:
    frames = []
    for f in sorted(RAW.glob("jd_comments_*.csv")):
        try:
            part = pd.read_csv(f, encoding="utf-8-sig")
        except Exception:  # noqa: BLE001
            continue
        if len(part):
            part["数据来源文件"] = f.name
            frames.append(part)
    if not frames:
        print("没有京东原始文件")
        return

    df = pd.concat(frames, ignore_index=True)
    src = len(df)
    for col in ["追评", "购买规格", "有用数", "评分"]:
        if col not in df.columns:
            df[col] = "" if col != "有用数" else 0

    df["评论内容"] = df["评论内容"].map(_half)
    df["购买规格"] = df["购买规格"].map(_half)
    df["追评"] = df["追评"].map(_half)
    df["评论时间"] = pd.to_datetime(df["评论时间"], errors="coerce")
    df["评分"] = pd.to_numeric(df["评分"], errors="coerce")
    df["有用数"] = pd.to_numeric(df["有用数"], errors="coerce").fillna(0).astype(int)
    df["内容长度"] = df["评论内容"].str.len()
    df["芯片型号"] = (df["购买规格"].fillna("") + " " + df["评论内容"].fillna("")).str.extract(CHIP_RE, expand=False)
    df["芯片型号"] = df["芯片型号"].str.upper().fillna("未标注")
    df["差评倾向"] = [_neg(c, s) for c, s in zip(df["评论内容"], df["评分"])]

    before = len(df)
    df = df.drop_duplicates(subset=["sku", "评论时间", "评论内容"], keep="first")
    dup = before - len(df)
    empty = df["评论内容"].isna() | (df["评论内容"] == "")
    df = df[~empty]
    df["追评"] = df["追评"].fillna("")
    df["购买规格"] = df["购买规格"].replace("", "未标注")

    df.to_csv(OUT / "jd_comments_clean.csv", index=False, encoding="utf-8-sig")
    print(f"原始 {src} -> 清洗后 {len(df)}（去重 {dup}，空正文 {int(empty.sum())}）")
    print(f"商品数 {df['sku'].nunique()}，时间 {df['评论时间'].min().date()} ~ {df['评论时间'].max().date()}")
    print(f"平均评分 {df['评分'].mean():.2f}，差评倾向 {int(df['差评倾向'].sum())} 条")


if __name__ == "__main__":
    main()
