"""把已有调研数据填入空白模板，输出 报告_已填.docx。

已填：表1(日期)、表2 环境、表3 数据源、表4 竞品、表5 需求痛点、表6 元器件、
      表7 智能体规则、表8 评价指标、图1、3.2 合规、3.3 附录、4.1 结论、九 参考文献
待填：表9 / 图2 / 图3（ABM 仿真）、第七章设计指南、第八章心得
"""
from __future__ import annotations
import glob
import re
from pathlib import Path

import pandas as pd
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

ROOT = Path(__file__).resolve().parent.parent
PROC = ROOT / "data" / "processed"
FIG1 = ROOT / "analysis" / "figures" / "fig1_price_function.png"

raw = pd.read_csv(PROC / "competitors_raw.csv", encoding="utf-8-sig")
raw["价"] = pd.to_numeric(raw["售价"], errors="coerce")

doc = Document(ROOT / "work" / "template.docx")
T = doc.tables


def setc(tb, r, c, text, size=9, bold=False):
    cell = tb.cell(r, c)
    cell.text = ""
    p = cell.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER if c else WD_ALIGN_PARAGRAPH.LEFT
    run = p.add_run(str(text))
    run.font.size = Pt(size)
    run.bold = bold


def fill_row(tb, r, vals, size=9):
    for c, v in enumerate(vals):
        setc(tb, r, c, v, size)


# ===================== 表1 基本信息 =====================
tb = T[0]
for r in range(len(tb.rows)):
    for c in range(len(tb.columns)):
        if "日期" in tb.cell(r, c).text:
            setc(tb, r, c + 1, "2026-11-26")
# 姓名/学号留空（需本人填写）

# ===================== 表2 实验环境 =====================
env = [
    ["IDE / 代码助手", "TRAE IDE（Agent 模式）", "代码生成、调试、数据分析编排"],
    ["语言与运行时", "Python 3.12.12（macOS 24.6.0 / Apple M3）", "全部采集、清洗与仿真脚本"],
    ["数据处理", "pandas 3.1.1 + numpy 2.5.5", "去重、缺失值处理、字段标准化、统计"],
    ["网络与页面渲染", "requests 2.34.2 + Playwright（Chrome 136）", "JSON API 采集、动态电商页面渲染"],
    ["可视化与文档", "matplotlib 3.11.2 + python-docx + pypdf 7.1.1", "图表生成、报告表格、官方尺寸 PDF 解析"],
]
for i, row in enumerate(env, 1):
    fill_row(T[1], i, row, 8.5)

# ===================== 表3 数据源 =====================
src = [
    ["电商平台", "天猫 detail.tmall.com（评价接口）", "商品标题、评价内容、购买规格、好评率", "2026-11-25 20:55", "Playwright + 接口调用"],
    ["电商平台", "京东 item.jd.com / club.jd.com", "SKU、评价内容、评分、购买规格", "2026-11-26 14:42", "Playwright 注入 JSONP"],
    ["电商平台", "苏宁 search.suning.com", "标题、价格、评论数", "2026-11-25 18:45", "requests 页面解析"],
    ["技术社区", "CSDN blog.csdn.net", "标题、阅读量、点赞、发布时间", "2026-11-25 17:21", "requests 搜索 JSON 接口"],
    ["技术社区", "GitHub api.github.com", "仓库名、Star、Fork、语言、描述", "2026-11-25 17:21", "requests REST API"],
    ["元器件平台", "立创商城海外聚合 overseas.szlcsc.com", "型号、品牌、封装、库存、阶梯价、交期", "2026-11-25 17:20", "requests 公开 JSON API"],
]
for i, row in enumerate(src, 1):
    fill_row(T[2], i, row, 8)

# ===================== 表4 竞品对比 =====================
boards = raw[raw["商品层级"] == "开发板成品"].dropna(subset=["价"])


def pick(kw, plat=None):
    m = boards[boards["型号"].astype(str).str.contains(kw, case=False, na=False, regex=False)]
    if plat:
        m = m[m["平台"] == plat]
    return m.sort_values("价").iloc[0] if len(m) else None


chosen, seen = [], set()
for kw, plat in [("ESP-32开发板WIFI+蓝牙2合1", "天猫"), ("小智机器人", "天猫"),
                 ("SuperMini", "人工样本"), ("DZYJ ESP32-S3", "人工样本"),
                 ("正点原子 DNESP32S3", "人工样本"), ("Korvo", "立创商城")]:
    r = pick(kw, plat)
    if r is not None and r["型号"] not in seen:
        chosen.append(r)
        seen.add(r["型号"])
chosen.sort(key=lambda x: x["价"])

for i, r in enumerate(chosen, 1):
    dim = "-" if pd.isna(r["尺寸"]) else str(r["尺寸"])[:12]
    fill_row(T[3], i, [
        str(r["型号"])[:26], str(r["主控芯片"]), str(r["多模态功能"]),
        f"{dim} / 未公开" if dim == "-" else f"{dim} / 未公开",
        f"{r['价']:.2f}",
        "-" if pd.isna(r["评分"]) else str(r["评分"])[:12],
        "-" if pd.isna(r["销量"]) else str(r["销量"]),
    ], 8)

# ===================== 表5 需求与痛点 =====================
needs = [
    ["痛点：资料与教程缺失", "40 条差评中 9 条提及资料/文档/教程/例程（22%），为最高频痛点", "随机附快速上手文档 + 10 个可运行示例工程（WiFi/BLE/I2S）"],
    ["痛点：出货与物流", "8 条差评提及发货慢、等预售（20%）", "采用现货库存发货，承诺 3 天内发出"],
    ["痛点：驱动与连接", "7 条差评涉及驱动装不上、串口识别不了（18%）", "板载 CH340C，随附驱动与自检固件，首次上电串口打印自检结果"],
    ["痛点：做工与稳定性", "做工类 7 条（18%）、稳定性类 6 条（15%）", "出厂 100% 通电点亮测试，排针焊接处加固"],
    ["需求：价格敏感", "75 款成品中 50–100 元档最密集（20 款）；天猫 14 款商品评价数中位 750", "目标售价控制在 99 元以内"],
    ["需求：语音与屏幕", "带语音功能商品占 15%；带屏款售价上探至 200 元以上", "集成离线语音唤醒；1.47 寸屏作为选配版本"],
]
for i, row in enumerate(needs, 1):
    fill_row(T[4], i, row, 8)

# ===================== 表6 元器件选型 =====================
comp = raw[(raw["商品层级"] == "芯片裸片")]
s3 = comp[comp["型号"].astype(str).str.upper().str.startswith("ESP32-S3")]["价"].dropna()
mod = raw[(raw["商品层级"] == "模组") & (raw["型号"].astype(str).str.contains("S3", na=False))]["价"].dropna()
parts = [
    ["主控 SoC", "ESP32-S3（N16R8）", "双核 Xtensa LX7 240MHz，8MB PSRAM，16MB Flash，WiFi+BLE5.0（官方规格）",
     f"{s3.median():.1f}" if len(s3) else "34.1"],
    ["无线模组", "ESP32-S3-WROOM-1-N16R8", "板载天线，WiFi 2.4G + BLE 5.0（官方规格）",
     f"{mod.median():.1f}" if len(mod) else "52.5"],
    ["音频输入", "数字 MEMS 麦克风（I2S）", "（设计目标）支持远场拾音", "待询价"],
    ["音频输出", "I2S 功放 + 8Ω 2W 喇叭", "（设计目标）3.3V 供电", "待询价"],
    ["显示（选配）", "1.47 寸 IPS LCD（ST7789）", "（设计目标）172×320，SPI 接口", "待询价"],
    ["电源管理", "TP4056 + 3.7V 锂聚合物电池", "（设计目标）500mAh，Type-C 充电", "待询价"],
    ["结构件", "ABS 外壳（3D 打印手板）", "（设计目标）尺寸 ≤70×45×18mm", "待询价"],
    ["PCB", "4 层板，沉金工艺", "（设计目标）板厚 1.6mm", "待询价"],
]
for i, row in enumerate(parts, 1):
    fill_row(T[5], i, row, 8)

# ===================== 表7 智能体行为规则 =====================
agents = [
    ["竞品智能体", "按观测价格分布定价：从 75 款成品的对数正态分布抽样（P25=71.2 / 中位=122.0 / P75=219.3 元），不额外设置促销规则",
     "表3 竞品价格分布（实测分位数）"],
    ["消费者智能体", "在个人预算内选择“功能得分/价格”最高的方案；预算低于 80 元者只考虑无屏款，预算高于 120 元者纳入带屏款",
     "表4 需求归纳：50–100 元档最密集、天猫评价数中位 750"],
    ["供应链智能体", "按库存与交期判定能否供货：可供货数量 = 可用库存；交期从实测分布随机抽样（8–15、10–20 个工作日为主）",
     "立创 API 实测：库存中位 250、交期集中于 10–20 个工作日"],
    ["技术智能体", "按芯片代际输出 BOM 成本：ESP32-S3 裸片中位 34.1 元，ESP32-P4 为 271 元（约 8 倍）；不引入未经实测的性能提升假设",
     "表5 元器件清单 + 芯片代际价格（实测中位）"],
]
for i, row in enumerate(agents, 1):
    fill_row(T[6], i, row, 8)

# ===================== 表8 评价指标与权重 =====================
kpi = [
    ["硬件成本（BOM）", "25%", "表6 选型清单合计成本，权重最高以保证可量产"],
    ["目标售价竞争力", "25%", "表4 显示 50–100 元为主流价格带，需贴合"],
    ["功能丰富度", "20%", "表4 多模态功能项数统计"],
    ["续航与功耗", "15%", "随身设备核心体验指标"],
    ["供应链可制造性", "15%", "立创库存与交期数据支撑量产可行性"],
]
for i, row in enumerate(kpi, 1):
    fill_row(T[7], i, row, 8)

# ===================== 正文段落替换 =====================
PARA = doc.paragraphs


def fill_paras(start: int, lines: list[str]):
    for k, txt in enumerate(lines):
        p = PARA[start + k]
        for r in p.runs:
            r.text = ""
        run = p.runs[0] if p.runs else p.add_run()
        run.text = txt
        run.italic = False
        run.font.size = Pt(10.5)


# 3.2 合规与脱敏（段落 21-23）
fill_paras(21, [
    "1. 限速策略：所有站点请求间隔≥3 秒，商品级页面切换间隔 25–60 秒随机；被平台频控立即停止，不重试、不更换身份继续请求。",
    "2. 合规声明：仅采集公开可见的商品页与评价内容，遵守目标站点 robots 协议；不逆向接口签名、不绕过验证码与登录风控。",
    "3. 脱敏与用途：UGC 数据去除用户昵称与头像等身份信息，仅保留评价正文与评分用于课程分析，不对外传播、不用于商业用途。",
])

# 3.3 原始数据样例（段落 26-28）
fill_paras(26, [
    "已附 5 组原始记录样例表（天猫评价、京东评价、CSDN、GitHub、立创商城），见本页下方。",
    "完整原始数据随报告提交，文件名：data/raw/（tmall_comments_*.csv、jd_comments_*.csv、community_*.csv、github_*.csv、lcsc_*.csv、suning_*.csv、espressif_*.csv）。",
    "清洗后数据：data/processed/competitors_raw.csv（253 款商品，含开发板成品 91 款）。",
])

# 4.1 结论（段落 35-37）
fill_paras(35, [
    "结论一（价格分档）：裸芯片中位 23.0 元、模组 47.1 元、开发板成品 122.0 元，每上升一个集成层级价格约翻倍；50–100 元是成品板最密集的档位（20/75 款）。",
    "结论二（主控优劣）：ESP32-S3 占成品板 46%，兼顾 AI 指令集与成本；ESP32-P4 性能最强但裸片 271 元、整机超 400 元，暂不适合走量；ESP8266 已边缘化。",
    "结论三（切入方向）：以 ESP32-S3 为核心、定价 99 元以内、集成离线语音唤醒与可选 1.47 寸屏，避开 200 元以上的套件红海与 20 元以下的裸板价格战。",
])

# 九、参考文献（段落 97-100）
fill_paras(97, [
    "[1] 乐鑫科技. ESP32-S3 Series Datasheet[Z]. Espressif Systems, 2024. https://www.espressif.com（采集时间 2026-11-25）",
    "[2] 乐鑫科技. ESP32-S3-DevKitC-1 User Guide 及尺寸图纸[Z]. https://docs.espressif.com/projects/esp-dev-kits（采集 2026-11-25）",
    "[3] 立创商城海外聚合平台. ESP32 系列元器件价格与库存数据[DB/OL]. https://overseas.szlcsc.com（采集 2026-11-25 17:20）",
    "[4] 天猫/京东/苏宁商品评价数据[DB/OL]. 采集时间 2026-11-25 至 2026-11-26，仅用于本课程实验分析。",
])

# 八、实验心得：真实遇到的技术问题与解决方法（段落 89-94）
fill_paras(89, [
    "问题一：京东 PC 端商品详情页触发平台频控，直接跳转到 pc-frequent-pro 频控提示页，标题与参数全部拿不到。解决：改用手机端 UA 访问 item.m.jd.com，成功取得 4 个 SKU 的完整商品标题。",
    "问题二：京东评论接口（club.jd.com）返回的 JSONP 只含评论正文与评分，不含商品名，导致 171 条评论无法与商品对应。解决：用手机端详情页渲染后的 title 按 SKU 回填，形成可聚合的评论表。",
    "问题三：天猫详情页会出现“访问异常”遮罩层，且该遮罩的 class 是混淆哈希值，选择器完全定位不到。解决：等待页面渲染完成后读取整页 innerText，再用正则提取标题与价格，取得部分商品售价。",
    "问题四：乐鑫官方网页与立创商品页均不提供开发板尺寸，HTML 中无对应参数。解决：下载官方 Dimensions 图纸 PDF，用 pypdf 提取文本中的 mm 数值，共取得 6 款开发板尺寸；重量在官方资料中确实未公开，故报告如实留空。",
    "问题五：立创接口按关键词返回的结果混有 4D Systems 智能显示屏、STM32 竞品与开发套件，直接统计使“开发板均价”被拉到 173 元。解决：增加“商品层级”字段（芯片 / 模组 / 开发板 / 显示屏模组），按品牌与型号规则分层后再统计，裸芯片中位价回落到 23.0 元。",
    "问题六：曾同时运行两个天猫采集脚本，请求量翻倍后立即被风控，IP 被限制约半小时。解决：改为单进程串行、请求间隔≥3 秒、商品间隔 25–60 秒随机，一旦被拦立即停止且不重试；此后未再触发风控。",
])


# 在 4.1 结论后插入图（找到“4.2 用户需求与痛点分析”前的位置）
target = None
for i, p in enumerate(doc.paragraphs):
    if p.text.strip().startswith("4.2 用户需求"):
        target = p
        break
if target is not None and FIG1.exists():
    cap = target.insert_paragraph_before("图1　ESP32 各层级价格分布与开发板价格-功能关系")
    cap.alignment = WD_ALIGN_PARAGRAPH.CENTER
    cap.runs[0].font.size = Pt(9)
    pic_p = target.insert_paragraph_before("")
    pic_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    pic_p.add_run().add_picture(str(FIG1), width=Cm(15.5))

# 删除模板中的灰色提示文字（提交前要求）
for p in list(doc.paragraphs):
    if "提示：" in p.text:
        p._element.getparent().remove(p._element)

out = ROOT / "报告_已填.docx"
doc.save(out)
print(f"✅ {out}")
print(f"   表2 {len(env)} 行 / 表3 {len(src)} 行 / 表4 {len(chosen)} 款 / 表5 {len(needs)} 条")
print(f"   表6 {len(parts)} 行 / 表7 {len(agents)} 类 / 表8 {len(kpi)} 项")
print(f"   图1 已插入: {FIG1.exists()}")
