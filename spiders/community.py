"""技术社区爬虫：CSDN 搜索接口，用于 4.1.2 开发者关注度与 4.1.3 技术活跃度。"""
from __future__ import annotations

from datetime import datetime

from common import clean_text, get_json, log

API = "https://so.csdn.net/api/v3/search"


def _int(value) -> int | None:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _date(ms) -> str:
    try:
        return datetime.fromtimestamp(int(ms) / 1000).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OSError):
        return ""


def crawl(keywords: list[str], pages: int = 1) -> list[dict]:
    rows: list[dict] = []
    for keyword in keywords:
        for page in range(1, pages + 1):
            data = get_json(API, {"q": keyword, "t": "blog", "p": page})
            items = data.get("result_vos") or []
            for item in items:
                url = (item.get("url") or "").split("?")[0]
                rows.append(
                    {
                        "keyword": keyword,
                        "title": clean_text(item.get("title") or ""),
                        "url": url,
                        "author": item.get("nickname") or "",
                        "views": _int(item.get("view_num") or item.get("view")),
                        "likes": _int(item.get("diggcount") or item.get("digg")),
                        "collections": _int(item.get("collections")),
                        "publish_date": _date(item.get("create_time")),
                        "description": clean_text(item.get("description") or ""),
                    }
                )
            log.info("CSDN %s 第%s页 -> %s 条（合计 %s）", keyword, page, len(items), data.get("total"))
            if page >= (data.get("total_page") or 1):
                break
    return rows
