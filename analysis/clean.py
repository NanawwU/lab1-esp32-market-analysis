"""pandas 清洗：去重、缺失值处理、字段标准化（实验步骤 3）。

输入：data/raw/*.csv（历次抓取）
输出：data/processed/*.csv（可直接进入 pandas 分析的干净宽表）
"""
from __future__ import annotations

import pandas as pd

from common import DATA_PROCESSED, DATA_RAW, log

# 不同分销商对同一厂商的写法不一致，做一次字段标准化
BRAND_ALIASES = {
    "espressif": "Espressif Systems",
    "espressif systems": "Espressif Systems",
    "olimex": "Olimex",
    "olimex ltd": "Olimex",
    "olimex ltd.": "Olimex",
    "st": "STMicroelectronics",
    "stmicroelectronics": "STMicroelectronics",
}


def _load(prefix: str) -> pd.DataFrame | None:
    files = sorted(DATA_RAW.glob(f"{prefix}_*.csv"))
    if not files:
        log.warning("未找到 %s 的原始数据，请先执行 crawl", prefix)
        return None
    frames = [pd.read_csv(f) for f in files]
    df = pd.concat(frames, ignore_index=True)
    log.info("%s：读取 %s 个文件，共 %s 行", prefix, len(files), len(df))
    return df


def _report(name: str, before: int, after: int) -> None:
    log.info("%s：去重后 %s -> %s 行", name, before, after)


def clean_components() -> pd.DataFrame | None:
    df = _load("lcsc")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["provider", "model", "keyword"]).copy()
    df["price"] = pd.to_numeric(df["price"], errors="coerce")
    df["stock"] = pd.to_numeric(df["stock"], errors="coerce").fillna(0).astype(int)
    df["min_buy"] = pd.to_numeric(df["min_buy"], errors="coerce").fillna(1).astype(int)
    df["brand"] = (
        df["brand"]
        .fillna("未知")
        .astype(str)
        .str.strip()
        .apply(lambda b: BRAND_ALIASES.get(b.lower(), b))
    )
    df["package"] = df["package"].fillna("未知")
    df["delivery_days"] = df["delivery_days"].fillna("")
    df["model"] = df["model"].astype(str).str.strip()
    df = df[df["price"].notna() | (df["stock"] > 0)]
    _report("元器件", before, len(df))
    df.to_csv(DATA_PROCESSED / "components.csv", index=False, encoding="utf-8-sig")
    return df


def clean_community() -> pd.DataFrame | None:
    df = _load("community")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["url"]).copy()
    for col in ("views", "likes", "collections"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    df["publish_date"] = pd.to_datetime(df["publish_date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["publish_date"] = df["publish_date"].fillna("")
    df["title"] = df["title"].astype(str).str.strip()
    df = df[df["title"] != ""]
    _report("技术社区", before, len(df))
    df.to_csv(DATA_PROCESSED / "community.csv", index=False, encoding="utf-8-sig")
    return df


def clean_github() -> pd.DataFrame | None:
    df = _load("github")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["repo"]).copy()
    for col in ("stars", "forks", "open_issues"):
        df[col] = pd.to_numeric(df[col], errors="coerce").fillna(0).astype(int)
    _report("GitHub", before, len(df))
    df.to_csv(DATA_PROCESSED / "github.csv", index=False, encoding="utf-8-sig")
    return df


def clean_ecommerce() -> pd.DataFrame | None:
    df = _load("jd")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["title", "shop"]).copy()
    df["price"] = pd.to_numeric(
        df["price"].astype(str).str.replace(r"[^0-9.]", "", regex=True), errors="coerce"
    )
    df["comments"] = (
        df["comments"].astype(str).str.extract(r"([0-9.]+)").iloc[:, 0].astype(float).fillna(0).astype(int)
    )
    df = df[df["title"].astype(str).str.strip() != ""]
    _report("京东", before, len(df))
    df.to_csv(DATA_PROCESSED / "ecommerce.csv", index=False, encoding="utf-8-sig")
    return df


def clean_suning() -> pd.DataFrame | None:
    """苏宁备选源：仅标题/评价数/店铺可用，价格缺失需在报告中注明。"""
    df = _load("suning")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["sku"]).copy()
    df["comments"] = pd.to_numeric(df["comments"], errors="coerce").fillna(0).astype(int)
    df["title"] = df["title"].astype(str).str.strip()
    df = df[df["title"] != ""]
    _report("苏宁", before, len(df))
    df.to_csv(DATA_PROCESSED / "suning.csv", index=False, encoding="utf-8-sig")
    return df


def clean_segmentfault() -> pd.DataFrame | None:
    """技术社区补充源：按 URL 去重，补全日期与点赞。"""
    df = _load("segmentfault")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["url"]).copy()
    df["likes"] = pd.to_numeric(df["likes"], errors="coerce").fillna(0).astype(int)
    df["publish_date"] = pd.to_datetime(df["publish_date"], errors="coerce")
    df = df.dropna(subset=["title"])
    _report("SegmentFault", before, len(df))
    df.to_csv(DATA_PROCESSED / "segmentfault.csv", index=False, encoding="utf-8-sig")
    return df


def clean_ofweek() -> pd.DataFrame | None:
    """行业报告/资讯：按 URL 去重，保留标题、日期与摘要。"""
    df = _load("ofweek")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["url"]).copy()
    df = df.dropna(subset=["title"])
    _report("OFweek 行业资讯", before, len(df))
    df.to_csv(DATA_PROCESSED / "reports.csv", index=False, encoding="utf-8-sig")
    return df


def clean_espressif() -> pd.DataFrame | None:
    """官方技术资料：按型号去重。"""
    df = _load("espressif")
    if df is None:
        return None
    before = len(df)
    df = df.drop_duplicates(subset=["family"]).copy()
    _report("乐鑫官方芯片", before, len(df))
    df.to_csv(DATA_PROCESSED / "espressif.csv", index=False, encoding="utf-8-sig")
    return df


def run_all() -> None:
    clean_components()
    clean_community()
    clean_github()
    clean_ecommerce()
    clean_suning()
    clean_segmentfault()
    clean_ofweek()
    clean_espressif()
