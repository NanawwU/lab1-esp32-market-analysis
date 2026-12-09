"""从乐鑫官方 Dimensions PDF 提取开发板尺寸（mm）。

来源：docs.espressif.com 开发板用户指南里链出的 *dimensions*.pdf
方法：PDF 文本层直接给出标注数值，取其中最大的两个 >20mm 的数作为板身长×宽。

仅访问官方文档站，无风控，请求间隔 2s。
"""
from __future__ import annotations
import io, re, time
from pathlib import Path
import pandas as pd
import requests
from pypdf import PdfReader

DATA_RAW = Path(__file__).resolve().parent.parent / "data" / "raw"
H = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                   "AppleWebKit/537.36 Chrome/136.0.0.0 Safari/537.36"}
BASE = "https://docs.espressif.com/projects/esp-dev-kits/en/latest/"
FAMILIES = ["esp32", "esp32s3", "esp32c3", "esp32c6", "esp32c2",
            "esp32h2", "esp32p4", "esp32c5", "esp8266"]


def get(url, timeout=20):
    return requests.get(url, headers=H, timeout=timeout)


def devkit_pages(family: str) -> list[str]:
    """列出某系列下所有开发板目录。"""
    try:
        r = get(BASE + f"{family}/index.html")
    except Exception:
        return []
    if r.status_code != 200:
        return []
    dirs = re.findall(r'href="([a-z0-9\-]+)/index\.html"', r.text)
    return [f"{family}/{d}" for d in dict.fromkeys(dirs)]


def dims_pdf_url(page_dir: str) -> str | None:
    """在开发板页面里找 Dimensions PDF 链接。"""
    for sub in ("user_guide.html", "user_guide_v1.1.html", "index.html"):
        try:
            r = get(BASE + f"{page_dir}/{sub}")
        except Exception:
            continue
        if r.status_code != 200:
            continue
        m = re.findall(r'href="([^"]*[Dd]imension[^"]*\.pdf)"', r.text)
        if m:
            url = m[0]
            return url if url.startswith("http") else "https://docs.espressif.com" + url
    return None


def parse_dims(url: str) -> tuple[float, float] | tuple[None, None]:
    try:
        r = get(url, timeout=30)
    except Exception:
        return None, None
    if r.status_code != 200:
        return None, None
    try:
        rd = PdfReader(io.BytesIO(r.content))
        txt = "\n".join((p.extract_text() or "") for p in rd.pages)
    except Exception:
        return None, None
    nums = []
    for tok in re.findall(r"\d+(?:\.\d+)?", txt):
        v = float(tok)
        if 20 <= v <= 300:  # 板身尺寸合理区间 mm
            nums.append(v)
    if len(nums) < 2:
        return None, None
    nums = sorted(set(nums), reverse=True)
    return nums[0], nums[1]


def main():
    rows = []
    for fam in FAMILIES:
        pages = devkit_pages(fam)
        print(f"\n[{fam}] 开发板页 {len(pages)} 个", flush=True)
        for p in pages:
            board = p.split("/")[-1].upper()
            pdf = dims_pdf_url(p)
            if not pdf:
                print(f"  {board}: 无尺寸PDF", flush=True)
                time.sleep(1.5)
                continue
            l, w = parse_dims(pdf)
            if l and w:
                rows.append({"develop_board": p.split("/")[-1], "family": fam,
                             "长_mm": l, "宽_mm": w,
                             "尺寸": f"{l}×{w} mm", "pdf": pdf})
                print(f"  {board}: {l}×{w} mm", flush=True)
            else:
                print(f"  {board}: PDF解析失败", flush=True)
            time.sleep(2)

    df = pd.DataFrame(rows)
    out = DATA_RAW / "espressif_devkit_dims.csv"
    df.to_csv(out, index=False, encoding="utf-8-sig")
    print(f"\n✅ 共 {len(df)} 个官方尺寸 → {out}")
    if len(df):
        print(df[["family", "develop_board", "尺寸"]].to_string(index=False))


if __name__ == "__main__":
    main()
