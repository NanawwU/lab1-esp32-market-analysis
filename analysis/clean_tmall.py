"""天猫评论清洗：去重、缺失值处理、字段标准化，并输出缺失报表与字段字典。

输入：data/raw/tmall_comments_all_*.csv（全量抓取结果）
输出：
    data/processed/tmall_comments_clean.csv
    data/processed/missing_report.csv
    data/processed/field_dict.csv
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "processed"
OUT.mkdir(parents=True, exist_ok=True)

# 负向词表：用于标记差评倾向（仅做粗筛，结论需人工复核）
NEG_WORDS = ["差", "坏", "失望", "退货", "退款", "发烫", "太大", "贵", "慢", "卡", "断", "假", "骗", "问题", "不好", "垃圾", "瑕疵", "松动", "烧"]
NEG_PREFIX = ("不", "没", "无", "别", "非")
# 含负向字但语义为正的固定搭配，匹配前先剔除
WHITELIST = ["差不多", "发烧友", "不错", "不差", "不贵", "不卡", "不慢", "不大", "没问题", "无问题", "不断", "不烧", "不假", "不赖", "烧录", "烧写"]
CHIP_RE = re.compile(r"ESP32[- ]?(S3|S2|C3|C6|C2|H2|P4)|ESP8266", re.I)


def _to_half_width(text: str) -> str:
    return unicodedata.normalize("NFKC", str(text or "")).strip()


def _count_num(text: str) -> float:
    """把“1万+”“1000+”转成数值。"""
    s = str(text or "")
    m = re.match(r"([\d.]+)\s*万", s)
    if m:
        return float(m.group(1)) * 10000
    m = re.match(r"([\d.]+)", s)
    return float(m.group(1)) if m else 0.0


def _rate_num(text: str) -> float:
    m = re.search(r"([\d.]+)%", str(text or ""))
    return float(m.group(1)) if m else float("nan")


def _neg_flag(text: str) -> int:
    """命中负向词返回 1；否定词与固定搭配先剔除，避免“发热不大/差不多”误判。"""
    cleaned = text
    for phrase in WHITELIST:
        cleaned = cleaned.replace(phrase, "")
    for word in NEG_WORDS:
        for m in re.finditer(word, cleaned):
            prefix = cleaned[max(0, m.start() - 3):m.start()]
            if any(p in prefix for p in NEG_PREFIX):
                continue
            return 1
    return 0


def main() -> None:
    files = sorted(set(RAW.glob("tmall_comments_*.csv")) | set(RAW.glob("tmall_preview16_*.csv")))
    frames = []
    for f in files:
        try:
            part = pd.read_csv(f, encoding="utf-8-sig")
        except Exception:  # noqa: BLE001
            continue
        if len(part) == 0:
            continue
        part["数据来源文件"] = f.name
        frames.append(part)
    if not frames:
        print("未找到有数据的评论文件，请先运行抓取")
        sys.exit(1)
    df = pd.concat(frames, ignore_index=True)
    print(f"合并 {len(frames)} 个文件，共 {len(df)} 行")
    # 兼容缺列（预览文件无 追评/有用数）
    for col in ["追评", "有用数", "购买规格", "好评率", "总评价数"]:
        if col not in df.columns:
            df[col] = "" if col != "有用数" else 0
    src_rows = len(df)

    # 1. 字段标准化
    df["评论内容"] = df["评论内容"].map(_to_half_width)
    df["购买规格"] = df["购买规格"].map(_to_half_width)
    df["追评"] = df["追评"].map(_to_half_width)
    df["商品标题"] = df["商品标题"].map(_to_half_width)
    df["评论时间"] = pd.to_datetime(df["评论时间"], errors="coerce")
    df["评价数_数值"] = df["总评价数"].map(_count_num).astype("int64")
    df["好评率_数值"] = df["好评率"].map(_rate_num)
    df["内容长度"] = df["评论内容"].str.len()
    df["芯片型号"] = df["购买规格"].str.extract(CHIP_RE, expand=False).str.upper().fillna("未标注")
    df["芯片型号"] = df["芯片型号"].where(df["芯片型号"] != "UNKNOWN", "未标注")
    df["差评倾向"] = df["评论内容"].map(_neg_flag)
    df["有用数"] = pd.to_numeric(df["有用数"], errors="coerce").fillna(0).astype(int)

    # 2. 去重：同一商品、同一时间、同一内容视为重复
    before = len(df)
    df = df.drop_duplicates(subset=["sku", "评论时间", "评论内容"], keep="first")
    dup_removed = before - len(df)

    # 3. 缺失值处理：正文为空无法用于分析，直接删除；其余按语义填充
    empty_content = df["评论内容"].isna() | (df["评论内容"] == "")
    df = df[~empty_content]
    df["追评"] = df["追评"].fillna("")
    df["购买规格"] = df["购买规格"].replace("", "未标注")
    df["评论时间"] = df["评论时间"].fillna(pd.Timestamp("1970-01-01"))

    # 4. 缺失报表
    report = (
        df.isna().sum()
        .rename("缺失数")
        .to_frame()
        .assign(缺失率=lambda x: (x["缺失数"] / len(df)).round(4))
        .reset_index()
        .rename(columns={"index": "字段"})
    )
    actions = {
        "评论内容": "删除（无正文不可分析）",
        "追评": "填充空字符串",
        "购买规格": "填充“未标注”",
        "评论时间": "异常值转 1970-01-01",
        "有用数": "填充 0",
        "好评率_数值": "保留缺失（商品级新链接无评分）",
    }
    report["处理方式"] = report["字段"].map(actions).fillna("无需处理")

    # 5. 字段字典
    field_dict = pd.DataFrame(
        [
            ("sku", "string", "商品 ID", "天猫商品页 URL 的 id 参数"),
            ("商品标题", "string", "商品标题", "商品详情页 <title>"),
            ("总评价数", "string", "平台展示的评价总数（含模糊量词）", "rate.tmall.com 聚合"),
            ("好评率", "string", "近 3 个月好评率文本", "rate.tmall.com 聚合"),
            ("评论时间", "datetime", "评论发表日期", "rate.tmall.com rateDate"),
            ("评论内容", "string", "评论正文，已脱敏", "rate.tmall.com rateContent"),
            ("购买规格", "string", "买家所购 SKU 规格", "rate.tmall.com auctionSku"),
            ("追评", "string", "追评正文，无则为空", "rate.tmall.com appendComment"),
            ("有用数", "int", "该评论被标记有用的次数", "rate.tmall.com useful"),
            ("评价数_数值", "int", "总评价数数值化（1万+ → 10000）", "派生"),
            ("好评率_数值", "float", "好评率数值化（99.9% → 99.9）", "派生"),
            ("内容长度", "int", "评论正文字符数", "派生"),
            ("芯片型号", "string", "从购买规格提取的芯片系列", "派生（正则）"),
            ("差评倾向", "int", "命中负向词表为 1，否则 0", "派生（正则）"),
        ],
        columns=["字段", "类型", "口径说明", "来源"],
    )

    df.to_csv(OUT / "tmall_comments_clean.csv", index=False, encoding="utf-8-sig")
    report.to_csv(OUT / "missing_report.csv", index=False, encoding="utf-8-sig")
    field_dict.to_csv(OUT / "field_dict.csv", index=False, encoding="utf-8-sig")

    print(f"原始 {src_rows} 行 -> 清洗后 {len(df)} 行（去重 {dup_removed}，空正文 {int(empty_content.sum())}）")
    print(f"商品数 {df['sku'].nunique()}，时间范围 {df['评论时间'].min().date()} ~ {df['评论时间'].max().date()}")
    print(f"差评倾向 {int(df['差评倾向'].sum())} 条，占比 {df['差评倾向'].mean():.1%}")
    print("输出：tmall_comments_clean.csv / missing_report.csv / field_dict.csv")


if __name__ == "__main__":
    main()
