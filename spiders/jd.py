"""电商平台爬虫：京东商品搜索（需登录态，对应 4.1.1 竞品与 4.1.2 消费者评价）。

首次使用先执行 `python main.py login-jd`，在弹出的浏览器里扫码登录，
登录态会保存在 data/.jd_profile 中，之后爬取无需重复登录。
"""
from __future__ import annotations

import csv
import json
import random
import re
import sys
import time
from urllib.parse import quote

from playwright.sync_api import sync_playwright

from common import DATA_RAW, UA, log, now_tag, polite_sleep

PROFILE = DATA_RAW.parent / ".jd_profile"
STATE = DATA_RAW.parent / ".jd_state.json"
SEARCH = "https://search.jd.com/Search"
COMMENT_API = "https://club.jd.com/comment/productPageComments.action"

# 反检测：隐藏 webdriver、伪造语言与插件，降低被识别为自动化的概率
INIT_SCRIPT = """
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });
Object.defineProperty(navigator, 'languages', { get: () => ['zh-CN', 'zh'] });
Object.defineProperty(navigator, 'plugins', { get: () => [1, 2, 3] });
"""

LAUNCH_ARGS = [
    "--disable-blink-features=AutomationControlled",
    "--disable-dev-shm-usage",
]

# JSONP 包裹：jd评论回调形如 jsonp({"code":0,...});
JSONP_RE = re.compile(r"^\w+\((.*)\);?\s*$", re.S)

# 评论内容脱敏：手机号、QQ/微信号、连续 11 位以上数字
MASK_RULES = [
    (re.compile(r"1[3-9]\d{9}"), "***"),
    (re.compile(r"[Vv][Xx]?[:：]?\s*[A-Za-z0-9_-]{5,20}"), "***"),
    (re.compile(r"\d{11,}"), "***"),
]


def _logged_in(ctx) -> bool:
    """京东桌面登录会写入 thor/pin 两个关键 cookie。"""
    names = {c["name"] for c in ctx.cookies("https://www.jd.com")}
    return {"thor", "pin"} <= names

EXTRACT_JS = """
els => els.map(el => {
  const t = (el.innerText || '').replace(/\\s+/g, ' ');
  const titleNode = el.querySelector('[title]');
  const price = (t.match(/¥\\s*([\\d]+(?:\\s*\\.\\s*\\d+)?)/) || [])[1];
  const comments = (t.match(/([\\d.]+万?\\+?)\\s*(?:条评价|评价|人付款|\\+人付款)/) || [])[1];
  const shop = (t.match(/([\\u4e00-\\u9fa5A-Za-z0-9]{2,20}(?:旗舰店|专营店|专卖店))/ ) || [])[1];
  return {
    sku: el.getAttribute('data-sku') || '',
    title: (titleNode ? titleNode.getAttribute('title') : t.slice(0, 60)) || '',
    url: 'https://item.jd.com/' + (el.getAttribute('data-sku') || '') + '.html',
    price: price ? price.replace(/\\s/g, '') : '',
    comments: comments || '',
    shop: shop || (t.includes('京东自营') ? '京东自营' : ''),
    is_ad: t.includes('广告')
  };
})
"""


class NotLoggedIn(RuntimeError):
    """未登录或被风控拦截。"""


class FrequencyLimited(RuntimeError):
    """京东判定访问频繁，需要降低频率后重试。"""


def _open(headless: bool, timeout_ms: int = 45000):
    """打开浏览器上下文；优先用本机真实 Chrome，缺失时回退到自带 chromium。"""
    pw = sync_playwright().start()
    launch_opts = {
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
        if STATE.exists():
            browser = pw.chromium.launch(channel="chrome", **launch_opts)
            ctx = browser.new_context(**ctx_opts, storage_state=str(STATE))
        else:
            ctx = pw.chromium.launch_persistent_context(
                str(PROFILE), channel="chrome", **launch_opts, **ctx_opts
            )
    except Exception as exc:  # noqa: BLE001 - 本机无 Chrome 时回退
        log.warning("本机 Chrome 内核启动失败（%s），回退到默认 chromium", exc)
        if STATE.exists():
            browser = pw.chromium.launch(**launch_opts)
            ctx = browser.new_context(**ctx_opts, storage_state=str(STATE))
        else:
            ctx = pw.chromium.launch_persistent_context(
                str(PROFILE), **launch_opts, **ctx_opts
            )
    ctx.add_init_script(INIT_SCRIPT)
    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    page.set_default_timeout(timeout_ms)
    return pw, ctx, page


def login(wait_seconds: int = 180) -> None:
    """打开有头浏览器供用户扫码登录京东。"""
    pw, ctx, page = _open(headless=False, timeout_ms=60000)
    page.goto("https://passport.jd.com/new/login.aspx", wait_until="domcontentloaded")
    log.info("请在打开的浏览器中扫码登录，最长等待 %s 秒……", wait_seconds)
    deadline = time.time() + wait_seconds
    while time.time() < deadline:
        page.wait_for_timeout(1000)
        if _logged_in(ctx):
            break
    else:
        log.warning("等待超时，未检测到登录 cookie")
    # 访问首页让 cookie 全部落地，再保存登录态
    page.goto("https://www.jd.com", wait_until="domcontentloaded")
    page.wait_for_timeout(4000)
    if _logged_in(ctx):
        ctx.storage_state(path=str(STATE))
        log.info("登录成功，登录态已保存到 %s", STATE)
    else:
        log.error("未检测到 thor/pin cookie，登录可能未完成，请重试")
    ctx.close()
    pw.stop()


def crawl(keywords: list[str], pages: int = 1) -> list[dict]:
    rows: list[dict] = []
    pw, ctx, page = _open(headless=False)
    try:
        for keyword in keywords:
            for page_no in range(1, pages + 1):
                # 京东搜索页按奇数页编码
                url = f"{SEARCH}?keyword={quote(keyword)}&enc=utf-8&page={2 * page_no - 1}"
                page.goto(url, wait_until="domcontentloaded")
                if "passport.jd.com" in page.url:
                    raise NotLoggedIn("京东要求登录：请先执行 `python main.py login-jd`")
                page.wait_for_timeout(2000)
                if "访问频繁" in page.content():
                    raise FrequencyLimited(
                        "京东限流：请等待 10-30 分钟再试，或把 pages 降到 1、关键词只留 1 个"
                    )
                try:
                    page.wait_for_selector("[data-sku]", timeout=15000)
                except Exception:  # noqa: BLE001 - 选择器超时按风控处理
                    pass
                page.mouse.wheel(0, 1200)
                page.wait_for_timeout(1500)
                items = page.eval_on_selector_all("[data-sku]", EXTRACT_JS)
                if not items:
                    raise NotLoggedIn(
                        f"京东返回 0 条，当前页面 {page.url} / 标题「{page.title()}」；"
                        "通常是未登录或触发风控，请先执行 `python main.py login-jd`"
                    )
                for it in items:
                    rows.append({"keyword": keyword, "source": "jd", **it})
                log.info("京东 %s 第%s页 -> %s 条", keyword, page_no, len(items))
                page.wait_for_timeout(random.randint(15000, 25000))
    finally:
        ctx.close()
        pw.stop()
    return rows


def _mask(text: str) -> str:
    """评论脱敏：手机号、QQ/微信号、长数字串统一替换为 ***。"""
    for pattern, repl in MASK_RULES:
        text = pattern.sub(repl, text)
    return text


def _parse_jsonp(resp) -> dict | None:
    """把京东评论接口的 JSONP 响应解析为 dict，兼容 GBK/UTF-8 编码。"""
    body = resp.body()
    text = ""
    for enc in ("utf-8", "gbk"):
        try:
            text = body.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text.strip()
    matched = JSONP_RE.match(text)
    if matched:
        text = matched.group(1)
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        log.warning("京东评论 JSON 解析失败（%s），响应片段：%s", exc, text[:80])
        return None
    return data if isinstance(data, dict) else None


def crawl_comments(
    skus: list[str], max_pages: int = 3, page_delay=(4.0, 8.0), sku_gap=(180.0, 300.0)
) -> list[dict]:
    """抓取商品评分与评价内容（不含昵称、用户 ID、地区）。

    走 club.jd.com 评论接口：score=0 表示全部评价（差评可传 1），
    sortType=5 为推荐排序。接口对无头浏览器更敏感，故用有头上下文发请求。
    节奏：页间 4-8 秒，商品间 3-5 分钟，避免连续机械请求触发频控。
    """
    rows: list[dict] = []
    pw, ctx, _page = _open(headless=False, timeout_ms=30000)
    try:
        for idx, sku in enumerate(skus, 1):
            got = 0
            for page_no in range(max_pages):
                polite_sleep(*page_delay, why=f"jd {sku} 第 {page_no + 1} 页请求前")
                params = {
                    "productId": sku,
                    "score": 0,
                    "sortType": 5,
                    "page": page_no,
                    "pageSize": 10,
                    "isShadowSku": 0,
                    "fold": 1,
                    "callback": "jsonp",
                }
                headers = {
                    "Referer": f"https://item.jd.com/{sku}.html",
                    "Accept": "*/*",
                }
                try:
                    resp = ctx.request.get(
                        COMMENT_API, params=params, headers=headers, timeout=30000
                    )
                except Exception as exc:  # noqa: BLE001 - 单页失败不影响整体
                    log.warning("京东评论请求失败 sku=%s 第%s页 -> %s", sku, page_no + 1, exc)
                    break
                data = _parse_jsonp(resp)
                if data is None:
                    break
                comments = data.get("comments") or []
                if not comments:
                    log.warning(
                        "京东评论 sku=%s 第%s页无数据（result=%s），跳过该 sku",
                        sku,
                        page_no + 1,
                        str(data.get("result", ""))[:60],
                    )
                    break
                for c in comments:
                    rows.append(
                        {
                            "sku": sku,
                            "user_client": c.get("userClientShow") or "",
                            "content": _mask(c.get("content") or ""),
                            "score": c.get("score") or 0,
                            "time": c.get("creationTime") or "",
                            "useful": c.get("usefulVoteCount") or "",
                        }
                    )
                got += len(comments)
            log.info("京东评论 sku=%s -> %s 条", sku, got)
            if idx < len(skus):
                polite_sleep(*sku_gap, why="下一个商品前的长间隔")
    finally:
        ctx.close()
        pw.stop()
    return rows


def save_comments(rows: list[dict]):
    """评论落盘为 CSV（utf-8-sig，便于 Excel 直接打开）。"""
    if not rows:
        log.warning("[jd_comments] 无数据，跳过落盘")
        return None
    path = DATA_RAW / f"jd_comments_{now_tag()}.csv"
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    log.info("[jd_comments] 已保存 %s 条 -> %s", len(rows), path.name)
    return path


if __name__ == "__main__":
    args = sys.argv[1:]
    if not args:
        print("用法: python -m spiders.jd <sku> [<sku> ...]")
        raise SystemExit(1)
    result = crawl_comments(args)
    save_comments(result)
    print(f"京东评论 {len(result)} 条")
