"""官方技术资料源：乐鑫官网 SoC 产品页（Playwright 渲染，免登录）。

用途：4.1.3 技术维度 —— 芯片系列（ESP32-S/P/C/H）、迭代版本与官方定位，
与立创商城的型号/价格/库存互为印证。
"""
from __future__ import annotations

import re

from playwright.sync_api import sync_playwright

from common import UA, clean_text, log

SOCS = "https://www.espressif.com/zh-hans/products/socs"


def crawl(limit: int = 12) -> list[dict]:
    rows: list[dict] = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        ctx = browser.new_context(locale="zh-CN", user_agent=UA, viewport={"width": 1440, "height": 900})
        page = ctx.new_page()
        page.goto(SOCS, wait_until="domcontentloaded", timeout=45000)
        page.wait_for_timeout(2500)
        links = page.eval_on_selector_all(
            "a[href*='/products/socs/']",
            """els => els.map(e => ({text: (e.innerText||'').replace(/\\s+/g,' ').trim(), href: e.href}))
                        .filter(x => x.text && /ESP32/.test(x.text))""",
        )
        seen = set()
        for item in links:
            if item["href"] in seen or "建议" in item["text"]:
                continue
            seen.add(item["href"])
            if len(rows) >= limit:
                break
            page.goto(item["href"], wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1200)
            text = clean_text(page.inner_text("body"))[:1200]
            slug = item["href"].rstrip("/").split("/")[-1]
            series = re.search(r"esp32-[a-z]\d*", slug) or re.search(r"ESP32-[A-Z]\d*", text)
            rows.append({
                "source": "espressif",
                "family": series.group(0).upper() if series else "ESP32",
                "model": clean_text(item["text"])[:60],
                "url": item["href"],
                "spec_text": text,
            })
            log.info("乐鑫 %s", rows[-1]["model"][:30])
        ctx.close()
        browser.close()
    return rows
