"""行业报告/资讯源：OFweek 物联网频道列表页（免登录，requests + BeautifulSoup）。

实测：频道首页 200、约 124KB，文章链接形如 /2025-12/ART-132202-8120-30676876.html，
可用关键词（ESP32/AIoT/边缘计算/物联网）在标题层过滤，命中条目再取详情页摘要。
"""
from __future__ import annotations

import re
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from common import clean_text, get_html, log

LIST = "https://iot.ofweek.com/"
ART_RE = re.compile(r"/(\d{4}-\d{2})/ART-\d+-\d+-\d+\.html")


def _items(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    seen: dict[str, dict] = {}
    for a in soup.select("a[href*='ART-']"):
        href = urljoin(LIST, a["href"])
        title = clean_text(a.get_text(" ", strip=True))
        if len(title) < 8 or href in seen:
            continue
        date = ART_RE.search(href)
        seen[href] = {
            "source": "ofweek",
            "title": title,
            "url": href,
            "publish_date": f"{date.group(1)}" if date else "",
            "summary": "",
            "org": "OFweek 物联网",
        }
    return list(seen.values())


def crawl(keywords: list[str], pages: int = 1, detail_limit: int = 8) -> list[dict]:
    rows = _items(get_html(LIST))
    log.info("OFweek 列表 -> %s 条候选", len(rows))
    hits = [r for r in rows if any(k.lower() in r["title"].lower() for k in keywords)]
    log.info("OFweek 标题命中 %s 条", len(hits))
    for row in hits[:detail_limit]:
        try:
            soup = BeautifulSoup(get_html(row["url"]), "html.parser")
            desc = soup.select_one("meta[name='description']")
            row["summary"] = clean_text(desc["content"])[:200] if desc and desc.get("content") else ""
        except Exception as exc:  # noqa: BLE001 - 单条详情失败不影响整体
            log.warning("OFweek 详情失败 %s -> %s", row["url"], exc)
    return hits
