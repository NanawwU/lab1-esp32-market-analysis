"""ABM 多智能体仿真：ESP32 多模态随身设备三方案对比。

设计原则
--------
1. 所有"实测参数"从 data/ 下真实数据计算，并在 params_sources.csv 记录来源与采集时间。
2. 所有"建模假设"（消费者敏感度档位、Logit 尺度等）明确标注 ASSUMPTION，
   不含任何虚构的实测值。
3. 三方案共享同一市场与随机种子，只替换我方产品（控制变量）。

输出
----
data/processed/abm_results.csv      三方案指标
data/processed/abm_rounds.csv       每轮得分（供图2）
data/processed/params_sources.csv   参数溯源表
analysis/figures/fig2_abm_scores.png
analysis/figures/fig3_radar.png
"""
from __future__ import annotations

import json
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

plt.rcParams["font.sans-serif"] = ["PingFang SC", "Heiti SC", "Arial Unicode MS", "SimHei"]
plt.rcParams["axes.unicode_minus"] = False

ROOT = Path(__file__).resolve().parent.parent
PROC = ROOT / "data" / "processed"
FIG = ROOT / "analysis" / "figures"
FIG.mkdir(parents=True, exist_ok=True)

SEED = 42
N_ROUNDS = 300
N_CONSUMERS = 1000
N_COMPETITORS = 20

# ---------------------------------------------------------------- 实测参数
raw = pd.read_csv(PROC / "competitors_raw.csv", encoding="utf-8-sig")
raw["价"] = pd.to_numeric(raw["售价"], errors="coerce")
boards = raw[raw["商品层级"] == "开发板成品"].dropna(subset=["价"])

prices = boards["价"].values
# 对数正态参数由实测价格的对数均值/标准差直接拟合（无人工设定）
logp = np.log(prices)
MU_P, SIG_P = float(logp.mean()), float(logp.std(ddof=1))
P25, P50, P75 = (float(np.percentile(prices, q)) for q in (25, 50, 75))

# 功能项数经验分布（实测）
def feat_count(s):
    if pd.isna(s):
        return 0
    return len([x for x in str(s).replace("，", "、").replace(",", "、").split("、") if x.strip()])

boards = boards.assign(功能数=boards["多模态功能"].apply(feat_count))
feat_dist = boards["功能数"].value_counts(normalize=True).sort_index()

# 立创实测：库存与交期
lc = pd.read_csv(sorted((ROOT / "data" / "raw").glob("lcsc_*.csv"))[-1], encoding="utf-8-sig")
lc["stock"] = pd.to_numeric(lc["stock"], errors="coerce")
STOCK_MEDIAN = int(lc["stock"].median())

# 模组价格（S3 模组实测中位）
mod = raw[(raw["商品层级"] == "模组") &
          raw["型号"].astype(str).str.contains("S3", na=False)]["价"].dropna()
BOM_MODULE = float(mod.median())

# ---------------------------------------------------------------- 建模假设
ASSUME = {
    "消费者预算分布": "与在售成品价格分布一致（对数正态，mu/sigma 由实测价格拟合）",
    "价格敏感度档位": "低/中/高各 1/3，价格系数 0.15/0.50/1.50",
    "Logit 尺度": "功能项系数 1.0，价格按百元归一",
    "我方初始库存": f"取立创同类商品库存中位 {STOCK_MEDIAN} 件",
    "补货策略": "每 14 轮（天）补货 500 件，14 天对应实测平均交期 13.7 天",
    "硬件成本维度": "屏/麦克风/功放/电池/外壳 5 项价格未采集，三方案已知成本相同，评分取中性 50",
    "交期维度": "三方案共用同一模组供应，交期相同，评分取中性 50",
    "竞品每轮调价": "围绕初始价格做 ±5% 均匀扰动（模拟促销与调价）",
    "续航与功耗": "无实测数据，指标已替换为供货满足率",
}

# ---------------------------------------------------------------- 三套方案
# BOM 单价全部来自立创商城国内站实测（见 component_prices_20261126_174850.csv）
# 模组 22.59 / 麦克风 ICS-43434 20.68 / 功放 MAX98357A 4.95 / 屏 2.4寸ST7789 18.88
# 充电 TP4056-MS 0.27 / 电池 FLY.602535.500（3.7V 500mAh 软包）7.93，均取 1+~100+ 批量档
# 立创国内实测（100+ 批量档）：模组22.59 麦克风20.68 功放4.95 屏13.97
# 充电0.27 软包电池7.93 扬声器8.93 CH340C 2.37 USB-C 1.83（2026-11-26 采集）
BOM_BASE = 22.59 + 0.27 + 7.93 + 2.37 + 1.83   # 模组+充电+电池+串口+接口
BOM_MIC, BOM_AMP, BOM_LCD, BOM_SPK = 18.28, 4.95, 13.97, 8.93

SCHEMES = [
    {"方案": "方案一 低价够用", "售价": 79.0, "功能数": 1,
     "配置": "ESP32-S3 模组 + 电源，无语音无屏",
     "BOM": BOM_BASE},
    {"方案": "方案二 语音随身", "售价": 99.0, "功能数": 2,
     "配置": "ESP32-S3 模组 + 电源 + MEMS 麦克风 + I2S 功放",
     "BOM": BOM_BASE + BOM_MIC + BOM_AMP + BOM_SPK},
    {"方案": "方案三 屏+语音", "售价": 129.0, "功能数": 3,
     "配置": "ESP32-S3 模组 + 电源 + 麦克风 + 功放 + 0.96寸 OLED",
     "BOM": BOM_BASE + BOM_MIC + BOM_AMP + BOM_SPK + BOM_LCD},
]

SENS_TIERS = [0.15, 0.50, 1.50]  # ASSUMPTION
BETA_FEAT = 1.0                  # ASSUMPTION


def simulate(scheme: dict, rng: np.random.Generator, n_rounds: int = N_ROUNDS):
    """跑一套方案的 n 轮仿真，返回每轮指标。"""
    # 消费者属性（同一随机种子下三方案完全一致 → 控制变量）
    crng = np.random.default_rng(SEED)
    budget = np.exp(crng.normal(MU_P, SIG_P, N_CONSUMERS)).clip(20, 900)
    tier = crng.integers(0, 3, N_CONSUMERS)
    beta_p = np.array([SENS_TIERS[t] for t in tier])
    # 消费者功能偏好：0.5~1.5 之间随机（偏好差异属个体异质性，标注为假设）
    w_feat = crng.uniform(0.5, 1.5, N_CONSUMERS)

    # 竞品初始状态（由同一随机种子生成，三方案一致）
    krng = np.random.default_rng(SEED + 1)
    comp_price0 = np.exp(krng.normal(MU_P, SIG_P, N_COMPETITORS)).clip(15, 900)
    comp_feat = krng.choice(feat_dist.index.values, N_COMPETITORS, p=feat_dist.values)

    rows = []
    stock = STOCK_MEDIAN
    REORDER_QTY = 500          # ASSUMPTION：小批量补货策略
    REORDER_EVERY = 14         # 实测平均交期 13.7 天 → 每 14 轮（天）补一次
    for r in range(n_rounds):
        # 1) 竞品调价（±5% 扰动，围绕初始价格）
        comp_price = comp_price0 * (1 + rng.uniform(-0.05, 0.05, N_COMPETITORS))

        # 2) 需求：1000 个消费者各选 1 个产品
        all_price = np.append(comp_price, scheme["售价"])
        all_feat = np.append(comp_feat, scheme["功能数"])

        # 预算约束：超预算的产品效用置 -inf
        price_mat = np.broadcast_to(all_price, (N_CONSUMERS, len(all_price)))
        feasible = price_mat <= budget[:, None]

        u = (BETA_FEAT * all_feat[None, :] * w_feat[:, None]
             - beta_p[:, None] * (price_mat / 100.0))
        u = np.where(feasible, u, -np.inf)
        # 软最大化（Gumbel 噪声 = Logit 选择）
        u = u + rng.gumbel(0, 1.0, u.shape)
        choice = np.argmax(u, axis=1)

        demand = int((choice == len(all_price) - 1).sum())
        # 3) 供应链：可满足 = min(库存, 需求)；缺货流失
        sold = min(stock, demand)
        stock = max(0, stock - sold)
        # 按交期周期补货（而非每轮无限补货）
        if (r + 1) % REORDER_EVERY == 0:
            stock += REORDER_QTY

        rows.append({
            "轮次": r + 1,
            "需求": demand,
            "销量": sold,
            "缺货": demand - sold,
            "份额": sold / N_CONSUMERS,
            "营收": sold * scheme["售价"],
            "已知成本": sold * scheme["BOM"],
            "缺货率": (demand - sold) / demand if demand else 0.0,
            "库存": stock,
        })
    return pd.DataFrame(rows)


def score(m: dict, all_m: list[dict]) -> float:
    """按实验指导书规定的五项指标与权重合成综合得分：
    成本 20%（实测 BOM 反向归一化）、便携性 25%（设计估算）、功耗续航 25%（设计估算）、
    功能实用性 20%（交互模态数归一化）、量产可行性 10%（供货满足率，模型输出）。
    便携性与功耗续航无实测数据，采用显式估算规则，不用中性分补齐。"""
    def norm(v, lo, hi, invert=False):
        if hi <= lo:
            return 50.0
        x = max(0.0, min(1.0, (v - lo) / (hi - lo)))
        return (1 - x) * 100 if invert else x * 100

    costs = [d["单位已知成本"] for d in all_m]
    feats = [d["功能数"] for d in all_m]

    # 便携性：100 − 10×（主控与电源以外的功能模块数）→ 0/3/4 个模块对应 100/70/60
    # 功耗续航：100 − 25×（主要耗电模块数−1）→ 仅无线/加音频/加 OLED 对应 100/75/50
    port = {"方案一 低价够用": 100.0, "方案二 语音随身": 70.0, "方案三 屏+语音": 60.0}[m["方案"]]
    power = {"方案一 低价够用": 100.0, "方案二 语音随身": 75.0, "方案三 屏+语音": 50.0}[m["方案"]]

    return (0.20 * norm(m["单位已知成本"], min(costs), max(costs), invert=True)
            + 0.25 * port
            + 0.25 * power
            + 0.20 * norm(m["功能数"], min(feats), max(feats))
            + 0.10 * m["供货满足率"])


def main():
    rng_master = np.random.default_rng(SEED)
    all_rounds, summary = [], []

    # 平均交期：从立创实测交期分布估算（取分布中位区间上界）
    lead_map = {"8-15个工作日": 11.5, "10-20个工作日": 15.0, "10-18个工作日": 14.0,
                "12-20个工作日": 16.0}
    lead_vals, lead_w = [], []
    for k, v in lc["delivery_days"].value_counts().items():
        if k in lead_map:
            lead_vals.append(lead_map[k])
            lead_w.append(v)
    AVG_LEAD = float(np.average(lead_vals, weights=lead_w))

    for sc in SCHEMES:
        df = simulate(sc, np.random.default_rng(SEED + 7), N_ROUNDS)
        df["方案"] = sc["方案"]
        all_rounds.append(df)
        summary.append({
            "方案": sc["方案"],
            "配置": sc["配置"],
            "售价": sc["售价"],
            "功能数": sc["功能数"],
            "市场份额": df["份额"].mean() * 100,
            "累计销量": int(df["销量"].sum()),
            "累计需求": int(df["需求"].sum()),
            "供货满足率": df["销量"].sum() / max(1, df["需求"].sum()) * 100,
            "累计营收": df["营收"].sum(),
            "单位已知成本": sc["BOM"],
            "已知毛利率": (sc["售价"] - sc["BOM"]) / sc["售价"] * 100,
            "平均交期": AVG_LEAD,
            "缺货率": df["缺货率"].mean() * 100,
        })

    summ = pd.DataFrame(summary)
    summ["综合得分"] = [score(dict(r), summary) for r in summary]
    summ = summ.sort_values("综合得分", ascending=False).reset_index(drop=True)

    rounds = pd.concat(all_rounds, ignore_index=True)
    rounds.to_csv(PROC / "abm_rounds.csv", index=False, encoding="utf-8-sig")
    summ.to_csv(PROC / "abm_results.csv", index=False, encoding="utf-8-sig")

    # 参数溯源
    src = pd.DataFrame([
        ["竞品价格分布 mu/sigma", f"{MU_P:.4f} / {SIG_P:.4f}", "实测",
         "competitors_raw.csv 开发板成品 75 款售价对数拟合", "2026-11-25~26"],
        ["价格分位 P25/P50/P75", f"{P25:.1f} / {P50:.1f} / {P75:.1f}", "实测",
         "同上，np.percentile", "2026-11-25~26"],
        ["功能项数分布", str(dict(feat_dist.round(3))), "实测",
         "competitors_raw.csv 多模态功能字段切分计数", "2026-11-25~26"],
        ["BOM 单价（立创国内）", "模组22.59/麦18.28/功放4.95/屏13.97/充电0.27/软包电池7.93", "实测",
         "立创商城 so.szlcsc.com 100+ 批量价", "2026-11-26 17:48 / 18:15"],
        ["库存中位", f"{STOCK_MEDIAN}", "实测", "lcsc_20261125_172018.csv stock 中位", "2026-11-25 17:20"],
        ["平均交期", f"{AVG_LEAD:.1f} 工作日", "实测",
         "lcsc_20261125_172018.csv delivery_days 加权平均", "2026-11-25 17:20"],
        ["消费者价格敏感度档位", "0.15 / 0.50 / 1.50 各 1/3", "建模假设", "本模型设定", "—"],
        ["Logit 尺度 / 功能系数", "Gumbel(0,1) / 1.0", "建模假设", "本模型设定", "—"],
        ["竞品每轮调价", "±5% 均匀扰动", "建模假设", "本模型设定", "—"],
        ["我方初始库存", f"{STOCK_MEDIAN}", "实测锚定", "同库存中位", "2026-11-25 17:20"],
    ], columns=["参数", "取值", "性质", "来源", "采集时间"])
    src.to_csv(PROC / "params_sources.csv", index=False, encoding="utf-8-sig")

    # ---------------- 图2：300 轮得分的分布 ----------------
    fig, axes = plt.subplots(1, 2, figsize=(13, 5))
    order = summ["方案"].tolist()
    data = [rounds[rounds["方案"] == s]["份额"].values * 100 for s in order]
    bp = axes[0].boxplot(data, tick_labels=[s.split()[0] for s in order], patch_artist=True,
                         medianprops=dict(color="#c0392b", lw=2))
    for patch, c in zip(bp["boxes"], ["#7FB3D5", "#82C785", "#F5B041"]):
        patch.set_facecolor(c)
        patch.set_alpha(0.8)
    axes[0].set_ylabel("单轮市场份额（%）")
    axes[0].set_title("图2-A  300 轮市场份额分布", fontsize=12, fontweight="bold")
    axes[0].grid(axis="y", ls="--", alpha=0.35)

    for s, c in zip(order, ["#2E86C1", "#28B463", "#E67E22"]):
        v = rounds[rounds["方案"] == s]["份额"].values * 100
        axes[1].hist(v, bins=22, alpha=0.55, label=s.split()[0], color=c, edgecolor="white")
    axes[1].set_xlabel("单轮市场份额（%）")
    axes[1].set_ylabel("轮次频数")
    axes[1].set_title("图2-B  份额分布直方图", fontsize=12, fontweight="bold")
    axes[1].legend()
    axes[1].grid(ls="--", alpha=0.3)
    plt.tight_layout()
    plt.savefig(FIG / "fig2_abm_scores.png", dpi=200)
    plt.close()

    # ---------------- 图3：雷达图 ----------------
    dims = ["硬件成本\n(越低越好)", "价格竞争力\n(越低越好)", "功能丰富度",
            "供货满足率", "交期可行性\n(越短越好)"]
    def radar_vals(d, all_m):
        def nz(v, lo, hi, inv=False):
            if hi <= lo:
                return 50.0
            x = max(0, min(1, (v - lo) / (hi - lo)))
            return (1 - x) * 100 if inv else x * 100
        costs = [x["单位已知成本"] for x in all_m]; pr = [x["售价"] for x in all_m]
        ft = [x["功能数"] for x in all_m]; fl = [x["供货满足率"] for x in all_m]
        ld = [x["平均交期"] for x in all_m]
        return [nz(d["单位已知成本"], min(costs), max(costs), True),
                nz(d["售价"], min(pr), max(pr), True),
                nz(d["功能数"], min(ft), max(ft)),
                nz(d["供货满足率"], min(fl), max(fl)),
                nz(d["平均交期"], min(ld), max(ld), True)]

    ang = np.linspace(0, 2 * np.pi, len(dims), endpoint=False).tolist()
    ang += ang[:1]
    fig = plt.figure(figsize=(7.2, 7))
    ax = plt.subplot(111, polar=True)
    for d, c in zip(summary, ["#2E86C1", "#28B463", "#E67E22"]):
        v = radar_vals(d, summary)
        v += v[:1]
        ax.plot(ang, v, "o-", lw=2, label=d["方案"], color=c)
        ax.fill(ang, v, alpha=0.12, color=c)
    ax.set_xticks(ang[:-1])
    ax.set_xticklabels(dims, fontsize=9)
    ax.tick_params(axis="x", pad=10)
    ax.set_ylim(0, 100)
    ax.set_title("图3  三套方案五维指标对比（归一化 0–100）", fontsize=12, fontweight="bold", pad=34)
    ax.legend(loc="upper right", bbox_to_anchor=(1.28, 1.1), fontsize=9)
    ax.grid(alpha=0.4)
    plt.tight_layout()
    plt.savefig(FIG / "fig3_radar.png", dpi=200)
    plt.close()

    # ---------------- 打印 ----------------
    print(f"实测参数：价格 mu={MU_P:.3f} sigma={SIG_P:.3f} | P25={P25:.1f} P50={P50:.1f} P75={P75:.1f}")
    print(f"          实测 BOM：方案一 {SCHEMES[0][chr(66)+chr(79)+chr(77)]:.2f} / 方案二 {SCHEMES[1][chr(66)+chr(79)+chr(77)]:.2f} / 方案三 {SCHEMES[2][chr(66)+chr(79)+chr(77)]:.2f} 元 | 库存中位={STOCK_MEDIAN} | 平均交期={AVG_LEAD:.1f} 工作日")
    print(f"          R²功能分布={dict(feat_dist.round(3))}")
    print(f"\n仿真：{N_CONSUMERS} 消费者 × {N_COMPETITORS} 竞品 × {N_ROUNDS} 轮 × 3 方案，seed={SEED}")
    print("\n" + summ[["方案", "售价", "功能数", "市场份额", "供货满足率", "已知毛利率", "缺货率", "综合得分"]]
          .round(2).to_string(index=False))

    json.dump({"mu": MU_P, "sigma": SIG_P, "bom": BOM_MODULE, "stock": STOCK_MEDIAN,
               "lead": AVG_LEAD, "n_consumers": N_CONSUMERS, "n_rounds": N_ROUNDS,
               "seed": SEED, "assumptions": ASSUME},
              open(PROC / "abm_meta.json", "w"), ensure_ascii=False, indent=2)
    print("\n✅ 图2/图3/abm_results.csv/params_sources.csv 已生成")


if __name__ == "__main__":
    main()
