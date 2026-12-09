"""天猫商品评论爬虫（Selenium 完整可运行版）

对应课程框架的完整实现：create_driver / 点评价 / 滚动加载 / lxml 解析 / 分批保存 / 合并。
与文章示例的差异：
  1. 部分店铺新版详情页不再渲染 #J_Reviews 模块，点击失败会自动回退为“直接解析当前页”；
  2. 采集字段剔除昵称、用户主页、收货地区（PII），只保留评分/正文/规格/时间/追评；
  3. 商品之间随机等待 5–15 分钟，遇 0 条立即停止，不重试（重试会延长平台冷却）。

用法：
    python spiders/tmall_selenium_full.py --login          # 首次扫码登录并存 cookie
    python spiders/tmall_selenium_full.py --ids 123,456    # 采集指定商品
    python spiders/tmall_selenium_full.py --ids 123 --merge  # 采集后合并历史批次
"""

from __future__ import annotations

import argparse
import glob
import random
import re
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from common import DATA_RAW, log  # noqa: E402

COOKIE_FILE = ROOT / "data" / ".tmall_selenium_cookies.json"
FIELDS = ["sku", "评论时间", "评论内容", "购买规格", "追评", "crawl_time"]
PII_PATTERNS = [
    (re.compile(r"1[3-9]\d{9}"), "***"),                       # 手机号
    (re.compile(r"[a-zA-Z][-_a-zA-Z0-9]{5,19}"), "***"),       # 疑似微信号
    (re.compile(r"\d{6,}"), "***"),                            # 长数字（订单号等）
]


# ---------------------------------------------------------------- 浏览器
def create_driver(headless: bool = False):
    from selenium import webdriver
    from selenium.webdriver.chrome.options import Options

    opts = Options()
    if headless:
        opts.add_argument("--headless=new")
    # 反自动化特征（对应文章 2.3）
    opts.add_experimental_option("excludeSwitches", ["enable-automation"])
    opts.add_experimental_option("useAutomationExtension", False)
    opts.add_argument("--disable-blink-features=AutomationControlled")
    opts.add_argument("--window-size=1920,1080")
    opts.add_argument("--lang=zh-CN")

    driver = webdriver.Chrome(options=opts)
    driver.execute_cdp_cmd(
        "Page.addScriptToEvaluateOnNewDocument",
        {
            "source": """
                Object.defineProperty(navigator, 'webdriver', {get: () => undefined});
                Object.defineProperty(navigator, 'languages', {get: () => ['zh-CN', 'zh']});
                Object.defineProperty(navigator, 'plugins', {get: () => [1, 2, 3, 4, 5]});
            """
        },
    )
    return driver


def save_cookies(driver) -> None:
    import json

    COOKIE_FILE.write_text(json.dumps(driver.get_cookies(), ensure_ascii=False), encoding="utf-8")
    log.info("已保存 %s 个 cookie -> %s", len(driver.get_cookies()), COOKIE_FILE.name)


def load_cookies(driver) -> bool:
    import json

    if not COOKIE_FILE.exists():
        return False
    driver.get("https://www.tmall.com")
    for c in json.loads(COOKIE_FILE.read_text(encoding="utf-8")):
        c.pop("sameSite", None)
        c["expiry"] = int(c["expiry"]) if c.get("expiry") else None
        if c["expiry"] is None:
            c.pop("expiry")
        try:
            driver.add_cookie(c)
        except Exception:  # noqa: BLE001
            continue
    driver.refresh()
    log.info("已加载历史 cookie")
    return True


# ---------------------------------------------------------------- 采集
def random_delay(a: float, b: float) -> None:
    time.sleep(random.uniform(a, b))


def click_review_tab(driver) -> bool:
    """优先点“评价”标签；新版页面若无该节点则跳过（下面直接解析）。"""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support import expected_conditions as EC
    from selenium.webdriver.support.ui import WebDriverWait

    candidates = [
        (By.CSS_SELECTOR, "a[href*='#J_Reviews']"),
        (By.LINK_TEXT, "评价"),
        (By.LINK_TEXT, "用户评价"),
        (By.LINK_TEXT, "宝贝评价"),
    ]
    for by, sel in candidates:
        try:
            el = WebDriverWait(driver, 5).until(EC.presence_of_element_located((by, sel)))
            driver.execute_script("arguments[0].click();", el)
            random_delay(2, 3)
            return True
        except Exception:  # noqa: BLE001
            continue
    return False


def scroll_to_load_all(driver, max_scrolls: int = 15) -> None:
    last = driver.execute_script("return document.body.scrollHeight")
    for i in range(max_scrolls):
        driver.execute_script("window.scrollTo(0, document.body.scrollHeight);")
        random_delay(2, 3)
        now = driver.execute_script("return document.body.scrollHeight")
        if now == last:
            try:  # 有“加载更多”就点，没有就认为到底
                btn = driver.find_element("css selector", ".rate-more, .load-more, .pagination-next")
                driver.execute_script("arguments[0].click();", btn)
                random_delay(2, 3)
            except Exception:  # noqa: BLE001
                break
        last = now


def _clean(text: str) -> str:
    for pattern, repl in PII_PATTERNS:
        text = pattern.sub(repl, text)
    return " ".join(text.split())


def parse_comments_from_page(driver, sku: str) -> list[dict]:
    from lxml import etree

    tree = etree.HTML(driver.page_source)
    blocks = tree.xpath('//div[contains(@class,"rate-item") or contains(@class,"tm-rate-item")]')
    if not blocks:
        blocks = tree.xpath('//div[contains(@class,"tm-rate-content")]/..')
    if not blocks:
        log.warning("未找到评论节点：该商品页面未渲染评价模块")
        return []

    rows = []
    for b in blocks:
        content = "".join(b.xpath('.//div[contains(@class,"rate-content") or contains(@class,"tm-rate-content")]//text()')).strip()
        if not content:
            continue
        rows.append(
            {
                "sku": sku,
                "评论时间": (b.xpath('.//div[contains(@class,"rate-time")]//text()') or [""])[0].strip(),
                "评论内容": _clean(content),
                "购买规格": (b.xpath('.//div[contains(@class,"rate-sku")]//text()') or ["未标注"])[0].strip(),
                "追评": _clean("".join(b.xpath('.//div[contains(@class,"rate-append")]//text()')).strip()),
                "crawl_time": time.strftime("%Y-%m-%d %H:%M:%S"),
            }
        )
    return rows


def save_to_csv(rows: list[dict], path: Path) -> None:
    pd.DataFrame(rows, columns=FIELDS).to_csv(path, index=False, encoding="utf-8-sig")
    log.info("已保存 %s 条 -> %s", len(rows), path.name)


def crawl_single_item(driver, sku: str) -> list[dict]:
    url = f"https://detail.tmall.com/item.htm?id={sku}"
    driver.get(url)
    random_delay(3, 5)
    if not click_review_tab(driver):
        log.warning("%s 未找到评价标签，尝试直接解析当前页", sku)
    scroll_to_load_all(driver)
    rows = parse_comments_from_page(driver, sku)
    log.info("%s 解析到 %s 条", sku, len(rows))
    return rows


def merge_batches() -> None:
    files = sorted(glob.glob(str(DATA_RAW / "batch_*.csv")))
    if not files:
        log.warning("没有可合并的批次文件")
        return
    df = pd.concat([pd.read_csv(f, encoding="utf-8-sig") for f in files], ignore_index=True)
    df = df.drop_duplicates(subset=["sku", "评论时间", "评论内容"]).reset_index(drop=True)
    out = DATA_RAW / "tmall_comments_merged.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    log.info("合并 %s 个批次 -> %s（去重后 %s 条）", len(files), out.name, len(df))


# ---------------------------------------------------------------- 主流程
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--login", action="store_true", help="打开窗口扫码登录并保存 cookie")
    ap.add_argument("--ids", default="", help="商品 ID，逗号分隔")
    ap.add_argument("--merge", action="store_true", help="采集后合并历史批次")
    ap.add_argument("--headless", action="store_true")
    args = ap.parse_args()

    driver = create_driver(headless=args.headless)
    try:
        if args.login:
            driver.get("https://login.taobao.com")
            input("请在浏览器中完成扫码，登录成功后按回车继续...")
            save_cookies(driver)
            return

        load_cookies(driver)
        ids = [s.strip() for s in args.ids.split(",") if s.strip()]
        if not ids:
            log.warning("请用 --ids 指定商品，例如 --ids 123456,789012")
            return

        for idx, sku in enumerate(ids):
            rows = crawl_single_item(driver, sku)
            if rows:
                save_to_csv(rows, DATA_RAW / f"batch_{time.strftime('%H%M%S')}_{sku}.csv")
            else:
                log.warning("第 %s 个商品 0 条，判定限流，停止采集", idx + 1)
                break
            if idx < len(ids) - 1:
                gap = random.randint(300, 900)
                log.info("等待 %s 分 %s 秒后抓下一个商品", gap // 60, gap % 60)
                time.sleep(gap)
    finally:
        driver.quit()
        log.info("浏览器已关闭")

    if args.merge:
        merge_batches()


if __name__ == "__main__":
    main()
