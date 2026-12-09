"""合成跨源竞品主表 competitors_master.csv。

三件事：
  1. 把立创 / 苏宁 / 人工样本的 465 行与天猫商品级记录合并成一张表；
  2. 派生「迭代版本」（芯片代际）与「量产方案」（供应形态）；
  3. 用天猫评论反填「差评痛点」（负向词 Top3）。

尺寸 / 重量依赖电商详情页参数表，抓取被平台临时降级时为空白，
字段字典里标注为「待补（详情页参数表）」。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
PROC = ROOT / "data" / "processed"
RAW = ROOT / "data" / "raw"

# 芯片代际：按发布顺序归类，越靠后性能/能效越新
GENERATION = [
    (r"ESP8266", "前代（ESP8266）"),
    (r"ESP32[-\s]?P4", "第4代（P4 高性能）"),
    (r"ESP32[-\s]?C6", "第4代（C6 WiFi6）"),
    (r"ESP32[-\s]?H2", "第4代（H2 Thread）"),
    (r"ESP32[-\s]?S3", "第3代（S3 AI 加速）"),
    (r"ESP32[-\s]?C3", "第3代（C3 RISC-V 低成本）"),
    (r"ESP32[-\s]?C2", "第3代（C2 超低成本）"),
    (r"ESP32[-\s]?S2", "第2代（S2 USB OTG）"),
    (r"ESP32", "第1代（原版）"),
    (r"STM32WBA", "竞品：ST WBA 无线系列"),
    (r"STM32", "竞品：ST STM32 系列"),
    (r"NRF52", "竞品：Nordic nRF52"),
    (r"RP2040", "竞品：树莓派 RP2040"),
]

MODULE_RE = re.compile(r"(WROOM|WROVER|MINI|PICO|SOLO)", re.I)
NEG_WORDS = ["问题", "差", "坏", "失望", "退货", "退款", "发烫", "贵", "慢", "卡", "断", "松动", "瑕疵", "烧", "一般", "偏差"]
WHITELIST = ["差不多", "发烧友", "不错", "不差", "不贵", "不卡", "不慢", "没问题", "不假", "烧录", "烧写"]


def generation(text: str) -> str:
    for pat, label in GENERATION:
        if re.search(pat, str(text), re.I):
            return label
    return "未知"


def mass_production(row: pd.Series) -> str:
    """按供应形态判定量产方案：模组集成 / 芯片直采 / 整板方案。"""
    model = str(row.get("型号", ""))
    src = str(row.get("数据来源", ""))
    if "天猫" in src or "苏宁" in src:
        return "整板方案（开发板贴片）"
    if MODULE_RE.search(model):
        return f"模组集成（{MODULE_RE.search(model).group(1).upper()}）"
    days = str(row.get("交期(天)", "") or "")
    if re.search(r"\d", days):
        return f"芯片直采（交期 {days}）"
    return "芯片直采"


def pain_points(df: pd.DataFrame) -> dict[str, str]:
    """每个 sku 的差评痛点：命中负向词的评论里取词频 Top3。"""
    out: dict[str, str] = {}
    for sku, g in df.groupby("sku"):
        counter: dict[str, int] = {}
        for text in g.loc[g["差评倾向"] == 1, "评论内容"].astype(str):
            cleaned = text
            for w in WHITELIST:
                cleaned = cleaned.replace(w, "")
            for w in NEG_WORDS:
                if w in cleaned:
                    counter[w] = counter.get(w, 0) + 1
        top = sorted(counter.items(), key=lambda x: -x[1])[:3]
        out[str(sku)] = "、".join(f"{w}({c})" for w, c in top)
    return out


def main() -> None:
    base = pd.read_csv(PROC / "competitors_raw.csv")
    base["平台"] = base["数据来源"].map(
        lambda s: "立创商城" if "立创" in str(s) else ("苏宁" if "苏宁" in str(s) else "人工样本")
    )

    # 天猫商品级：16 个商品，销量用评价数、评分用好评率
    files = sorted(RAW.glob("tmall_preview16_*.csv"))
    tmall = pd.DataFrame()
    if files:
        t = pd.read_csv(files[-1], encoding="utf-8-sig")
        t = t.drop_duplicates("sku")
        clean = pd.read_csv(PROC / "tmall_comments_clean.csv")
        pains = pain_points(clean)
        tmall = pd.DataFrame(
            {
                "型号": t["商品标题"].astype(str).str.slice(0, 60),
                "主控芯片": t["商品标题"].astype(str).str.extract(
                    r"(ESP32[-\s]?(?:S3|S2|C3|C6|C2|H2|P4)|ESP8266)", expand=False
                ).str.upper().fillna(""),
                "多模态功能": "",
                "尺寸": "",
                "重量": "",
                "售价": "",
                "销量": t["总评价数"].astype(str),
                "评分": t["好评率"].astype(str),
                "差评痛点": t["sku"].astype(str).map(pains).fillna(""),
                "数据来源": "天猫",
                "库存": "",
                "交期(天)": "",
                "来源链接": "https://detail.tmall.com/item.htm?id=" + t["sku"].astype(str),
                "平台": "天猫",
                "sku": t["sku"].astype(str),
            }
        )

    master = pd.concat([base, tmall], ignore_index=True)
    master["迭代版本"] = master["型号"].map(generation)
    master["量产方案"] = master.apply(mass_production, axis=1)
    # 产品级去重：同一型号同一平台只留一行，立创多供应商取最低价
    master["_price"] = pd.to_numeric(
        master["售价"].astype(str).str.extract(r"(\d+(?:\.\d+)?)")[0], errors="coerce"
    )
    master = (
        master.sort_values("_price", na_position="last")
        .drop_duplicates(subset=["型号", "平台"], keep="first")
        .drop(columns="_price")
    )

    cols = ["型号", "平台", "主控芯片", "迭代版本", "多模态功能", "尺寸", "重量",
            "售价", "销量", "评分", "差评痛点", "量产方案", "数据来源", "库存", "交期(天)", "来源链接"]
    master = master[[c for c in cols if c in master.columns]]
    master["售价"] = pd.to_numeric(master["售价"], errors="coerce").round(2)
    master.to_csv(PROC / "competitors_master.csv", index=False, encoding="utf-8-sig")

    n = len(master)
    print(f"主表 {n} 行，{master['平台'].value_counts().to_dict()}")
    for c in ["主控芯片", "迭代版本", "多模态功能", "尺寸", "重量", "售价", "销量", "评分", "差评痛点", "量产方案"]:
        filled = master[c].notna() & (master[c].astype(str).str.strip() != "") & (master[c].astype(str) != "未标注")
        print(f"  {c:6s} {int(filled.sum()):4d}/{n} ({filled.mean():.0%})")


if __name__ == "__main__":
    main()
