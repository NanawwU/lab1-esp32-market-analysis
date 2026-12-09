"""天猫商品评论验证脚本（单商品）：登录一次 → 点“评价” → 滚动加载 → 解析 → 脱敏 → CSV。

用法：
    ./venv/bin/python spiders/tmall.py --login          # 只做扫码登录并保存登录态
    ./venv/bin/python spiders/tmall.py --url "<商品链接>"  # 采集该商品的评论

说明：首次运行会弹出浏览器等待扫码；遇到滑块会暂停并提示你手动完成。
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from common import DATA_RAW, UA, log, now_tag, polite_sleep  # noqa: E402

STATE = DATA_RAW.parent / ".tmall_state.json"
SKU_RE = re.compile(r"[?&]id=(\d+)")
# 评论区公开 JSONP 接口：需带 Referer 与 sellerId，无需签名
RATE_API = "https://rate.tmall.com/list_detail_rate.htm"
JSONP_RE = re.compile(r"^\s*\w+\((.*)\)\s*;?\s*$", re.S)
SELLER_PATTERNS = (r'"sellerId"\s*:\s*"?(\d+)', r'"shopId"\s*:\s*"?(\d+)', r'"userId"\s*:\s*"?(\d+)')

INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
"""

LAUNCH_ARGS = ["--disable-blink-features=AutomationControlled", "--disable-dev-shm-usage"]

# 评论正文脱敏（与京东侧保持一致口径）
MASK_RULES = [
    (re.compile(r"1[3-9]\d{9}"), "***"),
    (re.compile(r"[Vv][Xx]?[:：]?\s*[A-Za-z0-9_-]{5,20}"), "***"),
    (re.compile(r"\d{11,}"), "***"),
]

# 天猫评论块的选择器，从最精确到最宽松，逐个尝试
BLOCK_SELECTORS = [
    "#J_Reviews .rate-grid tbody tr",
    "#J_Reviews tr",
    ".rate-grid tbody tr",
    "[class*='rate-item']",
    ".tm-rate-content",
]

PARSE_JS = """
(selectors) => {
  const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
  for (const sel of selectors) {
    let rows = Array.from(document.querySelectorAll(sel));
    if (sel === '.tm-rate-content') rows = rows.map(el => el.closest('tr') || el);
    rows = rows.filter(r => clean(r.innerText).length > 8);
    if (!rows.length) continue;
    const items = rows.map(r => {
      const t = clean(r.innerText);
      const body = r.querySelector('.tm-rate-content, .rate-content, [class*="rate-content"]');
      const time = (t.match(/\\d{4}[-年]\\d{1,2}[-月]\\d{1,2}/) || [''])[0];
      return {
        time: time.replace(/年|月/g, '-').replace(/日/, ''),
        content: clean(body ? body.innerText : t).slice(0, 500)
      };
    });
    return { selector: sel, count: items.length, items: items };
  }
  return { selector: '', count: 0, items: [] };
}
"""


def _mask(text: str) -> str:
    for pattern, repl in MASK_RULES:
        text = pattern.sub(repl, text)
    return text


def _open(headless: bool):
    pw = sync_playwright().start()
    opts = {
        "headless": headless,
        "ignore_default_args": ["--enable-automation"],
        "args": LAUNCH_ARGS,
    }
    ctx_opts = {
        "locale": "zh-CN",
        "user_agent": UA,
        "viewport": {"width": 1920, "height": 1080},
        "timezone_id": "Asia/Shanghai",
    }
    try:
        browser = pw.chromium.launch(channel="chrome", **opts)
    except Exception as exc:  # noqa: BLE001
        log.warning("本机 Chrome 启动失败（%s），回退默认 chromium", exc)
        browser = pw.chromium.launch(**opts)
    state = str(STATE) if STATE.exists() else None
    ctx = browser.new_context(storage_state=state, **ctx_opts)
    ctx.add_init_script(INIT_SCRIPT)
    page = ctx.new_page()
    page.set_default_timeout(45000)
    return pw, ctx, page


def _logged_in(ctx) -> bool:
    # cookie2 / _tb_token_ 匿名访问也会下发，只有 tracknick（昵称）或 unb（用户编号）才是真登录
    names = {c["name"] for c in ctx.cookies("https://www.taobao.com")}
    return bool({"tracknick", "unb"} & names)


def login(wait_seconds: int = 240) -> None:
    pw, ctx, page = _open(headless=False)
    page.goto("https://login.taobao.com/member/login.jhtml", wait_until="domcontentloaded")
    log.info("请在弹出的窗口里扫码登录天猫/淘宝，最长等待 %s 秒……", wait_seconds)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        page.wait_for_timeout(1000)
        if _logged_in(ctx):
            break
    else:
        log.warning("等待超时，未检测到登录 cookie，本次不保存登录态")
        pw.stop()
        return
    page.wait_for_timeout(1500)
    ctx.storage_state(path=str(STATE))
    log.info("登录态已保存到 %s", STATE)
    pw.stop()


def _handle_captcha(page, wait_seconds: int = 180) -> None:
    """检测到滑块/验证页时暂停，等用户手动完成后继续。"""
    text = page.content()
    if not any(k in text for k in ("滑动验证", "请按住滑块", "验证码")):
        return
    log.warning("检测到滑块/验证码，请在浏览器中手动完成后等待自动继续（最多 %s 秒）", wait_seconds)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        page.wait_for_timeout(2000)
        if not any(k in page.content() for k in ("滑动验证", "请按住滑块")):
            log.info("验证已通过，继续采集")
            return
    raise RuntimeError("滑块未在限定时间内完成")


def _click_comment_tab(page) -> bool:
    """点击“评价”标签，兼容文字链接与锚点两种形式。"""
    for loc in (
        page.get_by_role("link", name=re.compile("评价")),
        page.locator("a[href*='J_Reviews'], a:has-text('评价')"),
        page.locator("[class*='tab'] >> text=评价"),
    ):
        try:
            if loc.count():
                loc.first.click(timeout=5000)
                page.wait_for_timeout(1200)
                return True
        except Exception:  # noqa: BLE001
            continue
    return False


def _scroll_all(page, max_scrolls: int = 15) -> None:
    """分段滚动触发懒加载，连续两次高度不变即停止。"""
    last = 0
    for i in range(max_scrolls):
        page.evaluate("window.scrollBy(0, Math.floor(window.innerHeight * 0.8))")
        page.wait_for_timeout(1200 + (i % 3) * 400)
        height = page.evaluate("document.body.scrollHeight")
        if height == last:
            break
        last = height


def _grab_json(html: str, key: str):
    """从 HTML 里按 key 找到第一个 JSON 对象，用括号配平截取。"""
    i = html.find('"%s":' % key)
    if i < 0:
        return None
    start = html.find("{", i)
    depth = 0
    for j in range(start, len(html)):
        if html[j] == "{":
            depth += 1
        elif html[j] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(html[start:j + 1])
                except json.JSONDecodeError:
                    return None
    return None


def _parse_rate(page):
    """天猫新版详情页把评分与少量评论内嵌在 HTML 的 rateVO 中，无需点开评价标签。"""
    obj = _grab_json(page.content(), "rateVO") or {}
    items = (obj.get("group") or {}).get("items") or []
    total = obj.get("totalCount") or ""
    rate = (obj.get("favorableRate") or {}).get("rateText") or ""
    return page.title(), total, rate, items


def _seller_id(html: str) -> str:
    for pat in SELLER_PATTERNS:
        m = re.search(pat, html)
        if m:
            return m.group(1)
    return ""


def fetch_rates(ctx, sku: str, seller_id: str, pages: int = 5) -> list[dict]:
    """抓取评论正文：公开 JSONP 接口，每页 20 条，需要 Referer 与 sellerId。"""
    if not seller_id:
        return []
    rows = []
    for page_no in range(1, pages + 1):
        polite_sleep(2.5, 5.0, f"第 {page_no} 页请求前")
        url = (
            f"{RATE_API}?itemId={sku}&sellerId={seller_id}"
            f"&order=3&currentPage={page_no}&append=0&content=1"
        )
        resp = ctx.request.get(
            url, headers={"Referer": f"https://detail.tmall.com/item.htm?id={sku}"}, timeout=20000
        )
        if resp.status != 200:
            log.warning("评论接口返回 %s，停止翻页", resp.status)
            break
        matched = JSONP_RE.match(resp.text())
        if not matched:
            break
        detail = json.loads(matched.group(1)).get("rateDetail") or {}
        items = detail.get("rateList") or []
        if not items:
            break
        for it in items:
            rows.append(
                {
                    "评论时间": (it.get("rateDate") or "")[:10],
                    "评论内容": _mask(it.get("rateContent") or ""),
                    "购买规格": _mask(it.get("auctionSku") or ""),
                    "追评": _mask(((it.get("appendComment") or {}).get("content")) or ""),
                    "有用数": int(bool(it.get("useful"))),
                }
            )
    return rows


def crawl(url: str, limit: int = 100, pages: int = 5) -> int:
    if not STATE.exists():
        log.error("没有登录态，请先执行：./venv/bin/python spiders/tmall.py --login")
        return 0
    sku = (SKU_RE.search(url) or [None, ""])[1]
    pw, ctx, page = _open(headless=False)
    try:
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_timeout(3000)
        _handle_captcha(page)
        title, total, rate, preview = _parse_rate(page)
        seller = _seller_id(page.content())
        log.info("商品：%s", title[:50])
        log.info("总评价 %s | %s | sellerId=%s", total or "无", rate or "无", seller or "无")

        rows = []
        for item in fetch_rates(ctx, sku, seller, pages)[:limit]:
            rows.append(
                {
                    "sku": sku,
                    "商品标题": title.replace("-淘宝网", "").replace("-天猫", "").strip(),
                    "总评价数": total,
                    "好评率": rate,
                    **item,
                    "crawl_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                }
            )

        if not rows:
            # 兜底：接口不可用时，退回页面内嵌的 2 条预览
            log.warning("评论接口无数据，退回内嵌预览")
            for it in preview[:limit]:
                rows.append(
                    {
                        "sku": sku,
                        "商品标题": title[:50],
                        "总评价数": total,
                        "好评率": rate,
                        "评论时间": it.get("dateTime", ""),
                        "评论内容": _mask(it.get("content", "")),
                        "购买规格": _mask(it.get("skuInfo", "")),
                        "追评": "",
                        "有用数": 0,
                        "crawl_time": time.strftime("%Y-%m-%d %H:%M:%S"),
                    }
                )

        if not rows:
            debug = DATA_RAW / f"tmall_debug_{now_tag()}.html"
            debug.write_text(page.content(), encoding="utf-8")
            log.warning("未解析到评论，页面快照已存 %s", debug)
            return 0

        out = DATA_RAW / f"tmall_comments_{now_tag()}.csv"
        with out.open("w", newline="", encoding="utf-8-sig") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        log.info("已写入 %s 条 -> %s", len(rows), out)
        return len(rows)
    finally:
        ctx.storage_state(path=str(STATE))
        pw.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="天猫单商品评论验证")
    parser.add_argument("--url", help="商品链接，如 https://detail.tmall.com/item.htm?id=xxx")
    parser.add_argument("--login", action="store_true", help="只做扫码登录")
    parser.add_argument("--limit", type=int, default=100, help="最多保存多少条评论")
    parser.add_argument("--pages", type=int, default=5, help="评论接口翻多少页（每页 20 条）")
    args = parser.parse_args()
    if args.login:
        login()
    elif args.url:
        crawl(args.url, args.limit, args.pages)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
