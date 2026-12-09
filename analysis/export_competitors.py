"""把各源数据映射为课程要求的 9 字段竞品表（competitors_raw.csv）。

字段来源：
- 型号/主控芯片/多模态功能/尺寸/重量：从标题与规格文本正则抽取
- 售价：京东/苏宁/立创价格；销量：评价数（代理口径）
- 评分、差评痛点：依赖京东评论接口，未拿到时留空并在填充率中体现
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd

PROCESSED = Path(__file__).resolve().parents[1] / "data" / "processed"
OUT = PROCESSED / "competitors_raw.csv"

FIELDS = ["型号", "主控芯片", "多模态功能", "尺寸", "重量", "售价", "销量", "评分", "差评痛点"]
EXTRA = ["数据来源", "库存", "交期(天)"]

CHIP = re.compile(r"ESP32-(?:S3|S2|C6|C3|C2|H2|P4|E22)|ESP32|ESP8266", re.I)
MODAL = {
    "语音交互": r"语音|麦克风|麦克|AI语音|小智",
    "图像采集": r"摄像|图像|OV2640|OV5640|摄像头",
    "环境传感": r"温湿度|传感器|气压|光照|人体感应",
    "屏幕显示": r"OLED|屏幕|显示|LCD|TFT",
    "无线连接": r"WiFi|Wi-Fi|蓝牙|BLE|LoRa|Zigbee",
}
SIZE = re.compile(r"(\d{1,3}(?:\.\d+)?)\s*[*×x]\s*(\d{1,3}(?:\.\d+)?)\s*(mm|cm)", re.I)
WEIGHT = re.compile(r"(?<![\d.])(\d{1,4}(?:\.\d+)?)\s*(kg|g)\b", re.I)


def _chip(text: str) -> str:
    m = CHIP.search(str(text))
    return m.group(0).upper() if m else ""


def _modal(text: str) -> str:
    text = str(text)
    return "、".join(tag for tag, pat in MODAL.items() if re.search(pat, text, re.I))


def _size(text: str) -> str:
    m = SIZE.search(str(text))
    return f"{m.group(1)}×{m.group(2)}{m.group(3)}" if m else ""


def _weight(text: str) -> str:
    m = WEIGHT.search(str(text))
    return f"{m.group(1)}{m.group(2)}" if m else ""


def _load(name: str) -> pd.DataFrame | None:
    path = PROCESSED / f"{name}.csv"
    if not path.exists():
        return None
    return pd.read_csv(path)


def build() -> pd.DataFrame:
    rows: list[dict] = []

    comp = _load("components")
    if comp is not None:
        for _, r in comp.iterrows():
            rows.append({
                "型号": str(r.get("model", "")),
                "主控芯片": _chip(r.get("model", "")),
                "多模态功能": "",
                "尺寸": "",
                "重量": "",
                "售价": r.get("price"),
                "销量": None,
                "评分": "",
                "差评痛点": "",
                "数据来源": f"立创/{r.get('provider', '')}",
                "库存": r.get("stock"),
                "交期(天)": r.get("delivery_days"),
            })

    for name, label in (("jd", "京东"), ("suning", "苏宁")):
        df = _load(name)
        if df is None:
            continue
        for _, r in df.iterrows():
            spec = str(r.get("spec_text", ""))
            rows.append({
                "型号": str(r.get("title", ""))[:80],
                "主控芯片": _chip(r.get("title", "")),
                "多模态功能": _modal(str(r.get("title", "")) + spec),
                "尺寸": _size(spec),
                "重量": _weight(spec),
                "售价": r.get("price"),
                "销量": r.get("comments"),
                "评分": r.get("score", ""),
                "差评痛点": "",
                "数据来源": label,
                "库存": None,
                "交期(天)": None,
            })

    df = pd.DataFrame(rows, columns=FIELDS + EXTRA)
    df = df[df["型号"].astype(str).str.strip() != ""]
    df = df.drop_duplicates(subset=["型号", "售价", "数据来源"])
    return df


def main() -> None:
    df = build()
    df.to_csv(OUT, index=False, encoding="utf-8-sig")
    print(f"导出 {len(df)} 行 -> {OUT.name}\n")
    print(f"{'字段':<10}{'非空':>6}{'填充率':>9}")
    for col in FIELDS + EXTRA:
        filled = df[col].notna() & (df[col].astype(str).str.strip() != "")
        print(f"{col:<10}{filled.sum():>6}{filled.mean():>9.0%}")


if __name__ == "__main__":
    main()
