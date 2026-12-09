"""GitHub 生态爬虫：仓库热度与活跃度，作为 4.1.3 技术生态参数来源。

未认证调用限制为 10 次/分钟，可通过环境变量 GITHUB_TOKEN 提升配额。
"""
from __future__ import annotations

import os

from common import get_json, log

API = "https://api.github.com/search/repositories"


def crawl(keywords: list[str], per_page: int = 30) -> list[dict]:
    rows: list[dict] = []
    headers_token = os.getenv("GITHUB_TOKEN")
    for keyword in keywords:
        data = get_json(
            API,
            {
                "q": f"{keyword} in:name,description",
                "sort": "stars",
                "order": "desc",
                "per_page": per_page,
            },
        )
        for repo in data.get("items") or []:
            rows.append(
                {
                    "keyword": keyword,
                    "repo": repo.get("full_name"),
                    "url": repo.get("html_url"),
                    "stars": repo.get("stargazers_count"),
                    "forks": repo.get("forks_count"),
                    "open_issues": repo.get("open_issues_count"),
                    "language": repo.get("language") or "",
                    "created_at": (repo.get("created_at") or "")[:10],
                    "pushed_at": (repo.get("pushed_at") or "")[:10],
                    "description": (repo.get("description") or "")[:200],
                }
            )
        log.info("GitHub %s -> %s 条（命中 %s）", keyword, len(data.get("items") or []), data.get("total_count"))
    if not headers_token:
        log.info("提示：未设置 GITHUB_TOKEN，使用未认证配额（搜索接口 10 次/分钟）")
    return rows
