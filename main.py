"""ESP32 市场调研：抓取 -> 清洗 -> 三维度分析的统一入口。

用法：
    python main.py crawl --sources lcsc,community,github --keywords ESP32 --pages 1
    python main.py crawl --sources all --with-rivals        # 含竞品系列
    python main.py login-jd                                  # 京东扫码登录（电商源）
    python main.py crawl --sources jd --keywords ESP32开发板
    python main.py jd-comments --limit 20                 # 京东评分/评价（含差评痛点）
    python main.py clean
    python main.py analyze
    python main.py all
"""
from __future__ import annotations

import argparse
import csv
import re

from analysis import analyze, clean
from common import DATA_PROCESSED, log, save_raw
from spiders import community, espressif, github, jd, lcsc, ofweek, segmentfault, suning

ESP32_SERIES = ["ESP32", "ESP32-S3", "ESP32-C3", "ESP32-C6"]
RIVALS = ["ESP8266", "RP2040", "STM32WBA", "nRF52840"]

COMPETITORS = DATA_PROCESSED / "competitors_raw.csv"
JD_SKU_RE = re.compile(r"item\.jd\.com/(\d+)\.html")


def _keywords(args) -> list[str]:
    if args.keywords:
        return [k.strip() for k in args.keywords.split(",") if k.strip()]
    return ESP32_SERIES + (RIVALS if args.with_rivals else [])


def cmd_crawl(args) -> None:
    sources = (
        ["lcsc", "community", "github", "suning"]
        if args.sources == "all"
        else [s.strip() for s in args.sources.split(",")]
    )
    keywords = _keywords(args)
    log.info("开始抓取 sources=%s keywords=%s pages=%s", sources, keywords, args.pages)

    if "lcsc" in sources:
        save_raw(lcsc.crawl(keywords, pages=args.pages), "lcsc")
    if "community" in sources:
        save_raw(community.crawl(keywords, pages=args.pages), "community")
    if "github" in sources:
        save_raw(github.crawl(keywords), "github")
    if "jd" in sources:
        try:
            save_raw(jd.crawl(keywords, pages=args.pages), "jd")
        except jd.NotLoggedIn as exc:
            log.error("%s", exc)
    if "suning" in sources:
        save_raw(suning.crawl(keywords, pages=args.pages), "suning")
    if "segmentfault" in sources:
        save_raw(segmentfault.crawl(keywords, pages=args.pages), "segmentfault")
    if "ofweek" in sources:
        save_raw(ofweek.crawl(keywords), "ofweek")
    if "espressif" in sources:
        save_raw(espressif.crawl(limit=12), "espressif")


def cmd_all(args) -> None:
    cmd_crawl(args)
    clean.run_all()
    analyze.run_all()


def _jd_skus(limit: int) -> list[str]:
    """从竞品表的「来源链接」列提取 item.jd.com 的 sku，去重后取前 limit 条。"""
    if not COMPETITORS.exists():
        return []
    skus: list[str] = []
    with COMPETITORS.open(newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            matched = JD_SKU_RE.search(row.get("来源链接") or "")
            if not matched:
                continue
            sku = matched.group(1)
            if sku in skus:
                continue
            skus.append(sku)
            if len(skus) >= limit:
                break
    return skus


def cmd_jd_comments(args) -> None:
    skus = _jd_skus(args.limit)
    if not skus:
        log.info("未在 %s 的「来源链接」列找到 item.jd.com 链接，跳过", COMPETITORS)
        return
    log.info("京东评论待抓取 sku %s 个：%s", len(skus), skus)
    rows = jd.crawl_comments(skus)
    path = jd.save_comments(rows)
    print(f"京东评论 {len(rows)} 条" + (f" -> {path}" if path else ""))


def main() -> None:
    parser = argparse.ArgumentParser(description="ESP32 市场调研数据流水线")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_crawl = sub.add_parser("crawl", help="抓取原始数据")
    p_crawl.add_argument("--sources", default="all", help="lcsc,community,github,jd 或 all")
    p_crawl.add_argument("--keywords", default="", help="逗号分隔，默认 ESP32 系列")
    p_crawl.add_argument("--with-rivals", action="store_true", help="追加竞品关键词")
    p_crawl.add_argument("--pages", type=int, default=1, help="每个关键词翻页数，默认 1（小批量试抓）")
    p_crawl.set_defaults(func=cmd_crawl)

    sub.add_parser("login-jd", help="打开浏览器扫码登录京东").set_defaults(
        func=lambda _: jd.login()
    )
    sub.add_parser("clean", help="pandas 清洗与标准化").set_defaults(func=lambda _: clean.run_all())
    sub.add_parser("analyze", help="三维度分析并出图").set_defaults(func=lambda _: analyze.run_all())

    p_jdc = sub.add_parser("jd-comments", help="抓取京东评分与评价（含差评痛点）")
    p_jdc.add_argument("--limit", type=int, default=20, help="最多抓取的 sku 数，默认 20")
    p_jdc.set_defaults(func=cmd_jd_comments)

    p_all = sub.add_parser("all", help="抓取 + 清洗 + 分析")
    p_all.add_argument("--sources", default="all")
    p_all.add_argument("--keywords", default="")
    p_all.add_argument("--with-rivals", action="store_true")
    p_all.add_argument("--pages", type=int, default=1)
    p_all.set_defaults(func=cmd_all)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
