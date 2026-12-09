"""电商平台备选源：苏宁易购搜索页（免登录，requests + BeautifulSoup）。

实测结论：
- 标题、商品链接、SKU、评价数、店铺名在静态 HTML 中可得；
- 价格由 JS 异步填充，静态页为空（pas.suning.com 接口需签名，未采用）；
- 现货以图书与开发套件为主，电子产品 SKU 较薄，仅作京东的补充源。
"""
from __future__ import annotations

import re
from urllib.parse import quote

from bs4 import BeautifulSoup

from common import clean_text, get_html, log

SEARCH = "https://search.suning.com/{keyword}/"
REVIEW_RE = re.compile(r"(\d+)\s*评价")
SHOP_RE = re.compile(r"(?:自营|([\u4e00-\u9fa5A-Za-z0-9]{2,20}(?:专营店|旗舰店|专营|店)))")


def _parse(box, keyword: str) -> dict:
    text = clean_text(box.get_text(" ", strip=True))
    link = box.select_one(".title-selling-point a")
    sku_input = box.select_one("input.hidenInfo")
    sku = ""
    if sku_input and sku_input.get("datapro"):
        digits = re.findall(r"\d{6,}", sku_input["datapro"])
        sku = digits[0] if digits else ""
    review = REVIEW_RE.search(text)
    shop = SHOP_RE.search(text)
    title = clean_text((link.get("title") if link else "") or (link.get_text(" ", strip=True) if link else ""))
    title = re.sub(r"^(店|自营)\s*|新商品上架$", "", title).strip()
    return {
        "source": "suning",
        "keyword": keyword,
        "sku": sku,
        "title": title,
        "url": ("https:" + link["href"]) if link and link.get("href", "").startswith("//") else (
            link.get("href", "") if link else ""
        ),
        "price": None,  # 静态页不返回价格
        "comments": int(review.group(1)) if review else 0,
        "shop": shop.group(1) if shop and shop.group(1) else ("苏宁自营" if "自营" in text else ""),
        "spec_text": text[:200],
    }


def crawl(keywords: list[str], pages: int = 1) -> list[dict]:
    rows: list[dict] = []
    for keyword in keywords:
        for page_no in range(1, pages + 1):
            suffix = "" if page_no == 1 else f"{page_no}/"
            url = SEARCH.format(keyword=quote(keyword)) + suffix
            soup = BeautifulSoup(get_html(url), "html.parser")
            boxes = soup.select(".product-box")
            for box in boxes:
                row = _parse(box, keyword)
                if row["title"]:
                    rows.append(row)
            log.info("苏宁 %s 第%s页 -> %s 条", keyword, page_no, len(boxes))
            if not boxes:
                break
    return rows
