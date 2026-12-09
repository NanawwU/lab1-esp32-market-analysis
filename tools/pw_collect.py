"""Playwright 直连已登录的常驻 Chrome，拟人化采集天猫评价。

用法： ./venv/bin/python tools/pw_collect.py --keyword "xxx" --port 9225
       ./venv/bin/python tools/pw_collect.py --show-params

拟人化六条：
1. 所有点击走真实鼠标轨迹（分步 move + 元素内随机落点 + down/up），不用 JS click
2. 路径随机：可能只浏览列表不进商品；随机点第 1-4 个；随机先看参数/问大家
3. 停留时间：详情页 90-240s，动作后 1-4s，评价区每屏 2-5s
4. 会话节奏由 session_runner 控制（对数正态间隔）
5. 滚动目标化：滚到元素可见后停住阅读，不固定循环次数
6. 关闭 tab 前先回顶，停留 3-6s
"""
from __future__ import annotations
import argparse, json, random, re, sys, time
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data_100sku" / "raw"
PROFILE = ROOT / "data_100sku" / ".chromium_profile"  # Playwright 持久化登录态

# ── 拟人化参数（整体放慢，动作之间 +2~3 秒，避免"机器节奏"被风控）──
H = {
    "detail_stay_sec": (240, 320),     # 商品页总停留 4-5 分钟（真人会慢慢看）
    "min_round_sec": 240,              # 单轮最短占用 4 分钟
    "action_pause_sec": (2.5, 5.5),    # 动作之间（鼠标从 A 到 B 后，先停一下再动）
    "review_pause_sec": (4.0, 8.0),    # 评价区每滚一屏后的"阅读停顿"（真人气泡阅读慢）
    "scroll_px": (300, 520),           # 单次滚动像素（比真人略短，让他多滚几次）
    "skip_product_prob": 0.12,         # 只浏览列表、不进商品（提高：真人确实常看看就走）
    "look_params_prob": 0.40,          # 先点参数 tab
    "look_qa_prob": 0.35,              # 先看问大家
    "close_stay_sec": (4, 8),          # 关 tab 前停留（看完一个东西不会立刻关）
    "mouse_steps": (12, 36),           # 鼠标移动插值步数（更丝滑更慢）
    "type_delay_ms": (90, 280),        # 逐字输入间隔
    "typo_prob": 0.15,                 # 搜索词打错一个字符再删掉
    "review_load_rounds": 12,          # 评价加载最多轮数
    # ── 新增：犹豫时间（真人在关键决策点会停顿）──
    "hover_product_sec": (2.5, 5.5),   # 搜索页鼠标悬停商品标题（真人"看几秒再点"）
    "after_review_btn_sec": (5.0, 9.0), # 点"查看全部评价"后先等一下，异步加载慢
    "scroll_to_review_sec": (2.0, 4.5), # 商品页滚到评论区后先读一会儿再点
    "home_browse_sec": (3.0, 6.0),     # 进首页后先随便看看再搜索
}

RISK = ["访问异常", "异常访问", "访问存在异常", "请完成验证", "滑动验证", "请拖动"]


# ---------------- 鼠标 ----------------
class HumanMouse:
    """真实鼠标：分步移动 + 元素内随机落点 + 按下/抬起。"""

    def __init__(self, page):
        self.page = page
        self.x = random.uniform(300, 900)
        self.y = random.uniform(200, 500)

    def drift(self):
        """手搭在鼠标上，轻微漂移（同样带真实耗时）。"""
        self.move_to(self.x + random.uniform(-40, 40), self.y + random.uniform(-30, 30))

    def move_to(self, tx, ty):
        """分段移动：每段之间真 sleep 8-22ms，总耗时 150-350ms（steps 参数本身不耗时）。"""
        sx, sy = self.x, self.y
        n = random.randint(9, 15)
        for i in range(1, n + 1):
            t = i / n
            e = t * t * (3 - 2 * t)   # ease-in-out
            x = sx + (tx - sx) * e + random.uniform(-2, 2)
            y = sy + (ty - sy) * e + random.uniform(-2, 2)
            self.page.mouse.move(x, y)
            self.page.wait_for_timeout(random.randint(8, 22))
        self.page.mouse.move(tx, ty)
        self.x, self.y = tx, ty

    def click_xy(self, tx, ty):
        # 先到附近，再精确落点（真人不会一步到位）
        self.move_to(tx + random.uniform(-45, 45), ty + random.uniform(-35, 35))
        self.page.wait_for_timeout(random.randint(120, 380))
        self.move_to(tx, ty)
        self.page.wait_for_timeout(random.randint(80, 260))
        self.page.mouse.down()
        self.page.wait_for_timeout(random.randint(55, 150))
        self.page.mouse.up()

    def click_locator(self, loc, force_scroll=True) -> bool:
        """滚动到可见 → 取框 → 框内随机点 → 真实点击。"""
        try:
            if force_scroll:
                loc.scroll_into_view_if_needed(timeout=8000)
            box = loc.bounding_box()
            if not box:
                return False
            tx = box["x"] + random.uniform(0.25, 0.75) * box["width"]
            ty = box["y"] + random.uniform(0.25, 0.75) * box["height"]
            self.click_xy(tx, ty)
            return True
        except Exception:
            return False


# ---------------- 基础动作 ----------------
def risk_check(page) -> str:
    """检查整个 body，不能只看开头（风控提示在页面中段）。"""
    try:
        t = page.inner_text("body")
    except Exception:
        return ""
    for m in RISK:
        if m in t:
            return m
    return ""


def human_scroll(page, steps=None, pause=None, lo=None, hi=None):
    steps = steps or random.randint(1, 3)
    pause = pause or H["action_pause_sec"]
    lo, hi = lo or H["scroll_px"][0], hi or H["scroll_px"][1]
    for _ in range(steps):
        page.mouse.wheel(0, random.randint(lo, hi))
        page.wait_for_timeout(random.uniform(*pause) * 1000)


def extract_comments(page) -> tuple[str, list[dict]]:
    """提取当前页评价：返回(评价总数, 评论列表)。"""
    data = page.evaluate("""()=>{
      const total=(()=>{const m=document.body.innerText.match(/用户评价[^\\d]{0,8}(\\d+)/);return m?m[1]:"";})();
      const containers=[...document.querySelectorAll('[class*="Comments--"]')].filter(e=>e.querySelector('[class*="Comment--"]'));
      let bestNodes=[];
      for(const c of containers){
        const nodes=[...c.querySelectorAll('[class*="Comment--"]')].filter(e=>{
          const cls=e.getAttribute('class')||'';
          return cls.includes('Comment--') && !cls.includes('Comments--');
        });
        if(nodes.length>bestNodes.length) bestNodes=nodes;
      }
      if(bestNodes.length===0){
        bestNodes=[...document.querySelectorAll('div')].filter(e=>{
          const t=e.innerText||'';
          return t.length>=5 && t.length<400 && /20\\d{2}-\\d{2}-\\d{2}/.test(t) && e.children.length<20;
        });
      }
      const seen=new Set(); const out=[];
      for(const it of bestNodes){
        const text=it.innerText||'';
        const m=text.match(/20\\d{2}[-年]\\d{1,2}[-月]\\d{1,2}日?/);
        let date='';
        if(m){
          const p=m[0].match(/\\d+/g);
          if(p&&p.length>=3) date=p[0]+'-'+String(p[1]).padStart(2,'0')+'-'+String(p[2]).padStart(2,'0');
        }
        let content=m?text.slice(m.index+m[0].length):text;
        content=content.split('\\n').map(s=>s.trim()).filter(Boolean).join(' ');
        content=content.replace(/^[^\\s]*\\*\\*[^\\s]*\\s+/,'');
        content=content.replace(/(\\s+\\d+)+\\s*$/,'');
        content=content.trim().slice(0,300);
        if(content.indexOf('未填写评价')>=0 || content.indexOf('此用户未填写')>=0) continue;
        if(content.length>=5 && !seen.has(content)){seen.add(content); out.push({content,date});}
        if(out.length>=20) break;
      }
      return {total, items:out};
    }""")
    return data.get("total", ""), data.get("items", [])


def type_keyword(page, loc, keyword: str):
    """逐字输入，偶尔打错一个字符再退格。"""
    if random.random() < H["typo_prob"] and len(keyword) > 3:
        i = random.randint(1, len(keyword) - 2)
        wrong = random.choice("qwertyuiopasdfghjklzxcvbnm")
        for ch in keyword[:i]:
            loc.type(ch, delay=random.randint(*H["type_delay_ms"]))
        loc.type(wrong, delay=random.randint(150, 400))
        page.wait_for_timeout(random.randint(300, 900))
        loc.press("Backspace")
        page.wait_for_timeout(random.randint(200, 600))
        for ch in keyword[i:]:
            loc.type(ch, delay=random.randint(*H["type_delay_ms"]))
    else:
        for ch in keyword:
            loc.type(ch, delay=random.randint(*H["type_delay_ms"]))
    page.wait_for_timeout(random.randint(500, 1500))


# ---------------- 主流程 ----------------
def run(keyword: str, port: int = 0, exclude: set[str] | None = None):
    with sync_playwright() as pw:
        # ── 方式 A：launch_persistent_context（默认）──
        #   每次 run 自己起 Chromium，共享 .chromium_profile 持久化登录态
        #   好处：不依赖外部 Chrome、不会跟用户的 Chrome 实例冲突
        #   坏处：首次需要手动登录一次（login_warmup.py）
        # ── 方式 B：connect_over_cdp（port > 0 时走这个）──
        #   连已经跑起来的 Chrome（调试时用）
        if port > 0:
            browser = pw.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
            ctx = browser.contexts[0]
        else:
            PROFILE.mkdir(parents=True, exist_ok=True)
            ctx = pw.chromium.launch_persistent_context(
                str(PROFILE),
                headless=False,
                viewport={"width": 1440, "height": 900},
                user_agent="Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36",
                args=["--disable-blink-features=AutomationControlled", "--no-sandbox"],
            )
            browser = None  # launch_persistent 没有 browser 对象

        # ── 统一关闭：connect_over_cdp 关 browser，launch_persistent 交给 with 块自动关 ──
        def _close():
            if browser is not None:
                try: _close()
                except Exception: pass

        # 选一个列表/首页 tab 作为起点
        home = next((p for p in ctx.pages
                     if "tmall.com" in p.url and "item" not in p.url and "login" not in p.url), None)
        if not home:
            home = ctx.pages[0] if ctx.pages else ctx.new_page()
            try:
                home.goto("https://www.tmall.com", wait_until="domcontentloaded", timeout=40000)
            except Exception:
                pass
        home.bring_to_front()
        # 清掉旧的搜索页/商品页，避免后面误认成新一轮结果
        for p in list(ctx.pages):
            if p != home and ("search" in p.url or "item.htm" in p.url or "s.taobao.com" in p.url):
                try:
                    p.close()
                except Exception:
                    pass

        # ── 加：进首页后先随便浏览一下再搜索（真人不会打开就直接搜）──
        home.wait_for_timeout(random.uniform(*H["home_browse_sec"]) * 1000)
        # 随便滚一屏，"看看首页推荐"
        home.evaluate(f"window.scrollBy(0, {random.randint(300, 600)})")
        home.wait_for_timeout(random.uniform(1.5, 3.0) * 1000)
        home.evaluate("window.scrollTo(0, 0)")
        home.wait_for_timeout(random.uniform(0.8, 1.8) * 1000)

        risk = risk_check(home)
        if risk:
            print(f"⛔ 首页风控「{risk}」", flush=True)
            _close(); return None

        mouse = HumanMouse(home)
        mouse.drift()
        home.wait_for_timeout(random.uniform(0.8, 2.0) * 1000)

        # 1) 搜索框
        inp = home.locator('input[aria-label="请输入搜索文字"]').first
        if inp.count() == 0:
            inp = home.locator('#mq').first
        if not mouse.click_locator(inp):
            print("⚠️ 找不到搜索框", flush=True); _close(); return None
        home.wait_for_timeout(random.uniform(0.4, 1.2) * 1000)
        type_keyword(home, inp, keyword)
        inp.press("Enter")
        # 必须真的进入搜索结果页（同页跳转或新 tab），最多等 12 秒
        search_page = None
        for _ in range(24):
            for p in ctx.pages:
                u = p.url
                if ("search" in u or "s.taobao.com" in u) and "login" not in u:
                    search_page = p
                    break
            if search_page:
                break
            home.wait_for_timeout(500)
        if not search_page:
            # 兜底：点“搜索”按钮
            try:
                btn = home.locator('button:has-text("搜索")').first
                if btn.count() > 0 and btn.is_visible():
                    mouse.click_locator(btn)
                    home.wait_for_timeout(4000)
            except Exception:
                pass
            for p in ctx.pages:
                if "search" in p.url or "s.taobao.com" in p.url:
                    search_page = p
                    break
        if not search_page:
            print("⚠️ 未进入搜索结果页，放弃本轮（不猜测页面）", flush=True)
            _close()
            return []
        search_page.bring_to_front()
        search_page.wait_for_timeout(random.uniform(1.0, 2.5) * 1000)

        if risk_check(search_page):
            print("⛔ 搜索页风控", flush=True); _close(); return None

        # 3) 拟人浏览列表：5-7 屏，每屏停留（滚深才能拿到更多商品）
        human_scroll(search_page, steps=random.randint(5, 7),
                     pause=(2.0, 4.0), lo=280, hi=480)
        search_page.wait_for_timeout(random.uniform(2.5, 5.0) * 1000)

        # 3b) 如果排除太多了，尝试翻到第 2 页
        flipped_page = False
        initial_url = search_page.url
        pagenum_match = re.search(r'pagenum=(\d+)', search_page.url)
        if not pagenum_match and len(exclude) >= 90:  # 门槛提高：90+ 才翻页
            sep = "&" if "?" in search_page.url else "?"
            search_page.goto(search_page.url + sep + "pagenum=2")
            search_page.wait_for_timeout(4000)
            human_scroll(search_page, steps=random.randint(3, 6),
                         pause=(1.5, 3.0), lo=280, hi=480)
            flipped_page = True
            print("  ↪ 翻到第 2 页（排除太多）", flush=True)

        # 4) 18% 概率只看列表就走（真人常有的"看看没买"）
        if random.random() < H["skip_product_prob"]:
            print("  ↪ 本轮只看列表，不进入商品（拟人随机行为）", flush=True)
            search_page.wait_for_timeout(random.uniform(3, 7) * 1000)
            _close()
            return []

        # 5) 提取商品链接：直接用 <a> 自身文本取标题（天猫卡片标题就在 a 里）
        links = search_page.evaluate("""()=>{
          const relRe=/ESP32|ESP8266|开发板|核心板|小智|单片机/i;
          const exclRe=/RP2040|树莓派|Raspberry|STM32|Arduino Uno|ZYNQ|FPGA|STM8/i;
          const seen=new Set(); const out=[];
          for(const a of document.querySelectorAll('a[href*="item.htm"]')){
            const m=(a.href||'').match(/[?&]id=(\\d+)/); if(!m) continue;
            const id=m[1]; if(seen.has(id)) continue;
            const lines=(a.innerText||'').split('\\n').map(s=>s.trim()).filter(Boolean);
            const title=lines[0]||'';
            if(!relRe.test(title)) continue;
            if(exclRe.test(title)) continue;  // 排除非 ESP32
            seen.add(id);
            const sm=(a.innerText||'').match(/([\\d.]+)\\s*万\\+?\\s*人付款|([\\d,]+)\\+?\\s*人付款|(\\d+)\\s*人付款/);
            let sales='0';
            if(sm){ if(sm[1]) sales=String(Math.round(parseFloat(sm[1])*10000)); else if(sm[2]) sales=sm[2].replace(/,/g,''); else if(sm[3]) sales=sm[3]; }
            out.push({href:a.href, id, sales, title:title.slice(0,60)});
          }
          return out;
        }""")

        def sales_num(s):
            m = re.search(r"\d+", s)
            return int(m.group()) if m else 0

        if exclude:
            kept = [l for l in links if l["id"] not in exclude]
            if len(kept) != len(links):
                print(f"  去重：跳过已采过的 {len(links) - len(kept)} 个商品", flush=True)
            links = kept

        print(f"  搜索页: {search_page.url[:60]}", flush=True)
        # 先关掉常见遮挡浮层（AI 筛选提示、优惠券、引导），避免把点击吃掉
        for txt in ("知道了", "我知道了", "下次再说", "暂不", "关闭"):
            try:
                el = search_page.get_by_text(txt, exact=True).first
                if el.count() and el.is_visible():
                    el.click(timeout=1500)
                    search_page.wait_for_timeout(random.randint(300, 700))
                    print(f"  关闭浮层：{txt}", flush=True)
            except Exception:
                pass
        if not links:
            print("  ⚠️ 搜索结果中没有标题相关的商品，放弃本轮（不点推荐位）", flush=True)
            _close()
            return []
        ranked = sorted(links, key=lambda l: sales_num(l["sales"]), reverse=True)
        print(f"  相关商品前5: {[(l['id'], l['sales'], l['title'][:18]) for l in ranked[:5]]}", flush=True)
        # 拟人化：在标题相关的商品里随机挑，但只在销量靠前的那一档里挑
        # （避开销量个位数的冷门商品，那些商品本身就没几条评论，采不到 10 条）
        REL = re.compile(r"esp32|esp8266|开发板|核心板|模组|wroom|单片机", re.I)
        pool = [l for l in links if REL.search(l["title"])] or list(links)
        # 销量门槛：实测销量 <100 的商品总评价基本只有 1-3 条，凑不到 10 条评论。
        # 在列表页就卡掉，不进商品页，避免空跑（进一次商品页要 1 分钟以上）。
        # 销量门槛：翻页后降低到 30，因为翻页本来就是因为 pool 空了
        MIN_SALES = 30 if flipped_page else 100
        pool = [l for l in pool if sales_num(l["sales"]) >= MIN_SALES]
        if not pool:
            print(f"  ↪ 本页相关商品均无（links={len(links)} min_sales={MIN_SALES}），换关键词", flush=True)
            _close()
            return []
        pool.sort(key=lambda l: sales_num(l["sales"]), reverse=True)
        print(f"  pool={len(pool)}  links={len(links)}  exclude={len(exclude)}", flush=True)
        # 关键：不要只选头部 60%，从前 80% 里选，而且随机位置更靠后（偏移 10%-50%）
        # 这样才能抽到不同商品，不会每次都是正点原子、微雪
        top80 = pool[:max(3, int(len(pool) * 0.8))]
        if len(top80) >= 4:
            # 从前部随机取位置：前 20% 偶尔取（20%概率），中后部 80%概率
            if random.random() < 0.2:
                pick_pool = top80[:max(2, len(top80) // 3)]
            else:
                pick_pool = top80[len(top80) // 4:]  # 从 25% 位置往后选
        else:
            pick_pool = top80
        target = random.choice(pick_pool)
        print(f"  选中 id={target['id']} 销量={target['sales']} {target['title'][:24]}", flush=True)

        # ── 加：鼠标先悬停在这个商品上"看几秒标题再决定点不点"──
        try:
            loc = search_page.locator(f'a[href*="id={target["id"]}"]').first
            loc.scroll_into_view_if_needed(timeout=6000)
            box = loc.bounding_box()
            if box:
                mouse.move_to(box["x"] + box["width"] * 0.5,
                              box["y"] + box["height"] * 0.4)
                # 犹豫：真人看到感兴趣的商品会盯几秒
                search_page.wait_for_timeout(random.uniform(*H["hover_product_sec"]) * 1000)
                # 偶尔还会先滚一点（假装在看下面的商品再回来）
                if random.random() < 0.35:
                    search_page.evaluate(f"window.scrollBy(0, {random.randint(120, 280)})")
                    search_page.wait_for_timeout(random.uniform(1.0, 2.5) * 1000)
                    search_page.evaluate(f"window.scrollBy(0, -{random.randint(120, 280)})")
                    search_page.wait_for_timeout(random.uniform(0.8, 1.8) * 1000)
        except Exception:
            pass

        # 6) 点进商品：鼠标先移过去（保留轨迹），用原生 click 保证命中，再全局按 id 找落地页
        prod = None
        for attempt in range(3):
            try:
                # 清掉上一轮点错留下的无关商品页
                for p in list(ctx.pages):
                    if p != search_page and "item.htm" in p.url and target["id"] not in p.url:
                        try:
                            p.close()
                        except Exception:
                            pass
                loc = search_page.locator(f'a[href*="id={target["id"]}"]:visible').first
                if loc.count() == 0:
                    loc = search_page.locator(f'a[href*="id={target["id"]}"]').first
                loc.scroll_into_view_if_needed(timeout=8000)
                search_page.wait_for_timeout(random.randint(500, 1000))
                # 在视口内多点试探，只返回"该点下面确实是目标链接"的坐标
                pos = search_page.evaluate("""(id)=>{
                  const as=[...document.querySelectorAll('a[href*="id='+id+'"]')];
                  for(const a of as){
                    const r=a.getBoundingClientRect();
                    if(r.width<30||r.height<20) continue;
                    const cands=[[r.x+r.width/2,r.y+r.height*0.35],
                                 [r.x+r.width*0.35,r.y+r.height*0.5],
                                 [r.x+r.width*0.65,r.y+r.height*0.5],
                                 [r.x+r.width/2,r.y+r.height*0.65]];
                    for(const c of cands){
                      const x=c[0], y=c[1];
                      if(y<110||y>window.innerHeight-70) continue;
                      const hit=document.elementFromPoint(x,y);
                      if(!hit) continue;
                      const h=hit.closest('a');
                      if(h && (h.href||'').includes(id)) return {x,y};
                    }
                  }
                  return null;
                }""", target["id"])
                if not pos:
                    # 滚到视口中央后再试一次（可能是被吸顶栏或折叠挡住）
                    search_page.evaluate("""(id)=>{
                      const as=[...document.querySelectorAll('a[href*="id='+id+'"]')];
                      const v=as.find(e=>{const r=e.getBoundingClientRect();return r.height>10&&r.width>10;});
                      if(v) v.scrollIntoView({block:'center'});
                    }""", target["id"])
                    search_page.wait_for_timeout(random.randint(700, 1200))
                    pos = search_page.evaluate("""(id)=>{
                      const as=[...document.querySelectorAll('a[href*="id='+id+'"]')];
                      for(const a of as){
                        const r=a.getBoundingClientRect();
                        if(r.width<30||r.height<20) continue;
                        const cands=[[r.x+r.width/2,r.y+r.height*0.35],
                                     [r.x+r.width*0.35,r.y+r.height*0.5],
                                     [r.x+r.width*0.65,r.y+r.height*0.5],
                                     [r.x+r.width/2,r.y+r.height*0.65]];
                        for(const c of cands){
                          const x=c[0], y=c[1];
                          if(y<110||y>window.innerHeight-70) continue;
                          const hit=document.elementFromPoint(x,y);
                          if(!hit) continue;
                          const h=hit.closest('a');
                          if(h && (h.href||'').includes(id)) return {x,y};
                        }
                      }
                      return null;
                    }""", target["id"])
                if not pos:
                    print(f"  重试 {attempt+1}：目标卡片被浮层遮挡或不在视口，改用元素点击", flush=True)
                    loc.click(timeout=8000)
                    search_page.wait_for_timeout(random.randint(4000, 7000))
                    prod = next((p for p in ctx.pages if target["id"] in p.url), None)
                    if not prod and target["id"] in search_page.url:
                        prod = search_page
                    if prod:
                        break
                    continue
                cx = pos["x"] + random.uniform(-5, 5)
                cy = pos["y"] + random.uniform(-4, 4)
                # 偏移后二次校验，不通过就退回已验证点
                hit_ok = search_page.evaluate("""([id,x,y])=>{
                  const el=document.elementFromPoint(x,y);
                  if(!el) return false;
                  const a=el.closest('a');
                  return !!(a && (a.href||'').includes(id));
                }""", [target["id"], cx, cy])
                if not hit_ok:
                    cx, cy = pos["x"], pos["y"]
                mouse.click_xy(cx, cy)
                search_page.wait_for_timeout(random.randint(4000, 7000))
                prod = next((p for p in ctx.pages if target["id"] in p.url), None)
                if not prod and target["id"] in search_page.url:
                    prod = search_page
                if not prod:
                    # 坐标没生效（可能被浮层拦截），同一位置补一次原生点击
                    print(f"  重试 {attempt+1}：坐标未生效，改用元素点击", flush=True)
                    try:
                        loc.click(timeout=8000)
                        search_page.wait_for_timeout(random.randint(4000, 7000))
                        prod = next((p for p in ctx.pages if target["id"] in p.url), None)
                        if not prod and target["id"] in search_page.url:
                            prod = search_page
                    except Exception as e2:
                        print(f"    元素点击也失败：{type(e2).__name__}", flush=True)
                if prod:
                    break
                print(f"  重试 {attempt+1}：仍未落到目标，当前页 {search_page.url[:45]}", flush=True)
            except Exception as e:
                print(f"  重试 {attempt+1}：{type(e).__name__}", flush=True)
                search_page.wait_for_timeout(1000)
        if prod is None:
            print("  ⚠️ 3 次点击均未命中目标商品，放弃本轮", flush=True)
            _close()
            return []
        try:
            prod.wait_for_load_state("domcontentloaded", timeout=30000)
        except Exception as e:
            print(f"  ⚠️ 商品页加载未完成（{type(e).__name__}），继续尝试", flush=True)
        prod.wait_for_timeout(random.uniform(3.5, 7.0) * 1000)
        prod.bring_to_front()

        # 关掉坐标点击误开的无关商品页（如推荐位的帽子/挂绳），只留目标页
        for p in list(ctx.pages):
            if p != prod and "item.htm" in p.url and target["id"] not in p.url:
                try:
                    p.close()
                except Exception:
                    pass

        risk = risk_check(prod)
        if risk:
            print(f"⛔ 商品页风控「{risk}」", flush=True)
            _close(); return None

        title = prod.title()
        # 标题必须与主题相关，否则丢弃（防止采到首页推荐的美妆等无关商品）
        if not any(k in title for k in ["ESP32", "ESP8266", "开发板", "核心板", "单片机", "小智"]):
            print(f"  ⚠️ 商品与主题不符「{title[:28]}」，丢弃本轮", flush=True)
            try:
                prod.close()
            except Exception:
                pass
            _close()
            return []
        start = time.time()
        budget = random.uniform(*H["detail_stay_sec"])
        pmouse = HumanMouse(prod)
        pmouse.drift()

        # 7) 先看看：主图 / 参数 / 问大家（顺序随机，像真人）
        pmouse.move_to(random.uniform(400, 900), random.uniform(300, 600))
        human_scroll(prod, steps=random.randint(2, 4), pause=H["action_pause_sec"])

        if random.random() < H["look_params_prob"]:
            try:
                tab = prod.locator('text=参数').first
                if tab.count() > 0:
                    mouse.click_locator(tab)
                    prod.wait_for_timeout(random.uniform(2.5, 5.0) * 1000)
                    human_scroll(prod, steps=1, pause=H["action_pause_sec"])
            except Exception:
                pass

        if random.random() < H["look_qa_prob"]:
            try:
                qa = prod.locator('text=问大家').first
                if qa.count() > 0:
                    mouse.click_locator(qa)
                    prod.wait_for_timeout(random.uniform(2.0, 4.5) * 1000)
            except Exception:
                pass

        # 8) 滚到评价区：滚到"用户评价"可见就停（目标化，不是固定 16 轮）
        found = False
        for _ in range(14):
            human_scroll(prod, steps=1, pause=H["action_pause_sec"], lo=260, hi=420)
            if prod.evaluate("()=>document.body.innerText.includes('用户评价')"):
                found = True
                break
            if time.time() - start > budget:
                break
        prod.wait_for_timeout(random.uniform(*H["scroll_to_review_sec"]) * 1000)
        if not found:
            print("  ↪ 未滚到评价区，商品本身无评价（快速退出，不补足停留）", flush=True)
            try: prod.close()
            except Exception: pass
            _close()
            return []

        # 9) 点「查看全部评价」（真实鼠标）
        # 关键：必须点 ShowButton 那个内层按钮；text=查看全部评价 的 .first 命中的是
        # 外层 footer 包裹层，点中心落在空白处，评论不会展开（实测 2 条 → 12 条）
        clicked_all = False
        try:
            btn = prod.locator('[class*="ShowButton"]').first
            if btn.count() == 0:
                btn = prod.locator('text=查看全部评价').last
            if btn.count() > 0 and btn.is_visible():
                clicked_all = pmouse.click_locator(btn)
        except Exception:
            pass
        if not clicked_all:
            try:
                btn = prod.locator('text=查看全部').last
                if btn.count() > 0 and btn.is_visible():
                    clicked_all = pmouse.click_locator(btn)
            except Exception:
                pass
        prod.wait_for_timeout(random.uniform(*H["after_review_btn_sec"]) * 1000)
        print(f"  查看全部评价：{'已点击' if clicked_all else '未找到按钮'}", flush=True)

        # 展开后评论是异步加载的，必须等条数稳定再提取。
        # （实测同一个商品：展开立即取只拿到 2 条，等稳定后是 19 条）
        prev = -1
        for _ in range(7):
            _, cur = extract_comments(prod)
            if len(cur) >= 10 or (len(cur) == prev and prev > 0):
                break
            prev = len(cur)
            prod.wait_for_timeout(random.uniform(2.5, 4.0) * 1000)  # 轮询也放慢

        # 评论数门槛：总评价不足 10 条的商品无法满足"每 SKU 10 条"，直接跳过换下一个
        # （只跳过，不补足停留；total 解析不到时不筛，按原流程走）
        total0, _ = extract_comments(prod)
        if total0.isdigit() and int(total0) < 10:
            print(f"  ↪ 总评价仅 {total0} 条，不足 10，跳过该商品", flush=True)
            try:
                prod.close()
            except Exception:
                pass
            _close()
            return []

        # 10) 评价区滚动加载：每轮滚一屏 + 阅读停顿，连续 2 轮不增长就停
        last, stall = -1, 0
        for _ in range(H["review_load_rounds"]):
            _, items = extract_comments(prod)
            if len(items) >= 10:
                break
            if len(items) == last:
                stall += 1
                if stall >= 3:
                    break
            else:
                stall = 0
            last = len(items)
            human_scroll(prod, steps=1, pause=H["review_pause_sec"], lo=280, hi=460)
            # 同时尝试评论容器内滚动
            try:
                prod.evaluate("""()=>{
                  const c=[...document.querySelectorAll('[class*="Comments--"]')].find(e=>e.querySelector('[class*="Comment--"]'));
                  if(c){let el=c;while(el&&el!==document.body){const s=getComputedStyle(el);if((s.overflowY==='auto'||s.overflowY==='scroll')&&el.scrollHeight>el.clientHeight+20){el.scrollTop+=400;break;}el=el.parentElement;}}
                }""")
            except Exception:
                pass

        total, items = extract_comments(prod)
        items = list(items)
        # 10b) 同页不足 10 条时翻页继续累积（天猫评价区分页，每页一屏）
        if len(items) < 10:
            seen = {it["content"] for it in items}
            for pg in range(1, 6):
                if not click_next_page(prod, pmouse):
                    print("  ↪ 未找到可用的下一页按钮，停止翻页", flush=True)
                    break
                prod.wait_for_timeout(random.uniform(2.5, 4.5) * 1000)
                t2, more = extract_comments(prod)
                if t2:
                    total = t2
                added = 0
                for it in more:
                    if it["content"] in seen:
                        continue
                    seen.add(it["content"])
                    items.append(it)
                    added += 1
                print(f"  翻页 {pg}：新增 {added} 条，累计 {len(items)} 条", flush=True)
                if len(items) >= 10 or added == 0:
                    break

        if len(items) == 0:
            print(f"  ↪ 评价总数={total} 实际可采 0 条（快速退出，不补足停留）", flush=True)
            try: prod.close()
            except Exception: pass
            _close()
            return []
        items = items[:10]
        print(f"  评价总数={total} 采到={len(items)} 标题={title[:30]}", flush=True)
        for it in items[:3]:
            print(f"    - {it['date']} {it['content'][:40]}", flush=True)

        rows = [{
            "平台": "天猫", "商品标题": title, "商品链接": prod.url,
            "评论总数": total, "评论内容": it["content"], "评论时间": it["date"],
            "负面": any(k in it["content"] for k in ["差", "坏", "不行", "假", "坑", "退", "问题", "故障", "失望", "垃圾"]),
            "采集时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "采集方式": "Playwright(同窗口已登录) + 拟人鼠标/滚动",
        } for it in items]

        # 11) 关 tab 前：回顶 + 停留（像真人看完退出）
        try:
            prod.evaluate("window.scrollTo({top:0,behavior:'smooth'})")
            prod.wait_for_timeout(random.uniform(*H["close_stay_sec"]) * 1000)
            prod.close()
        except Exception:
            pass

        _close()
        return rows


def click_next_page(prod, mouse) -> bool:
    """点评价区分页的「下一页」。命中则返回 True。"""
    sels = [
        '[class*="agination"] a:has-text("下一页")',
        '[class*="agination"] [class*="next"]:not([disabled])',
        'a:has-text("下一页")',
        'button:has-text("下一页")',
        '[class*="agination"] li:last-child a',
        '[class*="agination"] a:last-child',
    ]
    for sel in sels:
        try:
            loc = prod.locator(sel).last
            if loc.count() > 0 and loc.is_visible():
                if mouse.click_locator(loc):
                    print(f"  翻页控件：{sel}", flush=True)
                    return True
        except Exception:
            pass
    return False


def show_params():
    print("拟人化参数：")
    for k, v in H.items():
        print(f"  {k:22s} = {v}")
    print("\n风控标记:", RISK)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keyword")
    ap.add_argument("--port", type=int, default=0,
                    help="CDP 端口（0=launch_persistent，推荐；>0=连已有 Chrome）")
    ap.add_argument("--exclude-ids", default="", help="逗号分隔，已采过的商品 id，跳过")
    ap.add_argument("--show-params", action="store_true")
    a = ap.parse_args()
    if a.show_params:
        show_params(); return
    if not a.keyword:
        ap.error("--keyword 必填")
    _t0 = time.time()
    exclude = {s.strip() for s in a.exclude_ids.split(",") if s.strip()}
    # 自动从 RAW 目录读已采 SKU（不传 --exclude-ids 也能跳过）
    for rawf in RAW.glob("tmall_search_*.json"):
        try:
            d = json.loads(rawf.read_text())
            if isinstance(d, list):
                for item in d:
                    if isinstance(item, dict):
                        link = item.get("商品链接", "")
                        m = re.search(r"[?&]id=(\d+)", link)
                        if m: exclude.add(m.group(1))
        except Exception:
            pass
    if exclude:
        print(f"已采过 {len(exclude)} 个商品 ID，搜索时自动跳过", flush=True)
    rows = run(a.keyword, a.port, exclude)
    # 单轮不足 3 分钟就补足（观测节奏，避免 30 秒一轮像脚本）
    # 但 run() 返回空列表说明商品本身无评价，快速退出不补足
    used = time.time() - _t0
    if rows and used < H["min_round_sec"]:
        pad = H["min_round_sec"] - used
        print(f"  补足停留 {pad:.0f}s（单轮不少于 {H['min_round_sec']}s）", flush=True)
        time.sleep(pad)
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"tmall_search_{datetime.now():%Y%m%d_%H%M%S}.json"
    out.write_text(json.dumps(rows or [], ensure_ascii=False, indent=2), encoding="utf-8")
    if rows:
        print(f"✅ {out}  {len(rows)} 条", flush=True)
    else:
        print(f"⚠️ {out}  0 条", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
