"""三个维度的分析出图与 ABM 参数输出（实验步骤 4）。

4.1.1 竞品：型号/品牌/价格带      -> fig1、fig2
4.1.2 消费者/开发者关注度：阅读量  -> fig3
4.1.3 技术与元器件：生态热度/库存  -> fig4
最终参数写入 analysis/params.json，供 ABM 建模引用。
"""
from __future__ import annotations

import json

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import font_manager, rcParams

from common import DATA_PROCESSED, FIG_DIR, ROOT, log


def setup_cjk_font() -> None:
    for name in ["Arial Unicode MS", "PingFang SC", "Heiti TC", "Songti SC", "Hiragino Sans GB"]:
        if any(f.name == name for f in font_manager.fontManager.ttflist):
            rcParams["font.sans-serif"] = [name]
            break
    rcParams["axes.unicode_minus"] = False


def _read(name: str) -> pd.DataFrame | None:
    path = DATA_PROCESSED / f"{name}.csv"
    if not path.exists():
        log.warning("缺少 %s，跳过相关分析", path.name)
        return None
    return pd.read_csv(path)


def dim1_competitor(comp: pd.DataFrame) -> dict:
    """竞品维度：各系列价格带与品牌分布。"""
    price = comp.dropna(subset=["price"])
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    data = [g["price"].values for _, g in price.groupby("keyword") if len(g) >= 3]
    labels = [k for k, g in price.groupby("keyword") if len(g) >= 3]
    if data:
        axes[0].boxplot(data, tick_labels=labels)
        axes[0].set_title("各系列单价分布（元/个）")
        axes[0].tick_params(axis="x", rotation=20)
    brand_counts = comp["brand"].value_counts().head(8)
    axes[1].barh(brand_counts.index[::-1], brand_counts.values[::-1], color="#4C78A8")
    axes[1].set_title("在售型号数 TOP8 品牌")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig1_竞品价格与品牌.png", dpi=150)
    plt.close(fig)

    return {
        "在售型号数": int(len(comp)),
        "覆盖品牌数": int(comp["brand"].nunique()),
        "单价中位数": round(float(price["price"].median()), 2) if not price.empty else None,
        "价格四分位": [round(float(price["price"].quantile(q)), 2) for q in (0.25, 0.75)]
        if not price.empty else None,
        "主力品牌": brand_counts.index[:3].tolist(),
    }


def dim2_consumer(comm: pd.DataFrame | None) -> dict:
    """消费者/开发者关注度：文章阅读量与互动。"""
    if comm is None or comm.empty:
        return {}
    top = comm.nlargest(10, "views")
    fig, ax = plt.subplots(figsize=(10, 5))
    ax.barh(
        [t[:28] for t in top["title"][::-1]],
        top["views"][::-1],
        color="#F58518",
    )
    ax.set_title("技术社区阅读量 TOP10")
    ax.set_xlabel("阅读量")
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig2_社区关注度.png", dpi=150)
    plt.close(fig)

    by_kw = comm.groupby("keyword")["views"].mean().sort_values(ascending=False)
    return {
        "文章数": int(len(comm)),
        "阅读量中位数": int(comm["views"].median()),
        "互动率(赞+藏/阅读)": round(
            float((comm["likes"].sum() + comm["collections"].sum()) / max(comm["views"].sum(), 1)), 4
        ),
        "关注度最高系列": by_kw.index[0] if not by_kw.empty else None,
    }


def dim3_tech(comp: pd.DataFrame, gh: pd.DataFrame | None) -> dict:
    """技术与元器件：生态热度、库存与交期。"""
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.5))
    if gh is not None and not gh.empty:
        top = gh.nlargest(10, "stars")
        axes[0].barh([r[:30] for r in top["repo"][::-1]], top["stars"][::-1], color="#54A24B")
        axes[0].set_title("GitHub 生态 TOP10 星标")
    stock_by_kw = comp.groupby("keyword")["stock"].median().sort_values(ascending=False)
    axes[1].bar(stock_by_kw.index, stock_by_kw.values, color="#E45756")
    axes[1].set_title("各系列库存中位数（个）")
    axes[1].tick_params(axis="x", rotation=20)
    fig.tight_layout()
    fig.savefig(FIG_DIR / "fig3_技术生态与供应.png", dpi=150)
    plt.close(fig)

    return {
        "GitHub仓库数": int(len(gh)) if gh is not None else 0,
        "GitHub总星标": int(gh["stars"].sum()) if gh is not None and not gh.empty else 0,
        "库存中位数": int(comp["stock"].median()),
        "缺货型号占比": round(float((comp["stock"] == 0).mean()), 4),
    }


def run_all() -> dict:
    setup_cjk_font()
    comp = _read("components")
    comm = _read("community")
    gh = _read("github")

    params: dict = {}
    if comp is not None and not comp.empty:
        params["4.1.1_竞品"] = dim1_competitor(comp)
        params["4.1.3_技术元器件"] = dim3_tech(comp, gh)
    params["4.1.2_消费者关注"] = dim2_consumer(comm)

    out = ROOT / "analysis" / "params.json"
    out.write_text(json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(params, ensure_ascii=False, indent=2))
    log.info("图表已输出到 %s，ABM 参数 -> %s", FIG_DIR, out)
    return params
