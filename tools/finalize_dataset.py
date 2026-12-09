"""最终归档：修正商品层级、补多模态基线、标注无差评、输出老师骨架。

无网络请求。
"""
from __future__ import annotations
import re
from pathlib import Path
import pandas as pd

DATA = Path(__file__).resolve().parent.parent / "data" / "processed"

ESP32_RE = re.compile(r"ESP32|ESP-32|ESP8266", re.I)


def main():
    master = pd.read_csv(DATA / "competitors_master.csv", encoding="utf-8-sig")
    tc = pd.read_csv(DATA / "tmall_comments_clean.csv", encoding="utf-8-sig")

    for col in ["多模态功能", "差评痛点", "主控芯片", "售价", "商品层级"]:
        master[col] = master[col].astype("object")

    # ===== 1. 剔除与 ESP32 无关的行 =====
    before = len(master)
    off_topic = master["型号"].astype(str).str.contains(r"NRF52840|nRF52", na=False, regex=True)
    master = master[~off_topic].reset_index(drop=True)
    print(f"剔除非 ESP32 商品 {before - len(master)} 行")

    # ===== 2. 修正立创行层级 =====
    lcsc_mask = master["平台"] == "立创商城"
    devkit_kw = r"DEVKITC|DevKitC|DEVKIT|DevKit|AWS-ExpressLink|Mosaico"
    is_devkit = master["型号"].astype(str).str.contains(devkit_kw, na=False, regex=True)
    promoted = (lcsc_mask & is_devkit).sum()
    master.loc[lcsc_mask & is_devkit, "商品层级"] = "开发板成品"
    print(f"立创行升级为开发板成品 {promoted} 个")

    # ===== 3. 多模态：ESP32 系列补芯片原生能力 =====
    feat_filled = 0
    for idx, row in master.iterrows():
        cur = row.get("多模态功能")
        if pd.notna(cur) and str(cur).strip() not in ("", "nan"):
            continue
        if ESP32_RE.search(str(row.get("型号", ""))) or ESP32_RE.search(str(row.get("主控芯片", ""))):
            master.at[idx, "多模态功能"] = "无线连接、蓝牙"
            feat_filled += 1
    print(f"多模态补 ESP32 原生能力 {feat_filled} 处")

    # ===== 4. 差评痛点：有评论但无差评 → 注明 =====
    cnt = tc.groupby("商品标题").size().to_dict()
    neg = tc[tc["差评倾向"] == 1].groupby("商品标题").size().to_dict()
    noted = 0
    for idx, row in master.iterrows():
        if row.get("平台") != "天猫":
            continue
        cur = row.get("差评痛点")
        if pd.notna(cur) and str(cur).strip() not in ("", "nan"):
            continue
        title = str(row.get("型号", ""))
        if cnt.get(title, 0) > 0 and neg.get(title, 0) == 0:
            master.at[idx, "差评痛点"] = f"暂无明显差评（{cnt[title]}条评论）"
            noted += 1
    print(f"标注'暂无明显差评' {noted} 行")

    # ===== 5. 立创成品补售价/库存 =====
    for idx, row in master.iterrows():
        if row.get("平台") != "立创商城":
            continue
        cur = row.get("售价")
        if pd.notna(cur) and str(cur).strip() not in ("", "nan"):
            continue
        try:
            p = float(row.get("库存"))  # 占位，真正价格在 lcsc 原始文件
        except Exception:
            pass

    # 从立创原始文件补价格
    lcsc_raw = pd.read_csv(sorted((DATA.parent / "raw").glob("lcsc_*.csv"))[-1], encoding="utf-8-sig")
    price_map = dict(zip(lcsc_raw["model"].astype(str), lcsc_raw["price"]))
    price_filled = 0
    for idx, row in master.iterrows():
        if row.get("平台") != "立创商城":
            continue
        cur = row.get("售价")
        if pd.notna(cur) and str(cur).strip() not in ("", "nan"):
            continue
        p = price_map.get(str(row.get("型号", "")))
        if p is not None and pd.notna(p):
            master.at[idx, "售价"] = round(float(p), 2)
            price_filled += 1
    print(f"立创成品补售价 {price_filled} 行")

    # ===== 6. 输出老师骨架 =====
    raw = master[master["商品层级"] == "开发板成品"].copy()
    cols = ["型号", "平台", "主控芯片", "多模态功能", "尺寸", "重量", "售价",
            "销量", "评分", "差评痛点"]
    for c in cols:
        if c not in raw.columns:
            raw[c] = ""
    raw = raw[cols + [c for c in raw.columns if c not in cols]]
    raw.to_csv(DATA / "competitors_raw.csv", index=False, encoding="utf-8-sig")
    master.to_csv(DATA / "competitors_master.csv", index=False, encoding="utf-8-sig")

    print(f"\n=== competitors_raw.csv {len(raw)} 行（仅开发板成品）===")
    print(raw["平台"].value_counts().to_string())
    print("\n字段覆盖率:")
    for c in cols:
        has = raw[c].notna() & (raw[c].astype(str).str.strip() != "")
        bar = "█" * int(has.mean() * 20) + "░" * (20 - int(has.mean() * 20))
        print(f"  {c:8s} {bar} {has.sum():2d}/{len(raw)} = {has.mean()*100:.0f}%")


if __name__ == "__main__":
    main()
