"""把人工补充的样本（data/manual/*.csv）合并进九字段竞品表。

用法：
1. 在 data/manual/jd_samples.csv 里按模板填行（示例行会被自动忽略）
2. 执行 ./venv/bin/python analysis/merge_manual.py
3. 输出 data/processed/competitors_raw.csv 并打印各字段填充率
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

import export_competitors as base

ROOT = Path(__file__).resolve().parents[1]
MANUAL = ROOT / "data" / "manual"
OUT = ROOT / "data" / "processed" / "competitors_raw.csv"


def _read_manual() -> pd.DataFrame:
    frames = []
    for path in sorted(MANUAL.glob("*.csv")):
        df = pd.read_csv(path, dtype=str)
        df = df[~df["型号"].astype(str).str.contains("示例", na=False)]
        df = df[df["型号"].astype(str).str.strip() != ""]
        if not df.empty:
            df["数据来源"] = "人工样本"
            frames.append(df)
    if not frames:
        return pd.DataFrame(columns=base.FIELDS + base.EXTRA)
    return pd.concat(frames, ignore_index=True)


def main() -> None:
    auto = base.build()
    manual = _read_manual()
    df = pd.concat([auto, manual], ignore_index=True)
    df = df.drop_duplicates(subset=["型号", "数据来源"])
    df.to_csv(OUT, index=False, encoding="utf-8-sig")

    print(f"自动 {len(auto)} 行 + 人工 {len(manual)} 行 -> 合计 {len(df)} 行\n")
    print(f"{'字段':<10}{'非空':>6}{'填充率':>9}")
    for col in base.FIELDS + base.EXTRA:
        filled = df[col].notna() & (df[col].astype(str).str.strip() != "")
        print(f"{col:<10}{filled.sum():>6}{filled.mean():>9.0%}")


if __name__ == "__main__":
    main()
