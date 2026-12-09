"""元器件平台爬虫：立创商城海外聚合接口（DigiKey/Mouser/TME 等分销商数据）。

对应实验 4.1.1 竞品价格与 4.1.3 技术与元器件两个维度：
型号、厂商、封装、库存、起订量、阶梯价、交期均为结构化字段。
"""
from __future__ import annotations

from common import clean_text, get_json, log

API = "https://overseas.szlcsc.com/overseas/search/{provider}"
PROVIDERS = ["digikey", "mouser", "tme", "chip1stop", "arrow"]


def _first_price(product: dict) -> tuple[float | None, float | None]:
    tiers = product.get("tieredPrices") or []
    prices = [float(t["price"]) for t in tiers if isinstance(t.get("price"), (int, float))]
    if not prices:
        return None, None
    return prices[0], prices[-1]


def _to_row(product: dict, keyword: str, provider: str) -> dict:
    price_min, price_max = _first_price(product)
    return {
        "keyword": keyword,
        "provider": provider,
        "model": clean_text(product.get("productCodeManufacturer") or ""),
        "brand": clean_text(product.get("productGradePlateName") or ""),
        "package": clean_text(product.get("encapsulationModel") or ""),
        "stock": product.get("stockNumber"),
        "min_buy": product.get("minBuyNumber"),
        "unit": product.get("unit"),
        "price": price_min,
        "price_max_tier": price_max,
        "currency": "CNY",
        "delivery_days": product.get("deliveryTimeWayDays") or "",
        "supplier_code": clean_text(product.get("productCodeProvider") or ""),
    }


def crawl(keywords: list[str], pages: int = 1, providers: list[str] | None = None) -> list[dict]:
    providers = providers or PROVIDERS
    rows: list[dict] = []
    for keyword in keywords:
        for provider in providers:
            for page in range(1, pages + 1):
                data = get_json(
                    API.format(provider=provider),
                    {
                        "keyword": keyword,
                        "providers": provider,
                        "pageNumber": page,
                        "noShowSelf": "false",
                        "from": keyword,
                    },
                )
                blocks = data.get("result") or []
                page_rows = [
                    _to_row(p, keyword, provider)
                    for block in blocks
                    for p in (block.get("products") or [])
                ]
                rows.extend(page_rows)
                total = blocks[0].get("total") if blocks else 0
                log.info(
                    "立创 %s/%s 第%s页 -> %s 条（平台合计 %s）",
                    keyword, provider, page, len(page_rows), total,
                )
                # 已到末页则不再翻页
                page_total = blocks[0].get("pageTotal") if blocks else 0
                if page >= (page_total or 1):
                    break
    return rows
