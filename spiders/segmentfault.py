"""技术社区补充源：SegmentFault 搜索页（免登录，服务端渲染，requests + BeautifulSoup）。

实测：/search?q=ESP32 返回 200，约 301 条结果，单页 10 条，
字段含标题、链接、摘要、发布日期、点赞数。作为 CSDN 之外的第二社区源。
"""
from __future__ import annotations

import re

from bs4 import BeautifulSoup

from common import clean_text, get_html, log

SEARCH = "https://segmentfault.com/search"
DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def crawl(keywords: list[str], pages: int = 1) -> list[dict]:
    rows: list[dict] = []
    for keyword in keywords:
        for page_no in range(1, pages + 1):
            soup = BeautifulSoup(get_html(SEARCH, params={"q": keyword, "page": page_no}), "html.parser")
            items = soup.select("li.list-group-item")
            for item in items:
                link = item.select_one("a[href]")
                title_el = item.select_one("h5")
                if not link or not title_el:
                    continue
                href = link["href"]
                url = href if href.startswith("http") else "https://segmentfault.com" + href
                excerpt_el = item.select_one("div.text-truncate-1")
                text = clean_text(item.get_text(" ", strip=True))
                date = DATE_RE.search(text)
                like_el = item.select_one(".like span")
                rows.append({
                    "source": "segmentfault",
                    "keyword": keyword,
                    "title": clean_text(title_el.get_text(" ", strip=True)),
                    "url": url,
                    "excerpt": clean_text(excerpt_el.get_text(" ", strip=True)) if excerpt_el else "",
                    "publish_date": date.group(0) if date else "",
                    "likes": int(like_el.get_text(strip=True)) if like_el and like_el.get_text(strip=True).isdigit() else 0,
                })
            log.info("SegmentFault %s 第%s页 -> %s 条", keyword, page_no, len(items))
            if not items:
                break
    return rows
