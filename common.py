"""公共模块：HTTP 会话、限速重试、文本清洗与落盘。"""
from __future__ import annotations

import csv
import json
import logging
import random
import re
import time
from datetime import datetime
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent
DATA_RAW = ROOT / "data" / "raw"
DATA_PROCESSED = ROOT / "data" / "processed"
FIG_DIR = ROOT / "analysis" / "figures"
for _d in (DATA_RAW, DATA_PROCESSED, FIG_DIR):
    _d.mkdir(parents=True, exist_ok=True)

UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
# 全局限速：同一会话两次请求至少间隔 DELAY 秒，避免触发平台风控
DELAY = 1.0

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s | %(message)s"
)
log = logging.getLogger("crawler")

_session = requests.Session()
_session.headers.update({"User-Agent": UA, "Accept-Language": "zh-CN,zh;q=0.9"})
_last_request = 0.0


def _request(url: str, params: dict | None = None, retries: int = 3, timeout: int = 25):
    """带限速与指数退避的 GET，返回 Response。"""
    global _last_request
    for attempt in range(1, retries + 1):
        gap = DELAY - (time.time() - _last_request)
        if gap > 0:
            time.sleep(gap)
        try:
            resp = _session.get(url, params=params, timeout=timeout)
            _last_request = time.time()
            resp.raise_for_status()
            return resp
        except Exception as exc:  # noqa: BLE001 - 网络层统一重试
            log.warning("请求失败(%s/%s) %s -> %s", attempt, retries, url, exc)
            if attempt == retries:
                raise
            time.sleep(2**attempt)


def get_json(url: str, params: dict | None = None, retries: int = 3, timeout: int = 25):
    """带限速与指数退避的 JSON GET。"""
    return _request(url, params, retries, timeout).json()


def get_html(url: str, params: dict | None = None, retries: int = 3, timeout: int = 25) -> str:
    """带限速与重试的 HTML GET，统一按 UTF-8 解码。"""
    resp = _request(url, params, retries, timeout)
    resp.encoding = resp.apparent_encoding or "utf-8"
    return resp.text


def clean_text(value):
    """去掉接口返回的 <em> 高亮标签与多余空白。"""
    if not isinstance(value, str):
        return value
    text = re.sub(r"<[^>]+>", "", value)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&quot;", '"')
    return re.sub(r"\s+", " ", text).strip()


def now_tag() -> str:
    return datetime.now().strftime("%Y%m%d_%H%M%S")


def polite_sleep(low: float = 2.5, high: float = 5.0, why: str = "") -> float:
    """页间随机延时，模拟真人阅读犹豫；低于 1.5 秒的固定节奏会被判定为机器。"""
    sec = random.uniform(low, high)
    if why:
        log.info("等待 %.1f 秒（%s）", sec, why)
    time.sleep(sec)
    return sec


def save_raw(rows: list[dict], name: str) -> Path | None:
    """原始数据双格式落盘：JSON 保留全字段，CSV 便于 pandas 读取。"""
    if not rows:
        log.warning("[%s] 无数据，跳过落盘", name)
        return None
    ts = now_tag()
    json_path = DATA_RAW / f"{name}_{ts}.json"
    csv_path = DATA_RAW / f"{name}_{ts}.csv"
    json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    keys = list({k for row in rows for k in row})
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in keys})
    log.info("[%s] 已保存 %s 条 -> %s", name, len(rows), csv_path.name)
    return csv_path
