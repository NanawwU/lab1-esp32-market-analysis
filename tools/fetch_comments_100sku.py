"""天猫评论试抓：单 SKU，验证能稳定拿到 10 条"有内容"的评论。

拟人化：先进详情页 → 随机滚动 2 次 → 停 3~6 秒 → 再调评论接口；
翻页间隔 3~6 秒；单次运行只处理 1 个 SKU。
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
STATE = ROOT / "data" / ".tmall_state_a.json"
OUT_DIR = ROOT / "data_100sku" / "raw"
RATE_API = "https://rate.tmall.com/list_detail_rate.htm"
JSONP_RE = re.compile(r"^\s*\w+\((.*)\)\s*;?\s*$", re.S)

BAD_WORDS = ("差", "失望", "退货", "坏了", "故障", "垃圾", "后悔", "一般", "卡顿",
             "发热", "烫", "断连", "不稳定", "噪音", "不灵敏", "做工", "品控")
DEFAULT_TPL = ("此用户未填写评价", "评价方未及时做出评价", "系统默认好评", "默认好评")


def valuable(text: str) -> bool:
    t = (text or "").strip()
    if len(t) < 10:
        return False
    if any(k in t for k in DEFAULT_TPL):
        return False
    return True


def score(text: str) -> float:
    s = 0.0
    n = len(text)
    s += 2 if n >= 30 else (1 if n >= 15 else 0)
    s += 2 * sum(1 for k in BAD_WORDS if k in text)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sku", default="724748055478")
    args = ap.parse_args()

    with sync_playwright() as pw:
        b = pw.chromium.launch(channel="chrome", headless=False,
                               ignore_default_args=["--enable-automation"],
                               args=["--disable-blink-features=AutomationControlled"])
        ctx = b.new_context(storage_state=str(STATE), locale="zh-CN",
                            viewport={"width": 1440, "height": 1000})
        ctx.add_init_script("Object.defineProperty(navigator,'webdriver',{get:()=>undefined});")
        page = ctx.new_page()

        url = f"https://detail.tmall.com/item.htm?id={args.sku}"
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(random.randint(2500, 4500))
        for _ in range(2):
            page.mouse.wheel(0, random.randint(700, 1300))
            page.wait_for_timeout(random.randint(1800, 3200))
        html = page.content()
        title = page.title()
        m = (re.search(r'"sellerId"\s*:\s*"?(\d+)', html)
             or re.search(r'"shopId"\s*:\s*"?(\d+)', html))
        seller = m.group(1) if m else ""
        if not seller:
            # 新版详情页不内嵌 sellerId，改从店铺链接 shop{id}.taobao.com 提取
            hrefs = page.eval_on_selector_all(
                "a[href*='shop']", "els=>els.map(e=>e.href)")
            mm = next((re.search(r"shop(\d{6,})\.", h) for h in hrefs
                       if re.search(r"shop(\d{6,})\.", h)), None)
            seller = mm.group(1) if mm else ""
        print("标题:", title[:50], "| sellerId:", seller or "未取到")

        rows = []
        for pno in range(1, 5):
            time.sleep(random.uniform(3, 6))
            u = (f"{RATE_API}?itemId={args.sku}&sellerId={seller}&order=3"
                 f"&currentPage={pno}&append=0&content=1")
            r = ctx.request.get(u, headers={"Referer": url}, timeout=20000)
            if r.status != 200:
                print("接口状态", r.status, "停止")
                break
            mt = JSONP_RE.match(r.text())
            if not mt:
                print("第", pno, "页非 JSONP，停止")
                break
            lst = (json.loads(mt.group(1)).get("rateDetail") or {}).get("rateList") or []
            print(f"第{pno}页 {len(lst)} 条")
            if not lst:
                break
            for it in lst:
                txt = (it.get("rateContent") or "").replace("\n", " ").strip()
                if valuable(txt):
                    rows.append({"sku": args.sku, "商品标题": title[:80],
                                 "评论时间": (it.get("rateDate") or "")[:10],
                                 "评分": it.get("rate") or "",
                                 "评论内容": txt, "购买规格": it.get("auctionSku") or ""})
            if len({r["评论内容"] for r in rows}) >= 10:
                break
        b.close()

    # 去重 + 打分排序 + 取 10
    uniq = {}
    for r in rows:
        uniq.setdefault(r["评论内容"], r)
    picked = sorted(uniq.values(), key=lambda r: score(r["评论内容"]), reverse=True)[:10]

    if not picked:
        print("❌ 未取到有价值评论（sellerId 或接口异常）")
        return

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"tmall_comments_试抓_{args.sku}.csv"
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for r in picked:
        r["采集时间"] = ts
        r["来源"] = "rate.tmall.com 评论接口（登录态）"
    with out.open("w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=list(picked[0].keys()))
        w.writeheader()
        w.writerows(picked)
    print(f"\n✅ {out}  {len(picked)} 条")
    for r in picked[:5]:
        print(f"  [{r['评分']}] {r['评论内容'][:60]}")


if __name__ == "__main__":
    main()
