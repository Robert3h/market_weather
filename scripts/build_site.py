"""讀 data/*.csv，產生一頁靜態儀表板 website/index.html。

只用 Python 內建功能。執行方式：
    python -I scripts/build_site.py

晴雨規則是【草案】，集中在 judge_day()，要改規則只改那裡。
"""
import bisect
import csv
import re
import datetime as dt
import html
import json
import math
import statistics
import sys
import unicodedata
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT = ROOT / "website" / "index.html"
SERIES_DIR = ROOT / "website" / "series"   # 每個指標的完整歷史，點開時才載入

# 網頁的 JS、CSS 放在 scripts/site/，一種功能一個檔（2026-12-25 從這支程式拆出來）。這裡讀進來，照舊直接寫進每一頁。
# 顏色照舊寫深色的色碼，themed() 會換成 CSS 變數。
SITE_SRC = Path(__file__).resolve().parent / "site"


def js(name):
    return "\n" + (SITE_SRC / name).read_text(encoding="utf-8")


def css(name):
    return (SITE_SRC / name).read_text(encoding="utf-8").rstrip("\n")


SPARK_DAYS = 63      # 小走勢圖：約 3 個月的交易日
CALENDAR_WEEKS = 6   # 天氣日曆：最近幾週（一列一週，一～五；2026-11-30 從「30 格、一列 10 格」改）
HISTORY_DAYS = 400   # 晴雨只算最近這麼多個台股交易日（日曆、連續天數夠用）
TPE = dt.timezone(dt.timedelta(hours=8))   # 一律用台灣時間（GitHub Actions 的機器是 UTC）
YIELDS = ("us10y", "tw10y")
# 走勢圖虛線改成「期間平均（交易日）」的指標：pct＝比平均差幾 %（量），diff＝差幾個百分點（比率）
# 2026-12-04 Robert：成交金額、選擇權 P/C 比用平均；融資餘額是存量，維持跟起點比（看增減）
AVG_MODE = {"turnover_all": "pct", "pcr": "diff"}
SERIES_EXTRA = {}   # 走勢檔多帶的資料（例：成交金額的上市 a、上櫃 b），build() 時填
STACK_COLORS = ("#7fa7d9", "#d97757")
# 三大法人累計線（2026-12-05）：代號（走勢檔裡的欄位，sum＝三個加總）、名稱、顏色（避開紅綠，紅綠留給漲跌）
FLOW_LINES = [("c", "外資", "#7fa7d9"), ("t", "投信", "#e0a95a"), ("s", "自營商", "#5fc4b8"), ("sum", "三大法人合計", "#ecebe6")]
# 上市＋上櫃合計的指標 → (上市代號, 上櫃代號)。合計只算兩邊都有的日子；切到「上市」「上櫃」時讀各自完整的走勢檔（上市融資 2001 起、上櫃 2007 起）
PARTS = {"turnover_all": ("turnover", "turnover_otc"), "margin_all": ("margin", "margin_otc")}   # 堆疊面積：上市（藍）、上櫃（橘）
LISTED_LATE = ("spcx",)   # 真的是新上市；其他資料不滿一年的（例如台股籌碼還在補歷史）寫「有資料以來」
SUFFIX = {"txf_foreign": " 口", "us_spread": "%", "us10y": "%", "tw10y": "%", "turnover_all": " 億", "margin_all": " 億", "pcr": "%", "inst": " 億"}   # 走勢圖、比較圖數字後面加的單位   # 殖利率：顯示成 %，漲跌用「個百分點」（2026-11-24 加台債）
DIGITS = {"txf_foreign": 0, "us_spread": 2, "taiex": 2, "otc": 2, "txn": 0, "spx": 2, "dji": 2, "ixic": 2, "2330": 1, "vix": 2, "vixts": 2, "turnover_all": 0, "pcr": 1, "inst": 1, "margin_all": 0, "turnover": 0, "turnover_otc": 0, "margin": 0, "margin_otc": 0, "us10y": 3, "tw10y": 3, "usdtwd": 3, "2330_pe": 2, "tsm_pe": 2, "nvda_pe": 2, "tsla_pe": 2, "gold": 1, "btc": 0}   # 走勢圖數字的小數位

UP, DN, FLAT = "#ef6a5f", "#3fb27f", "#a7a59e"   # 紅漲綠跌（台股習慣），風向組用灰色
WEATHER = {
    "晴": {"color": "#d97757", "cell": "#d97757"},
    "陰": {"color": "#a7a59e", "cell": "#3a3d44"},
    "雨": {"color": "#6b9bf0", "cell": "#3d6fd1"},
}

# (代號, 名稱, 副標, 組別, 顯示方式)  顯示方式：price＝漲跌用 %，point＝漲跌用點數、不上紅綠
GROUP_IDS = {"台股": "list", "美股": "us", "風向": "wind", "台股籌碼": "chips", "其他資產": "other"}
ROWS = [
    ("taiex", "加權指數", "TAIEX", "台股", "price"),
    ("otc", "櫃買指數", "TPEx · 上櫃股票", "台股", "price"),   # 2026-11-24 加（櫃買中心）
    ("txn", "台指期夜盤", "TX 近月 · 前一晚 15:00～05:00 · 漲跌和前一天結算比", "台股", "price"),   # 2026-11-27 加（期交所）
    ("0050", "元大台灣 50", "0050 · 台灣市值前 50 大公司的 ETF", "台股", "price"),   # 2026-12-24 加（Robert）
    ("2330", "台積電", "2330", "台股", "price"),
    ("spx", "標普 500", "S&P 500", "美股", "price"),
    ("dji", "道瓊工業", "DJIA", "美股", "price"),                 # 2026-11-24 加
    ("ixic", "那斯達克綜合", "Nasdaq Composite", "美股", "price"),   # 2026-11-24 加（QQQ 是那斯達克 100）
    ("qqq", "那斯達克 100", "QQQ", "美股", "price"),
    ("sox", "費城半導體指數", "SOX", "美股", "price"),   # 2026-11-23 加：觀察名單
    ("smh", "半導體 ETF", "SMH", "美股", "price"),       # 2026-11-23 改名：SMH 追蹤 MVIS 半導體指數，不是費城半導體（SOX）
    ("nvda", "輝達", "NVDA", "美股", "price"),            # 2026-11-23 加：觀察名單
    ("tsm", "台積電 ADR", "TSM", "美股", "price"),
    ("tsla", "特斯拉", "TSLA", "美股", "price"),                 # 2026-11-29 加：Robert 喜歡的公司
    ("spcx", "SpaceX", "SPCX · 2026-06-12 上市", "美股", "price"),   # 2026-11-29 加：上市不到一年，年線、52 週高低還不完整
    ("brkb", "波克夏 B 股", "BRK.B · Berkshire Hathaway", "美股", "price"),   # 2026-12-24 加（Robert）。不放本益比：財報盈餘含持股的未實現損益，本益比會失真
    ("vix", "VIX 恐慌指數", "20 以下算平靜", "風向", "point"),
    # 2026-12-01 加（Robert：看市場情緒）：VIX ÷ VIX3M。平常短期比長期低（< 1）；> 1＝眼前的恐慌高過 3 個月後，通常只在急跌時出現
    ("vixts", "VIX 期限結構", "VIX ÷ VIX3M · 大於 1＝短期恐慌高過長期", "風向", "point"),
    ("hyg", "高收益債 ETF", "HYG · 財務較弱公司的債券 · 價格不含配息", "風向", "price"),   # 2026-12-24 加（Robert）：看信用風險
    ("us10y", "美債 10 年殖利率", "US10Y · 漲跌用 bp（1 bp＝0.01 個百分點）", "風向", "bp"),   # 2026-12-01：利率漲跌改用 bp（業界慣例）
    ("us_spread", "美債 10−2 年利差", "10 年減 2 年殖利率 · 美國財政部 · 小於 0＝倒掛 · 漲跌用 bp", "風向", "bp"),   # 2026-12-06 加
    ("tw10y", "台債 10 年殖利率", "指標公債 · 櫃買中心 · 沒成交的日子官方沿用前一筆 · 漲跌用 bp", "風向", "bp"),   # 2026-11-24 加
    ("usdtwd", "美元兌台幣", "USD/TWD", "風向", "point"),
    # 台股籌碼（2026-12-04 Robert）：vol＝漲跌用 %，但不上紅綠（量變大、融資增加不是單純的好或壞）
    # 2026-12-04 Robert：「上櫃通常也會一起看交易量，可以選擇上市＋上櫃堆起來」→ 磚塊、列表顯示合計；走勢圖可切上市＋上櫃（堆疊）｜上市｜上櫃
    ("turnover_all", "成交金額", "上市＋上櫃 · 證交所、櫃買中心 · 億元", "台股籌碼", "vol"),
    # 賣權未平倉 ÷ 買權未平倉（期交所）。只寫數字，不寫「高＝支撐強」這類解讀（台灣說法很多、常互相矛盾）
    # 融資餘額（證交所）：散戶借錢買股票的總額。增減用「億」，不上紅綠
    # 2026-12-04 Robert：「融資餘額也可以像交易量，預設上市＋上櫃，但又可以選擇單獨上市／上櫃」（上櫃 2007 年起）
    ("margin_all", "融資餘額", "上市＋上櫃 · 證交所、櫃買中心 · 借錢買股票的總額", "台股籌碼", "point"),
    ("pcr", "選擇權 P/C 比", "台指選擇權 · 未平倉量 · 期交所 · 漲跌用個百分點", "台股籌碼", "point"),
    ("txf_foreign", "外資期貨未平倉", "外資及陸資 · 台指期多空未平倉口數淨額 · 期交所 · 負＝淨空單", "台股籌碼", "point"),   # 2026-12-06 加
    # 2026-12-05 Robert：「外資累計買賣超」；三大法人都上網站。flow＝每天的買賣超（有正有負），磚塊寫今天外資，走勢圖畫累計
    ("inst", "外資買賣超", "上市 · 證交所 · 走勢圖看累計，可加投信、自營商 · 億元", "台股籌碼", "flow"),
    ("gold", "黃金", "紐約期貨 · 美元／盎司", "其他資產", "price"),   # 2026-11-22 加：只看走勢，和其他資產比較
    ("btc", "比特幣", "BTC · 美元 · 週末也交易", "其他資產", "price"),
]
SOURCES_TEXT = "證交所（台股、上市成交金額、融資餘額、三大法人買賣超）、櫃買中心（櫃買指數、上櫃成交金額、上櫃融資餘額、台債 10 年）、期交所（台指期夜盤、選擇權 P/C 比、外資台指期未平倉）、Yahoo Finance（美股、VIX、高收益債、美債、匯率、黃金、比特幣）、Robert Shiller（標普 500 盈餘）、美國財政部（美債 10 年減 2 年利差）、國發會（景氣燈號，政府資料開放平台）"

# 指標旁的小國旗（2026-12-01 Robert：「標記一下是屬於台股還是美股」）：圖和右上角漲跌顏色切換的國旗同一組
FLAG_SVG = {"tw": ("台灣", '<svg viewBox="0 0 30 20" aria-hidden="true"><rect width="30" height="20" fill="#e8112d"/><rect width="15" height="10" fill="#0a2a8c"/><polygon points="7.50,1.40 8.06,2.92 9.30,1.88 9.02,3.48 10.62,3.20 9.58,4.44 11.10,5.00 9.58,5.56 10.62,6.80 9.02,6.52 9.30,8.12 8.06,7.08 7.50,8.60 6.94,7.08 5.70,8.12 5.98,6.52 4.38,6.80 5.42,5.56 3.90,5.00 5.42,4.44 4.38,3.20 5.98,3.48 5.70,1.88 6.94,2.92" fill="#fff"/><circle cx="7.5" cy="5" r="2.05" fill="#0a2a8c"/><circle cx="7.5" cy="5" r="1.75" fill="#fff"/></svg>'),
            "us": ("美國", '<svg viewBox="0 0 30 20" aria-hidden="true"><rect width="30" height="20" fill="#fff"/><rect y="0.000" width="30" height="1.538" fill="#b31942"/><rect y="3.077" width="30" height="1.538" fill="#b31942"/><rect y="6.154" width="30" height="1.538" fill="#b31942"/><rect y="9.231" width="30" height="1.538" fill="#b31942"/><rect y="12.308" width="30" height="1.538" fill="#b31942"/><rect y="15.385" width="30" height="1.538" fill="#b31942"/><rect y="18.462" width="30" height="1.538" fill="#b31942"/><rect width="12" height="10.769" fill="#0a3161"/><circle cx="1.4" cy="1.30" r=".45" fill="#fff"/><circle cx="3.8" cy="1.30" r=".45" fill="#fff"/><circle cx="6.2" cy="1.30" r=".45" fill="#fff"/><circle cx="8.6" cy="1.30" r=".45" fill="#fff"/><circle cx="11.0" cy="1.30" r=".45" fill="#fff"/><circle cx="2.6" cy="3.05" r=".45" fill="#fff"/><circle cx="5.0" cy="3.05" r=".45" fill="#fff"/><circle cx="7.4" cy="3.05" r=".45" fill="#fff"/><circle cx="9.8" cy="3.05" r=".45" fill="#fff"/><circle cx="1.4" cy="4.80" r=".45" fill="#fff"/><circle cx="3.8" cy="4.80" r=".45" fill="#fff"/><circle cx="6.2" cy="4.80" r=".45" fill="#fff"/><circle cx="8.6" cy="4.80" r=".45" fill="#fff"/><circle cx="11.0" cy="4.80" r=".45" fill="#fff"/><circle cx="2.6" cy="6.55" r=".45" fill="#fff"/><circle cx="5.0" cy="6.55" r=".45" fill="#fff"/><circle cx="7.4" cy="6.55" r=".45" fill="#fff"/><circle cx="9.8" cy="6.55" r=".45" fill="#fff"/><circle cx="1.4" cy="8.30" r=".45" fill="#fff"/><circle cx="3.8" cy="8.30" r=".45" fill="#fff"/><circle cx="6.2" cy="8.30" r=".45" fill="#fff"/><circle cx="8.6" cy="8.30" r=".45" fill="#fff"/><circle cx="11.0" cy="8.30" r=".45" fill="#fff"/><circle cx="2.6" cy="10.05" r=".45" fill="#fff"/><circle cx="5.0" cy="10.05" r=".45" fill="#fff"/><circle cx="7.4" cy="10.05" r=".45" fill="#fff"/><circle cx="9.8" cy="10.05" r=".45" fill="#fff"/></svg>')}
COUNTRY = {**dict.fromkeys(["taiex", "otc", "txn", "0050", "2330", "tw10y", "ndc", "turnover_all", "pcr", "margin_all", "inst", "txf_foreign"], "tw"),
           **dict.fromkeys(["spx", "dji", "ixic", "qqq", "sox", "smh", "nvda", "tsm", "tsla", "spcx", "brkb", "hyg", "vix", "vixts", "us10y", "us_spread"], "us"),
           "usdtwd": "us tw"}   # 黃金、比特幣是全球市場，不放


def flags(code):
    f = "".join(f'<span class="mf" role="img" aria-label="{FLAG_SVG[c][0]}" title="{FLAG_SVG[c][0]}">{FLAG_SVG[c][1]}</span>'
                for c in COUNTRY.get(code, "").split())
    return f'<span class="mfs">{f}</span>' if f else ""

# 國發會景氣對策信號：燈號 → (顏色, 分數範圍)。顏色從冷到熱，和國發會圖一樣藍→綠→紅
NDC_LIGHTS = [("藍", "#3d6fd1", "9–16"), ("黃藍", "#8fb8e8", "17–22"), ("綠", "#3fb380", "23–31"),
              ("黃紅", "#f0a03c", "32–37"), ("紅", "#e5484d", "38–45")]
NDC_RANGES = [("1Y", "1年"), ("3Y", "3年"), ("5Y", "5年"), ("10Y", "10年"), ("20Y", "20年"), ("MAX", "最長")]
NDC_LEAD, NDC_COIN = "#ecebe6", "#7fa7d9"   # 領先、同時指標（不含趨勢）線的顏色


# ---------- 讀資料 ----------
def load(code):
    path = DATA_DIR / f"{code}.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return [(r["date"], float(r["close"])) for r in csv.DictReader(f)]


def pct(series, i):
    """第 i 天相對前一天的漲跌幅（%）"""
    return (series[i][1] / series[i - 1][1] - 1) * 100


def last_before(series, date):
    """series 裡日期 < date 的最後一筆索引（台股某天對應的『前一晚美股』）"""
    i = bisect.bisect_left(series, (date,)) - 1
    return i if i >= 0 else None


# ---------- 晴雨規則【草案】 ----------
# 2026-11-25 Robert 選 (乙)：先看漲跌，VIX 高於 25 只「降一級」（原本是一律算雨，11/24 台股漲 8.99% 也變雨）。
RULE_TEXT = "收紅＝晴、跌超過 1%＝雨、其他＝陰；VIX 高於 25 降一級（晴→陰、陰→雨），VIX 20～25 時晴最多算陰"


def vix_adjust(base, vix):
    if vix > 25:
        return {"晴": "陰", "陰": "雨"}.get(base, "雨")
    if vix >= 20 and base == "晴":
        return "陰"
    return base


def judge_day(tw_chg, spx_chg, vix):
    """整體：任一跌超過 1% 是雨、兩邊都收紅是晴、其他是陰，再依 VIX 調整（vix_adjust）。"""
    base = "雨" if tw_chg <= -1 or spx_chg <= -1 else "晴" if tw_chg > 0 and spx_chg > 0 else "陰"
    return vix_adjust(base, vix)


def judge_side(chg, vix):
    """日曆上下半用（2026-11-24 Robert）：台股、美股各自套同一套規則。"""
    return vix_adjust("雨" if chg <= -1 else "晴" if chg > 0 else "陰", vix)


def weather_history(taiex, spx, vix):
    """每個台股交易日的晴雨，搭配該日之前最近一次美股收盤。"""
    out = []
    for i in range(max(1, len(taiex) - HISTORY_DAYS), len(taiex)):
        d = taiex[i][0]
        j = last_before(spx, d)
        k = last_before(vix, d)
        if j is None or j < 1 or k is None:
            continue
        tw_chg, spx_chg, v = pct(taiex, i), pct(spx, j), vix[k][1]
        out.append({"date": d, "us_date": spx[j][0], "tw": tw_chg, "spx": spx_chg, "vix": v,
                    "tw_close": taiex[i][1], "spx_close": spx[j][1],
                    "wt": judge_side(tw_chg, v), "wu": judge_side(spx_chg, v),
                    "w": judge_day(tw_chg, spx_chg, v)})
    return out


def reason_text(day):
    def mv(name, c):
        return f"{name}{'漲' if c > 0 else '跌'} {abs(c):.2f}%"
    parts = [mv("台股", day["tw"]), mv("標普 500 ", day["spx"])]
    v = day["vix"]
    vtxt = f"VIX {v:.1f}，" + ("高於 25" if v > 25 else "低於 20" if v < 20 else "在 20～25 之間")
    return "、".join(parts) + "；" + vtxt + "。"


# ---------- 格式 ----------
def fmt_value(code, v):
    if code in ("taiex", "otc", "spx", "dji", "ixic"):
        return f"{v:,.2f}"
    if code == "txn":
        return f"{v:,.0f}"
    if code == "2330":
        return f"{v:,.0f}" if v == int(v) else f"{v:,.1f}"
    if code in YIELDS:
        return f"{v:.2f}%"
    if code == "vix":
        return f"{v:.2f}"
    if code == "usdtwd":
        return f"{v:.3f}"
    if code in ("turnover_all", "margin_all"):
        return f"{v:,.0f} 億"
    if code == "pcr":
        return f"{v:.1f}%"
    if code == "txf_foreign":   # 正＝淨多單、負＝淨空單
        return f"{'淨多單' if v >= 0 else '淨空單'} {abs(v) / 1e4:.1f} 萬口"
    if code == "us_spread":
        return f"{v:+.2f}%"
    if code == "inst":   # 買賣超：正＝買超、負＝賣超
        return f"{'買超' if v >= 0 else '賣超'} {abs(v):,.0f} 億"
    if code == "gold":
        return f"{v:,.1f}"
    if code == "btc":
        return f"{v:,.0f}"
    return f"{v:,.2f}"


# 台指期夜盤的漲跌用期交所官方「漲跌價」（和前一天日盤結算價比），不是夜盤和前一晚夜盤比（2026-11-27）
OFFICIAL_PCT = {}   # code → 最新一天的漲跌幅（%），build() 時從 data/txn.csv 的 change 欄算


def load_official_pct():
    f = DATA_DIR / "txn.csv"
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            r = list(csv.DictReader(fh))
        if r:
            c, ch = float(r[-1]["close"]), float(r[-1]["change"])
            OFFICIAL_PCT["txn"] = ch / (c - ch) * 100 if c != ch else 0.0


def day_pct(code, s):
    return OFFICIAL_PCT[code] if code in OFFICIAL_PCT else pct(s, len(s) - 1)


def fmt_change(code, kind, series):
    if len(series) < 2:
        return "—", FLAT
    a, b = series[-2][1], series[-1][1]
    if kind == "price":
        c = day_pct(code, series)
        arrow = "▲" if c > 0 else "▼" if c < 0 else "－"
        return f"{arrow} {abs(c):.2f}%", UP if c > 0 else DN if c < 0 else FLAT
    c = b - a
    arrow = "▲" if c > 0 else "▼" if c < 0 else "－"
    if kind == "flow":   # 買賣超：「漲跌」那格改寫近 5 個交易日累計（單日數字已經寫在旁邊）
        f5 = sum(v for _, v in series[-5:])
        return f"5日{'買超' if f5 >= 0 else '賣超'} {abs(f5):,.0f} 億", FLAT
    if kind == "vol":   # 量類：漲跌用 %，不上紅綠
        c = pct(series, len(series) - 1)
        return f"{arrow} {abs(c):.1f}%", FLAT
    if code == "txf_foreign":   # 期貨未平倉：增減幾口
        return f"{arrow} {abs(c):,.0f} 口", FLAT
    if code == "margin_all":   # 融資：增減幾億
        return f"{arrow} {abs(c):,.0f} 億", FLAT
    if kind == "bp":   # 利率：兩天相減 × 100 ＝ bp（1 bp＝0.01 個百分點）
        return f"{arrow} {abs(c) * 100:.1f} bp", FLAT
    digits = 3 if code in (*YIELDS, "usdtwd") else 1 if code == "pcr" else 2
    return f"{arrow} {abs(c):.{digits}f}", FLAT


def md(d):
    """'2026-11-20' → '11/20'"""
    return f"{int(d[5:7])}/{int(d[8:10])}"


# ---------- 圖 ----------
def spark_points(values, w=84, h=28, pad=2):
    lo, hi = min(values), max(values)
    span = (hi - lo) or 1
    n = len(values)
    return " ".join(
        f"{pad + (w - 2 * pad) * i / max(n - 1, 1):.1f},{pad + (h - 2 * pad) * (1 - (v - lo) / span):.1f}"
        for i, v in enumerate(values))


EPOCH = dt.date(1970, 1, 1)


def first_estimate(code):
    """本益比資料裡第一筆「估計值」的日期（source 欄有「估計」），沒有就 None。"""
    path = DATA_DIR / f"{code}.csv"
    if not path.exists():
        return None
    with path.open(encoding="utf-8", newline="") as f:
        return next((r["date"] for r in csv.DictReader(f) if "估計" in r["source"]), None)


def write_series(code, series, extra=None):
    """完整歷史寫成 website/series/<代號>.js。
    用 .js（不是 .json），因為直接雙擊開本機 file:/// 時瀏覽器不准讀 JSON，但可以載入 script。
    日期存成『和前一筆差幾天』，數字只留需要的小數位，檔案小很多。"""
    days = [(dt.date.fromisoformat(d) - EPOCH).days for d, _ in series]
    deltas = [days[0]] + [b - a for a, b in zip(days, days[1:])]
    dg = DIGITS.get(code, 2)
    closes = [round(v, dg + 1) for _, v in series]
    body = json.dumps({"d": deltas, "c": closes, **(extra or {})}, separators=(",", ":"))
    SERIES_DIR.mkdir(parents=True, exist_ok=True)
    (SERIES_DIR / f"{code}.js").write_text(f"MW_SERIES[{json.dumps(code)}]={body};\n", encoding="utf-8")


def load_ndc():
    """data/ndc_signal.csv → [(月份, 分數或 None, 燈號或 '', 領先, 同時)]"""
    path = DATA_DIR / "ndc_signal.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return [(r["month"], int(r["score"]) if r["score"] else None, r["light"],
                 float(r["leading"]) if r["leading"] else None, float(r["coincident"]) if r["coincident"] else None)
                for r in csv.DictReader(f)]


def write_ndc_series(rows):
    """website/series/ndc.js：起始月份＋每月的分數、燈號（0＝藍…4＝紅）、領先、同時。"""
    idx = {name: i for i, (name, _, _) in enumerate(NDC_LIGHTS)}
    body = json.dumps({"start": rows[0][0], "s": [r[1] for r in rows], "l": [idx.get(r[2]) for r in rows],
                       "ld": [r[3] for r in rows], "co": [r[4] for r in rows]}, separators=(",", ":"))
    SERIES_DIR.mkdir(parents=True, exist_ok=True)
    (SERIES_DIR / "ndc.js").write_text(f'MW_SERIES["ndc"]={body};\n', encoding="utf-8")


def panel(code, name, sub, value, chg, color, extra, body, flag=None):
    """面板裡的一個指標（2026-12-25 磚塊和列表合併）：平常藏著，點磚塊或網址帶 #i-代號 才打開（scripts/site/sheet.js）。
    data-name、data-sub 給存圖和分享用。標題放在 <header> 裡，頁面的段落選單才不會把它算成一段。"""
    return f"""<section class="ind" id="i-{code}" data-name="{html.escape(name)}" data-sub="{html.escape(sub)}" hidden>
  <header class="ihead"><h2 tabindex="-1">{name}{flags(code) if flag is None else flag}</h2></header>
  <p class="inow"><b class="value">{value}</b><b class="chg" style="color:{color}">{chg}</b>{extra}<small class="isub">{html.escape(sub)}</small></p>
  {body}
</section>"""


def ndc_row(rows):
    """面板裡的「景氣燈號」：最新燈號、分數、和上個月比，下面是每月燈號長條圖。"""
    scored = [r for r in rows if r[1] is not None]
    if not scored:
        return ""
    ym, score, light = scored[-1][:3]
    color = dict((n, c) for n, c, _ in NDC_LIGHTS)[light]
    diff = score - scored[-2][1] if len(scored) > 1 else 0
    diff_txt = f"較上月 {'+' if diff > 0 else '−' if diff < 0 else '±'}{abs(diff)}"
    streak = 0
    for r in reversed(scored):
        if r[2] != light:
            break
        streak += 1
    buttons = "".join(f'<button type="button" data-r="{r}" aria-pressed="{str(r == "5Y").lower()}">{lab}</button>'
                      for r, lab in NDC_RANGES)
    legend = "".join(f'<span><i class="sw" style="background:{c}"></i>{n} {rg}</span>' for n, c, rg in NDC_LIGHTS)
    return panel("ndc", "景氣燈號", f"國發會 · {int(ym[:4])} 年 {int(ym[5:])} 月", f"{score} 分", f"● {light}燈", color,
                 f'<small>{diff_txt}</small>', f"""<div class="ndc" data-streak="{streak}" data-src="國發會">
  <div class="modes" role="group" aria-label="圖表類型"><button type="button" data-m="signal" aria-pressed="true">燈號</button><button type="button" data-m="lead" aria-pressed="false">領先指標</button></div>
  <div class="ranges r6" role="group" aria-label="選擇期間">{buttons}</div>
  <p class="readout" aria-live="polite">載入中…</p>
  <div class="plot"></div>
  <p class="legend" data-for="signal">{legend}</p>
  <p class="legend" data-for="lead" hidden><span><i style="border-color:{NDC_LEAD};border-top-style:solid"></i>領先指標</span><span><i style="border-color:{NDC_COIN};border-top-style:solid"></i>同時指標</span><span>（不含趨勢；100＝長期趨勢）</span></p>
  <p class="note">每月一筆，約每月 27 日公布上個月，所以比股市慢 1～2 個月。9 個構成項目裡有一項是股價指數。領先指標通常比燈號早幾個月轉彎。</p>
  {XP_MENU}
  {explain_html("ndc")}
  </div>""")


NDC_JS = js("ndc.js")


CMP_DEFAULT = ["taiex", "2330", "spx"]   # 「比較」第一次打開時預設勾選的指標
CMP_COLORS = ["#ecebe6", "#7fa7d9", "#e0a95a", "#5fc4b8", "#d58fb5"]   # 依勾選順序配色（避開紅綠，紅綠留給漲跌）


# 比較的挑選方式（2026-12-24 Robert：「開始有點多東西了，讓選擇和搜尋更容易」→ 已選的放上面、常用組合、搜尋＋分組）
CMP_PRESETS = [("台美大盤", ["taiex", "spx", "ixic"]), ("台積電和 ADR", ["2330", "tsm"]),
               ("半導體", ["sox", "smh", "nvda", "2330"]), ("股市和避險", ["spx", "gold", "us10y", "vix"])]
CMP_TABS = {"台股": "台股", "美股": "美股", "風向": "風向", "台股籌碼": "籌碼", "其他資產": "其他"}
# 搜尋時除了名稱、副標、代號，也認得這些說法
CMP_ALIAS = {"taiex": "大盤 台灣 twii", "otc": "上櫃", "txn": "期貨 台指期", "0050": "台灣50 etf 元大", "2330": "tsmc 護國神山", "spx": "sp500 s&p 美國大盤",
             "ixic": "nasdaq 那指", "qqq": "nasdaq100 etf", "sox": "費半", "smh": "etf", "nvda": "nvidia 黃仁勳", "tsm": "tsmc", "tsla": "tesla 馬斯克",
             "spcx": "太空 馬斯克", "brkb": "brk/b berkshire hathaway 波克夏海瑟威 巴菲特 buffett", "vix": "波動率", "vixts": "vix3m", "hyg": "信用 債券 垃圾債",
             "us10y": "美國 公債 利率", "us_spread": "倒掛 利率", "tw10y": "台灣 公債 利率", "usdtwd": "匯率 美金 台幣 usd", "turnover_all": "成交量 交易量",
             "margin_all": "散戶 槓桿", "pcr": "put call", "txf_foreign": "空單", "gold": "gold 金價 避險", "btc": "bitcoin 加密貨幣", "ndc": "國發會 紅燈 藍燈"}


def search_key(*parts):
    """搜尋用的字串：全形轉半形、小寫、臺→台，去掉空白和標點（JS 的 norm() 同一套規則，BRK/B、brk.b、BRKB 都找得到）。"""
    x = unicodedata.normalize("NFKC", " ".join(parts)).lower().replace("臺", "台")
    return "".join(ch for ch in x if ch.isalnum() or ch == " ")


def compare_block(has_ndc):
    """「比較」：挑最多 5 個指標放在一起看。上下排＝各自刻度、同一條時間軸；疊在一起＝同一起點的漲跌 %。
    has_ndc：有國發會景氣燈號資料時，多一個「景氣燈號」可以選（每月資料，畫成階梯線）。"""
    # 買賣超（flow）沒有比較圖用的資料，放了按鈕勾下去整張圖會載入失敗（2026-12-24 修）
    items = [(code, name, sub, group) for code, name, sub, group, kind in ROWS if kind != "flow"]
    if has_ndc:
        items.append(("ndc", "景氣燈號", "國發會 · 每月", "風向"))
    opts = "".join(
        f'<button type="button" class="opt" data-c="{code}" data-g="{group}" aria-pressed="false" '
        f'data-k="{html.escape(search_key(name, sub.split(" · ")[0], code, group, CMP_ALIAS.get(code, "")))}">'
        f'<span class="on">{name}{flags(code)}</span><small>{html.escape(sub.split(" · ")[0])}</small></button>'
        for code, name, sub, group in items)
    tabs = "".join(f'<button type="button" data-g="{g}" aria-pressed="{str(i == 0).lower()}">{label}</button>'
                   for i, (g, label) in enumerate(CMP_TABS.items()))
    presets = "".join(f'<button type="button" data-set="{",".join(codes)}" aria-pressed="false">{name}</button>' for name, codes in CMP_PRESETS)
    buttons = "".join(
        f'<button type="button" data-r="{r}" aria-pressed="{str(r == "1Y").lower()}">{label}</button>'
        for r, label in RANGES)
    # 挑了指標、按常用組合或「看比較圖」才展開圖，一進網頁不會多一大張圖。
    # 選單：電腦在原地展開；手機從畫面下方滑出（CSS 的 .picker）。
    return f"""<div class="cmp">
  <p class="hint">最多選 5 個指標，放在一起看走勢</p>
  <div class="picked"><span class="plist" role="group" aria-label="已選的指標"></span><button type="button" class="add" aria-expanded="false" aria-controls="cmp-pick">＋ 加指標</button><span class="cnt" role="status"></span></div>
  <div class="presets" role="group" aria-label="常用組合"><span>常用</span>{presets}</div>
  <div class="pick-bg" hidden></div>
  <div class="picker" id="cmp-pick" role="dialog" aria-label="挑選要比較的指標" hidden>
    <div class="ptop"><input type="search" placeholder="搜尋名稱或代號" aria-label="搜尋指標名稱或代號" autocomplete="off" enterkeyhint="done"><button type="button" class="done">完成</button></div>
    <div class="ptabs" role="group" aria-label="分組">{tabs}</div>
    <p class="pmsg" role="status" hidden></p>
    <div class="opts">{opts}</div>
  </div>
  <button type="button" class="open" aria-expanded="false" aria-controls="cmp-body">看比較圖<span aria-hidden="true">▾</span></button>
  <div class="body" id="cmp-body" hidden>
  <div class="modes" role="group" aria-label="排法"><button type="button" data-m="stack" aria-pressed="true">上下排</button><button type="button" data-m="overlay" aria-pressed="false">疊在一起</button></div>
  <div class="ranges" role="group" aria-label="選擇期間">{buttons}</div>
  <p class="readout" aria-live="polite">載入中…</p>
  <div class="plot"></div>
  <p class="note">依期間漲跌幅由高到低排列，每個指標的顏色固定；殖利率、VIX 這類不是看漲跌 % 的，上下排時排在後面。上下排：每張圖各自刻度，手指移動時每張圖標出同一天，虛線是期間起點。疊在一起：每條線都從期間起點算 0%，看誰強誰弱。台股、美股休市日不同，以最晚收盤的那個市場對齊日期。{"景氣燈號是國發會每月公布的分數（約每月 27 日公布上個月），一整個月畫成同一個高度；上下排時看分數增減（背景顏色是燈號的分數區間），疊在一起時和其他指標一樣算變化 %，只供參考。線下方的色帶是每個月的燈號。" if has_ndc else ""}</p>
  {XP_MENU}
  </div>
</div>"""


# 晴雨日曆：滑過、點一下或用鍵盤選到格子，就在日曆下方浮出那天的收盤（2026-11-24 Robert）
CAL_JS = js("calendar.js")


CMP_JS = js("compare.js")


# ---------- 政策事件（2026-11-23，點子清單第四節第 6 點：做法 ①＋②） ----------
# ① data/events_fed.csv：聯準會升降息，fetch_quotes.py 從聯準會利率表自動抓，每則都連到當天的聲明稿。
# ①' data/events_cbc.csv：台灣央行理監事會升降息（2026-11-24），fetch_quotes.py 從央行新聞稿自動判斷，連到新聞稿；市場＝台股。
# ② data/events_manual.csv：Robert 自己挑的事件（日期,市場,說明,連結）。Claude 不自己編事件和日期。
#    可能用 Excel 存檔：UTF-8 和 Excel 預設的 Big5（cp950）都讀；日期 2025-04-02、2025/4/2 都可以；市場空白＝全部。
# 走勢圖底部畫小三角形；手指或滑鼠靠近時，圖下方一行寫說明和原文連結（離開圖也留著，觸控才點得到連結）。
EVENT_MARKETS = ("全部", "台股", "美股")


def _read_manual(f):
    for enc in ("utf-8-sig", "cp950"):
        try:
            return list(csv.DictReader(f.read_text(encoding=enc).splitlines()))
        except UnicodeDecodeError:
            continue
    raise SystemExit(f"{f.name} 讀不出來：請用 Excel「另存新檔 → CSV UTF-8（逗號分隔）」")


def load_events():
    out = []
    f = DATA_DIR / "events_fed.csv"
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            out += [(r["date"], r["market"], r["text"], r["url"]) for r in csv.DictReader(fh)]
    f = DATA_DIR / "events_cbc.csv"   # 台灣央行：只標升降息（維持不變的不畫，和聯準會一致）
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            out += [(r["date"], r["market"], r["text"], r["url"]) for r in csv.DictReader(fh)
                    if r["kind"] in ("升息", "降息")]
    f = DATA_DIR / "events_manual.csv"
    if f.exists():
        for n, r in enumerate(_read_manual(f), 2):
            raw = (r.get("日期") or "").strip()
            if not raw:
                continue
            try:
                y, m, d = re.split(r"[-/.]", raw)
                date = dt.date(int(y), int(m), int(d)).isoformat()
            except ValueError:
                print(f"【事件】events_manual.csv 第 {n} 行的日期「{raw}」看不懂，先略過（要寫成 2025-04-02）")
                continue
            mk = (r.get("市場") or "").strip() or "全部"
            if mk not in EVENT_MARKETS:
                print(f"【事件】events_manual.csv 第 {n} 行的市場「{mk}」要是 全部／台股／美股，先當成全部")
                mk = "全部"
            out.append((date, mk, (r.get("說明") or "").strip(), (r.get("連結") or "").strip()))
    return sorted(out)


def source_down(code):
    """fetch_log 裡這個代號最近一次是 FAIL → (資料最後一天, 從哪天開始連續失敗)；正常回 None。
    2026-11-27 Robert：抓不到資料時，頁面或線圖要看得出來（當時標普本益比的來源連不上）。"""
    f = DATA_DIR / "fetch_log.csv"
    if not f.exists():
        return None
    with f.open(encoding="utf-8") as fh:
        rows = [r for r in csv.reader(fh) if len(r) > 4 and r[2] == code]
    if not rows or rows[-1][4] != "FAIL":
        return None
    since = rows[-1][0]
    for r in reversed(rows):
        if r[4] != "FAIL":
            break
        since = r[0]
    s = load(code)
    return (s[-1][0] if s else "", since[:10])


# 頭像解說（2026-12-06 Robert：「有些指標不太理解意義，例如 P/C 比，由雙宇或子琦的頭像來解說」→ 選 B＋C：
# 平常收起來只放「這是什麼？問子琦」，打開是雙宇問、子琦答）。只說明數字是什麼、通常怎麼看，不說買賣。
# 頭像從 LSA 網站複製到 website/assets/（avatar-julian＝雙宇、avatar-ginni＝子琦）
EXPLAIN = {
    "pcr": ("P/C 比越高，是大家比較悲觀嗎？",
            "剛好相反，台灣常見的看法是「越高越樂觀」。賣出 Put（賣權）的大多是法人，等於在說「我賭不會大跌」，敢賣的人越多，P/C 比就越高。"
            "所以比值高，代表很多大戶覺得下面有撐。不過這只是常見的解讀、不是定律，看它和自己的期間平均（虛線）比，比看單一天有意義。"),
    "vixts": ("VIX 除以 VIX3M，這個數字在看什麼？",
              "VIX 是大家對「接下來一個月」的緊張程度，VIX3M 是「接下來三個月」。平常大家比較擔心遠的、不擔心近的，所以比值小於 1。"
              "一旦超過 1，就是大家突然對「眼前」很緊張，通常發生在急跌的時候。"),
    "hyg": ("債券 ETF 為什麼放在「風向」？",
            "HYG 裝的是一籃子「財務比較弱」的公司發的債券，利息比較高，倒帳的風險也比較高。大家擔心這些公司還不出錢時，會先賣掉這種債券，價格就會往下。"
            "所以它常被當成市場「擔不擔心企業倒帳」的溫度計。不過利率上升也會讓它跌，要和美債殖利率一起看；另外它每個月配息，這裡的價格沒有把配息算進去。"),
    "txf_foreign": ("外資淨空單 10 萬口，是在看空台股嗎？",
                    "不一定。外資手上本來就有很多台股，常常用期貨空單來「買保險」，萬一下跌，期貨賺的可以補現股賠的。"
                    "所以單看數字大小意義不大，比較常看的是它突然大增還是大減，再搭配外資買賣超一起看。"),
    "us_spread": ("利差變成負的，為什麼大家會緊張？",
                  "正常來說，錢借越久利息越高，所以 10 年期利率比 2 年期高，利差是正的。變成負的叫「倒掛」，意思是市場覺得經濟會變差、之後會降息。"
                  "過去幾次美國經濟衰退前都出現過，但從倒掛到衰退可能隔一兩年，也有倒掛了卻沒衰退的時候。"),
    "margin_all": ("融資餘額變多，是好事還是壞事？",
                   "融資就是跟券商借錢買股票，餘額是大家還沒還的總數。變多代表借錢進場的人變多、市場比較熱；"
                   "但一旦大跌，借錢的人可能被追繳、被迫賣股，跌勢會被放大。可以把它想成市場「開了多少槓桿」。"),
    "ndc": ("景氣燈號紅燈，是股市過熱的意思嗎？",
            "不是。這是國發會替「整體經濟」打的分數：藍燈冷、綠燈剛好、紅燈熱，看的不是股市。"
            "而且每月 27 日左右才公布上個月的分數，通常比股市慢。想早一點看出轉彎，可以切到「領先指標」。"),
    "2330": ("本益比和河流圖要怎麼看？",
             "本益比就是「用現在的股價買，要幾年的獲利才回本」，數字越高代表市場給的價錢越高。虛線是期間平均，上下兩條是常見的高低範圍。"
             "河流圖把不同本益比畫成一條條色帶，看股價現在落在歷史上偏貴還是偏便宜的那一帶。但公司獲利前景變了，合理的價錢也會跟著變。"),
    # 2026-12-11：TSM、輝達、特斯拉也有本益比和河流圖
    "tsm": ("ADR 的本益比，為什麼常常比台股的台積電高？",
            "ADR 是台積電在美國掛牌的版本，1 股 ADR 等於 5 股台積電，賺的是同一家公司的錢。這裡用證交所的台積電每股盈餘乘 5、再換成美元來算。"
            "美國投資人通常願意多付一點，所以本益比常比台股高一些，這段差距叫溢價。看河流圖時，和自己過去比就好，不用和台股硬比。"),
    "nvda": ("輝達的本益比，為什麼這幾年變化這麼大？",
             "本益比是股價除以近四季每股盈餘，資料來自美國證管會的官方財報，每季財報公布後才換新。"
             "輝達這幾年獲利成長得很快，股價常常先跑、獲利後追上，本益比就會先衝高再降下來。河流圖可以看股價落在過去哪一個倍數帶。"),
    "tsla": ("特斯拉的本益比動不動幾百倍，是算錯了嗎？",
             "沒有算錯。本益比是股價除以近四季每股盈餘，特斯拉這幾年獲利比較少，分母很小，本益比就會很大；虧損的那幾年沒有本益比，圖上是空的。"
             "市場給特斯拉的價錢，很多是在算未來的期望，不是現在的獲利，所以它的倍數帶會比其他公司高很多。"),
}


# 警語（2026-12-24 Robert：挑選放上來的指標或標的不代表投資建議；比特幣這類極高波動的，只是觀察情緒變化，並非推介與支持）
NOTICE = ('<section class="notice" aria-label="重要聲明"><b>放上來，不等於推薦</b>'
          '<p>這裡挑選的指標和標的，只用來觀察市場，不構成任何投資建議，也不是任何形式的推介或背書。'
          '像比特幣這類波動極大的標的，放進來只是想看市場情緒轉變時它會怎麼反應，不代表支持或看好。</p></section>')
WATCH_ONLY = {"btc": '<p class="warn">波動極大，放在這裡只為了觀察市場情緒變化，不是推介，也不代表支持。</p>'}


def explain_html(code):
    if code not in EXPLAIN:
        return ""
    q, a = EXPLAIN[code]
    return ('<details class="ask"><summary><img src="assets/avatar-ginni.jpg" alt="" width="24" height="24">這是什麼？問子琦</summary>'
            f'<div class="ask-row"><img src="assets/avatar-julian.jpg" alt="雙宇" width="36" height="36"><p><b>雙宇</b>{html.escape(q)}</p></div>'
            f'<div class="ask-row"><img src="assets/avatar-ginni.jpg" alt="子琦" width="36" height="36"><p><b>子琦</b>{html.escape(a)}</p></div>'
            '<p class="ask-note">只是說明數字的意思，不是買賣訊號。</p></details>')


def chart_block(code, kind):
    modes = ""
    buttons = "".join(
        f'<button type="button" data-r="{r}"{" aria-pressed=true" if r == "1Y" else " aria-pressed=false"}>{label}</button>'
        for r, label in RANGES)
    suf = f' data-suf="{SUFFIX[code]}"' if code in SUFFIX else ""
    # 灰色水平虛線＝期間起點（2026-11-27 Robert：「每張線圖都有橫向的虛線，那到底是什麼？我忘記了」→ 加進圖例）
    legend = ('<span title="選的期間第一天的收盤；走勢線在它上面＝比那天高"><i style="border-color:#5a5d64"></i>期間起點</span>')
    if code in AVG_MODE:   # 成交金額、P/C 比：虛線改成期間平均（2026-12-04 Robert：「交易金額比較適合採取平均」；台灣看量習慣和均量比）
        legend = ('<span title="這段期間每個交易日的平均（沒交易的日子不算）；走勢線在它上面＝比平常大量">'
                  '<i style="border-color:#5a5d64"></i>期間平均（交易日）</span>')
    if kind == "price":   # 均線圖例：季線、年線（顏色和 JS 的 MA_LINES 一致）
        legend += "".join(f'<span><i style="border-color:{col}"></i>{label}</span>' for _, col, label in MA_LINES)
    legend = f'<p class="legend" data-for="price">{legend}</p>'
    if code in PARTS:   # 2026-12-04：預設堆疊（下層上市、上層上櫃，頂端＝合計）；也可以單獨看上市或上櫃
        sq = lambda col, t: f'<span><i style="border:0;height:9px;background:{col};opacity:.7"></i>{t}</span>'
        if code in AVG_MODE:   # 成交金額：虛線＝期間平均
            avg_t = ('<span title="這段期間每個交易日的平均（沒交易的日子不算）"><i style="border-color:#5a5d64"></i>期間平均（交易日）</span>')
            tot_t = '<span title="上市＋上櫃合計的期間平均"><i style="border-color:#5a5d64"></i>期間平均（合計，交易日）</span>'
        else:                  # 融資：虛線＝期間起點（看這段期間增減多少）
            avg_t = '<span title="選的期間第一天的數字"><i style="border-color:#5a5d64"></i>期間起點</span>'
            tot_t = '<span title="上市＋上櫃合計在期間第一天的數字"><i style="border-color:#5a5d64"></i>期間起點（合計）</span>'
        legend = (f'<p class="legend" data-for="price">{sq(STACK_COLORS[0], "上市")}{sq(STACK_COLORS[1], "上櫃")}{tot_t}</p>'
                  f'<p class="legend" data-for="a" hidden>{avg_t}</p><p class="legend" data-for="b" hidden>{avg_t}</p>')
        modes = ('<div class="modes" role="group" aria-label="看哪個市場">'
                 '<button type="button" data-m="price" aria-pressed="true">上市＋上櫃</button>'
                 '<button type="button" data-m="a" aria-pressed="false">上市</button>'
                 '<button type="button" data-m="b" aria-pressed="false">上櫃</button></div>\n  ')
    if kind == "flow":   # 三大法人：可以多選要看哪幾條累計線（預設全部）；有正有負，不疊面積
        legend = ('<p class="legend" data-for="price"><span title="選的期間第一天＝0，往上＝這段期間累計買超、往下＝累計賣超">'
                  '<i style="border-color:#5a5d64"></i>0＝期間起點</span><span>每條線＝從起點開始把每天的買賣超加起來</span></p>')
        modes = ('<div class="flowsel" role="group" aria-label="看哪幾個法人（可多選）">'
                 + "".join(f'<button type="button" data-f="{k}" aria-pressed="true"><i style="background:{col}"></i>{t}</button>'
                           for k, t, col in FLOW_LINES) + '</div>\n  ')
    pe_attr = f' data-pa="{PARTS[code][0]}" data-pb="{PARTS[code][1]}"' if code in PARTS else ""   # 單獨看上市／上櫃時載入的走勢檔
    pe_code = PE_FOR.get(code)
    if pe_code and (DATA_DIR / f"{pe_code}.csv").exists():   # 有本益比資料才出現「股價｜本益比」切換
        pe_attr = f' data-pe="{pe_code}"'
        down = source_down(pe_code)
        pe_flag = f"・停在 {md(down[0])}" if down else ""
        pe_warn = (f'<span style="color:#eb9474">資料停在 {md(down[0])}：來源從 {md(down[1])} 起連不上，每天會自動再試</span>'
                   if down else "")
        modes = ('<div class="modes" role="group" aria-label="圖表類型">'
                 f'<button type="button" data-m="price" aria-pressed="true">{"股價" if code in ("2330", "tsm", "nvda", "tsla") else "指數"}</button>'
                 f'<button type="button" data-m="pe" aria-pressed="false">本益比{pe_flag}</button>'
                 + ('<button type="button" data-m="river" aria-pressed="false">河流圖</button>' if code in RIVER_FOR else "")
                 + '</div>\n  ')
        if code in RIVER_FOR:
            legend += ('<p class="legend" data-for="river" hidden><span>色帶＝每股盈餘（近四季）× 本益比倍數；'
                       '越上面倍數越高（股價相對盈餘越貴），越下面越低（越便宜）。倍數依所選期間本益比的常見範圍自動定（去掉最高、最低各一成的極端值）。'
                       '只是和過去比，不是買賣訊號。</span></p>')
        legend += (f'<p class="legend" data-for="pe" hidden><span><i style="border-color:{PE_MEAN}"></i>期間平均</span>'
                   f'<span><i style="border-color:{PE_BAND}"></i>±1 標準差</span><span>（{PE_NOTE.get(pe_code, "")}）</span>{pe_warn}</p>')
    src_attr = f' data-src="{SRC_OF.get(code, "Yahoo Finance")}"'
    avg_attr = f' data-avg="{AVG_MODE[code]}"' if code in AVG_MODE else ""
    if pe_code:
        src_attr += f' data-pesrc="{SRC_OF.get(pe_code, "")}"'
    mk = "台股" if code in ("taiex", "otc", "txn", "0050", "2330", "usdtwd", "tw10y") else "美股"   # 事件的「市場」：台股事件只標在台股、台幣
    return f"""<div class="chart" data-code="{code}" data-kind="{kind}" data-dg="{DIGITS.get(code, 2)}" data-mk="{mk}"{suf}{pe_attr}{src_attr}{avg_attr}>
  {modes}<div class="ranges" role="group" aria-label="選擇期間">{buttons}</div>
  <p class="readout" aria-live="polite">載入中…</p>
  <div class="plot"></div>
  <p class="evline" aria-live="polite"></p>{legend}
  {XP_MENU}
  {explain_html(code)}{WATCH_ONLY.get(code, "")}
</div>"""


# 存圖時圖片底下寫的資料來源（和 SOURCES_TEXT 一致；沒列的是 Yahoo Finance）
SRC_OF = {"txf_foreign": "期交所", "us_spread": "美國財政部", "inst": "證交所", "turnover_all": "證交所、櫃買中心", "margin_all": "證交所、櫃買中心", "pcr": "期交所", "taiex": "證交所", "0050": "證交所", "2330": "證交所", "otc": "櫃買中心", "tw10y": "櫃買中心", "txn": "期交所",
          "2330_pe": "證交所", "spx_pe": "Robert Shiller（shillerdata.com）", "tsm_pe": "證交所、Yahoo Finance", "nvda_pe": "美國證管會 SEC、Yahoo Finance", "tsla_pe": "美國證管會 SEC、Yahoo Finance"}
# 存圖（2026-11-27 Robert）：每張走勢圖右下角一顆淡色小按鈕，照現在的深淺色、漲跌顏色輸出；圖片底下自動加資料日期和來源
# 2026-12-04 Robert：「直接快速分享給其他應用程式或 LINE」→ 最前面加「分享」：叫出手機（iPhone、Android 各自）的分享選單，
# 圖片＋連到這一張圖的網址；不支援的瀏覽器改成複製連結
XP_MENU = ('<details class="xp"><summary title="分享、複製圖片、下載 PNG、列印或存 PDF">'
           '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
           '<path d="M12 4v11"/><path d="M7 10l5 5 5-5"/><path d="M5 20h14"/></svg>分享・存圖</summary>'
           '<div class="xp-menu"><button type="button" data-x="share">分享</button>'
           '<button type="button" data-x="copy">複製圖片</button>'
           '<button type="button" data-x="png">下載 PNG</button>'
           '<button type="button" data-x="pdf">列印／存 PDF</button></div>'
           '<span class="xp-msg" aria-live="polite"></span></details>')


MA_LINES = [(60, "#e0a95a", "季線 60 日"), (240, "#7fa7d9", "年線 240 日")]   # 移動平均線：天數、顏色、名稱（只是參考座標）
PE_FOR = {"2330": "2330_pe", "spx": "spx_pe", "tsm": "tsm_pe", "nvda": "nvda_pe", "tsla": "tsla_pe"}   # 哪個指標有本益比：指標代號 → 本益比資料代號（data/<代號>.csv）
PE_NOTE = {"2330_pe": "證交所本益比，每天",
           "spx_pe": "耶魯大學 Shiller 教授整理，每月、過去 12 個月盈餘；盈餘還沒公布的月份先用最近一次的盈餘估計，之後會修正",
           "tsm_pe": "證交所台積電本益比換算：每股盈餘 × 5（1 股 ADR＝5 股）÷ 美元兌台幣",
           "nvda_pe": "美國證管會財報，近四季稀釋每股盈餘；財報公布後才換新",
           "tsla_pe": "美國證管會財報，近四季稀釋每股盈餘；財報公布後才換新；虧損的年份沒有本益比"}
PE_MEAN, PE_BAND = "#ecebe6", "#8f8d87"  # 本益比圖：期間平均線、±1 標準差線的顏色
# 本益比河流圖（2026-11-29 Robert：「顏色區分貴跟便宜」，先做台積電）：股價疊在「每股盈餘 × 幾倍本益比」的色帶上。
# 每股盈餘＝股價 ÷ 證交所本益比（近四季）。只放每天都有本益比、而且和股價同一個來源的（標普本益比是每月估計，不適用）
RIVER_FOR = {"2330", "tsm", "nvda", "tsla"}   # 2026-12-11 加 TSM、輝達、特斯拉（每天都有本益比）
RIVER_COLORS = ["#4f7fd6", "#4fa3b5", "#9a9a86", "#d9a54a", "#d9774a"]   # 低倍數→高倍數：冷藍→暖橘（避開紅綠，紅綠留給漲跌）
RANGES = [("5D", "5天"), ("1M", "1月"), ("3M", "3月"), ("6M", "6月"), ("YTD", "今年"),
          ("1Y", "1年"), ("3Y", "3年"), ("5Y", "5年"), ("MAX", "最長")]


SUN = """<svg class="icon" viewBox="0 0 72 72" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" aria-hidden="true"><circle cx="36" cy="36" r="14"/><line x1="36" y1="6" x2="36" y2="14"/><line x1="36" y1="58" x2="36" y2="66"/><line x1="6" y1="36" x2="14" y2="36"/><line x1="58" y1="36" x2="66" y2="36"/><line x1="15" y1="15" x2="20.5" y2="20.5"/><line x1="51.5" y1="51.5" x2="57" y2="57"/><line x1="15" y1="57" x2="20.5" y2="51.5"/><line x1="51.5" y1="20.5" x2="57" y2="15"/></svg>"""
CLOUD = """<svg class="icon" viewBox="0 0 72 72" fill="none" stroke="currentColor" stroke-width="3" stroke-linejoin="round" aria-hidden="true"><path d="M20 52h34a12 12 0 0 0 0-24 16 16 0 0 0-30-4 12 12 0 0 0-4 28z"/></svg>"""
RAIN = """<svg class="icon" viewBox="0 0 72 72" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 42h34a11 11 0 0 0 0-22 15 15 0 0 0-28-4 11 11 0 0 0-6 26z"/><line x1="26" y1="50" x2="22" y2="60"/><line x1="38" y1="50" x2="34" y2="60"/><line x1="50" y1="50" x2="46" y2="60"/></svg>"""
ICONS = {"晴": SUN, "陰": CLOUD, "雨": RAIN}
CAL_ICONS = {k: v.replace('class="icon"', 'class="ci"') for k, v in ICONS.items()}   # 晴雨日曆格子裡的小圖示（線條在 CSS 加粗）（2026-11-27 Robert）


# ---------- 今天值得注意（固定規則） ----------
def sp(name):
    """名稱結尾是英數字時補一個空格：『標普 500 跌』而不是『標普 500跌』"""
    return name + " " if name[-1].isascii() else name


def notable(series_map):
    """固定規則挑異常。創 60 日紀錄的單獨一行；其他大漲大跌（≥2%）合併成一行，避免大跌日一次列七八條。"""
    notes, big_up, big_dn = [], [], []
    for code, name, _, group, kind in ROWS:
        s = series_map[code]
        if len(s) < 61 or kind != "price" or group == "其他資產" or code == "txn":   # 夜盤只當開盤參考（2026-11-27）   # 黃金、比特幣只看走勢，不列進「值得注意」（比特幣常常一天動 2% 以上）
            continue
        c = pct(s, len(s) - 1)
        if abs(c) < 2:
            continue
        past = [pct(s, i) for i in range(len(s) - 60, len(s) - 1)]
        if c < 0 and c <= min(past):
            notes.append(f"{sp(name)}跌 {abs(c):.2f}%，是近 60 個交易日最大單日跌幅（{md(s[-1][0])}）。")
        elif c > 0 and c >= max(past):
            notes.append(f"{sp(name)}漲 {abs(c):.2f}%，是近 60 個交易日最大單日漲幅（{md(s[-1][0])}）。")
        else:
            (big_up if c > 0 else big_dn).append(f"{name} {abs(c):.1f}%")
    if big_dn:
        notes.append("跌超過 2%：" + "、".join(big_dn) + "。")
    if big_up:
        notes.append("漲超過 2%：" + "、".join(big_up) + "。")
    vix = series_map["vix"]
    if len(vix) >= 2:
        v, dv = vix[-1][1], vix[-1][1] - vix[-2][1]
        if v > 25:
            notes.append(f"VIX {v:.1f}，高於 25（市場明顯緊張）。")
        elif dv >= 3:
            notes.append(f"VIX 一天升 {dv:.1f} 點到 {v:.1f}。")
    ts = series_map.get("vixts") or []
    if ts and ts[-1][1] > 1:
        notes.append(f"VIX 期限結構 {ts[-1][1]:.2f}，大於 1（短期恐慌高過 3 個月後，通常只在急跌時出現）。")
    t = series_map["us10y"]
    if len(t) >= 2 and abs(t[-1][1] - t[-2][1]) >= 0.1:
        notes.append(f"美債 10 年殖利率一天{'升' if t[-1][1] > t[-2][1] else '降'} {abs(t[-1][1] - t[-2][1]) * 100:.0f} bp，到 {t[-1][1]:.2f}%。")
    fx = series_map["usdtwd"]
    if len(fx) >= 2 and abs(pct(fx, len(fx) - 1)) >= 0.5:
        c = pct(fx, len(fx) - 1)
        notes.append(f"美元兌台幣一天{'升' if c > 0 else '貶'} {abs(c):.2f}%（台幣{'貶值' if c > 0 else '升值'}）。")
    return notes


# ---------- 展開細節：距最高點、52 週高低、過去大跌（第 2 輪，2026-11-23） ----------
BEAR = -20.0       # 「大跌」門檻：從前高跌超過 20%（業界慣用的熊市定義）
FACT_ROWS = 8      # 過去大跌最多列幾次（最近的在上面）


def span_text(d1, d2):
    """兩個日期相隔多久：未滿 2 年寫月，2 年以上寫年。"""
    days = (dt.date.fromisoformat(d2) - dt.date.fromisoformat(d1)).days
    months = days / 30.44
    if months < 1:
        return f"{days} 天"
    return f"{months:.0f} 個月" if months < 24 else f"{months / 12:.1f} 年"


def drawdowns(s):
    """把整段歷史切成一波一波的「從前高下跌 → 回到前高」。
    回傳 (目前的前高索引, [(高點索引, 谷底索引, 回到前高的索引或 None), ...])。只用收盤價。"""
    eps, peak, trough = [], 0, 0
    for i, (_, v) in enumerate(s):
        if v >= s[peak][1]:
            if trough != peak:                       # 有跌下去過、現在回到前高：這一波結束
                eps.append((peak, trough, i))
            peak = trough = i
        elif v < s[trough][1]:
            trough = i
    if trough != peak:                               # 還沒回到前高：這一波還在進行
        eps.append((peak, trough, None))
    return peak, eps


def deepest_inside(s, t_, r_):
    """谷底之後、回到前高之前，又從某個高點跌了多深（例：加權 2000 年那次，中間還有 2007-10 → 2008-11）。
    這種下跌沒有回到「前高」，drawdowns() 不會另外算一次，表格上看不到，所以另外寫一行。"""
    sub = s[t_:(r_ if r_ is not None else len(s))]
    best, hi = None, 0
    for i, (_, v) in enumerate(sub):
        if v > sub[hi][1]:
            hi = i
        d = v / sub[hi][1] - 1
        if best is None or d < best[0]:
            best = (d, hi, i)
    if best and best[0] * 100 <= BEAR:
        d, h, lo = best
        return sub[h], sub[lo], d * 100
    return None


def swing_fact(code, kind, s):
    """平常一天震多大（2026-11-27 Robert：標準差區間放掉，改加這一行）。
    用近一年「每天的漲跌」實際排名（中位數、九成），不假設常態分布：真正的大跌比常態分布說的更常發生。
    價格類和匯率用 %，殖利率用「個百分點」，VIX 用「點」。夜盤的漲跌是和前一天結算比，不是收盤對收盤，不算。"""
    if code in ("txn", "vixts") or kind in ("vol", "flow"):   # 期限結構是比值，看的是在 1 的上面或下面，不看一天變多少
        return ""
    cut =(dt.date.fromisoformat(s[-1][0]) - dt.timedelta(days=365)).isoformat()
    i0 = next((i for i, x in enumerate(s) if x[0] > cut), len(s))
    if code == "margin_all":
        unit, dg, ch = " 億", 0, lambda i: s[i][1] - s[i - 1][1]
    elif code == "pcr":
        unit, dg, ch = " 個百分點", 1, lambda i: s[i][1] - s[i - 1][1]
    elif code == "txf_foreign":
        unit, dg, ch = " 口", 0, lambda i: s[i][1] - s[i - 1][1]
    elif code in YIELDS or code == "us_spread":
        unit, dg, ch = " bp", 1, lambda i: (s[i][1] - s[i - 1][1]) * 100
    elif kind == "price" or code == "usdtwd":
        unit, dg, ch = "%", 2, lambda i: (s[i][1] / s[i - 1][1] - 1) * 100
    else:
        unit, dg, ch = " 點", 1, lambda i: s[i][1] - s[i - 1][1]
    moves = [(s[i][0], ch(i)) for i in range(max(i0, 1), len(s))]
    if len(moves) < 60:
        return ""
    size = sorted(abs(m) for _, m in moves)
    q = lambda p: size[min(len(size) - 1, int(p * len(size)))]
    half, ninety = q(0.5), q(0.9)
    big_d, big_m = max(moves, key=lambda x: abs(x[1]))
    last_d, last_m = moves[-1]
    arrow = lambda m: ("▲" if m > 0 else "▼" if m < 0 else "－")
    col = lambda m: (UP if m > 0 else DN) if kind == "price" else FLAT
    v = lambda m: f'<b style="color:{col(m)}">{arrow(m)} {abs(m):.{dg}f}{unit}</b>'
    bigger = sum(1 for _, m in moves[:-1] if abs(m) > abs(last_m))
    if abs(last_m) <= half:
        how = "算平常"
    elif abs(last_m) <= ninety:
        how = "偏大，但近一年常見"
    elif bigger:
        how = f"少見：近一年只有 {bigger} 天震得比它大"
    else:
        how = "近一年震得最大的一天"
    return (f'<div class="fact"><h3>平常一天震多大</h3>'
            f'<p>{"近一年" if s[0][0] <= (dt.date.fromisoformat(s[-1][0]) - dt.timedelta(days=365)).isoformat() else ("上市以來" if code in LISTED_LATE else "有資料以來")} {len(moves)} 個交易日：一半的日子漲跌在 ±{half:.{dg}f}{unit} 以內，九成在 ±{ninety:.{dg}f}{unit} 以內；'
            f'最大一天 {v(big_m)}（{big_d}）。</p>'
            f'<p>最新一天（{last_d}）{v(last_m)}：{how}。</p>'
            f'<p class="note">這是過去一年的實際紀錄，不是預測；市場緊張時，會連續好幾天震得比平常大。</p></div>')


# ---------- 四季（2026-12-26 Robert）：規則在 scripts/seasons.py，這裡只管畫面 ----------
# 顏色（2026-12-26 Robert：要直觀）：春綠、夏紅、秋橘、冬藍白。深淺拉開，色弱也分得出相鄰的季節；旁邊一定有「春夏秋冬」的字，不單靠顏色
SEASON_COLORS = dict(zip("春夏秋冬", ("#6cc070", "#e0393e", "#f2952e", "#b9dcfb")))
SEASON_RULES = [("春", "從冬天的低點漲 20%"), ("夏", "收盤創一年新高"), ("秋", "從高點跌 10%"), ("冬", "從高點跌 20%")]
SEASON_MARKETS = [("tw", "taiex", "台灣", "加權指數"), ("us", "spx", "美國", "標普 500")]
WINTER_ROWS = 8     # 過去的冬天最多列幾個（最近的在上面）


def seal(x):
    return f'<span class="seal" style="background:{SEASON_COLORS[x]}">{x}</span>'


def minus(v, dg=1):
    return f"{'−' if v < 0 else '+'}{abs(v):.{dg}f}%"


def season_now(s):
    """這個市場現在的季節。資料不到兩年就不判斷。"""
    if len(s) < 2 * SE.YEAR:
        return None
    states, why = SE.walk(s)
    sp = SE.spells(states)
    k, a, b = sp[-1]
    hi = max(range(len(s)), key=lambda i: s[i][1])                 # 歷史最高收盤（和走勢圖下面的「距最高點」同一個）
    low = min(range(hi, len(s)), key=lambda i: s[i][1])            # 從那之後最低
    ma = sum(v for _, v in s[-SE.YEAR:]) / SE.YEAR
    name = SE.NAMES[k]
    short = {"春": "從低點漲超過 20%", "夏": "創新高後，沒跌到 10%", "秋": "跌過 10%，還沒創新高", "冬": why.get(a) or "從高點跌超過 20%"}[name]
    # 面板裡寫完整：為什麼進這一季、為什麼還沒換季
    enter = why.get(a) or dict(SEASON_RULES)[name]
    stay = {"春": "還沒創一年新高，所以還是春天。", "夏": "之後還沒從高點跌 10%，所以還是夏天。", "秋": "還沒創一年新高，所以還是秋天。", "冬": "還沒從低點漲 20%，所以還是冬天。"}[name]
    return {"s": s, "states": states, "spells": sp, "name": name, "start": a, "days": b - a + 1, "short": short, "enter": enter, "stay": stay,
            "hi": hi, "low": low, "dd": (s[-1][1] / s[hi][1] - 1) * 100, "deep": (s[low][1] / s[hi][1] - 1) * 100,
            "ma": (s[-1][1] / ma - 1) * 100}


def season_block(series_map):
    """首頁的兩張季節卡。2026-12-25 的「氣候」（離高點、離年線）併進來，不另外放一塊。點卡片開面板看憑什麼。"""
    cards = ""
    for key, code, place, idx in SEASON_MARKETS:
        n = season_now(series_map.get(code) or [])
        if not n:
            continue
        far = f"離高點 {minus(n['dd'])}" if n["dd"] <= -0.05 else "就在最高點"
        line = f"年線{'上方' if n['ma'] > 0 else '下方'} {abs(n['ma']):.1f}%" if abs(n["ma"]) >= 0.05 else "正好在年線"
        cards += (f'<a class="season" href="#i-season-{key}" aria-haspopup="dialog" style="border-left-color:{SEASON_COLORS[n["name"]]}">{seal(n["name"])}'
                  f'<span class="sbody"><span class="st">{flags(code)}{place}<span class="sd">第 {n["days"]} 個交易日</span></span>'
                  f'<b>{n["short"]}</b><span class="sn"><span>{far}</span><span>{line}</span></span></span>'
                  '<span class="sgo" aria-hidden="true">›</span></a>')
    if not cards:
        return ""
    return (f'<section class="seasons" id="seasons"><h2>四季：現在是什麼季節</h2>{cards}'
            '<p>季節看的是這幾個月，說的是<b>現在</b>。點一下看憑什麼，和接下來可能是什麼季節。</p></section>')


def season_lamps(key, series_map):
    """佐證：和自己的歷史比，最高的 1/4 偏熱、最低的 1/4 偏冷。不影響季節。回傳 (佐證列, 另外看的標題, 說明, 列)"""
    m = lambda code: series_map.get(code) or []
    gap = lambda code, name: (name, SE.ma_gap(m(code)), minus, False)
    shake = lambda code: ("近 60 天，平常一天震多大", SE.shake(m(code)), lambda v: f"±{v:.1f}%", True)
    if key == "tw":
        rows = [gap("taiex", "加權指數離年線"), shake("taiex"),
                ("上市成交金額，近 20 天比一年平均", SE.vs_year(load("turnover"), 20), lambda v: minus(v, 0), False),
                ("上市融資餘額，比一年平均", SE.vs_year(load("margin"), 1), lambda v: minus(v, 0), False), gap("otc", "櫃買指數離年線")]
        ndc = [r for r in load_ndc() if r[1] is not None]
        side = ("景氣另外看", "景氣和股市不一定同步，所以分開寫，不混在一起平均。", [(f"國發會景氣燈號（{int(ndc[-1][0][5:7])} 月）", [r[1] for r in ndc], lambda v: f"{ndc[-1][2]}燈 {v} 分", False)]) if ndc else ("", "", [])
    else:
        rows = [gap("spx", "標普 500 離年線"), shake("spx"), ("VIX 恐慌指數", [v for _, v in m("vix")], lambda v: f"{v:.1f}", True),
                gap("hyg", "高收益債 ETF 離年線"), gap("sox", "費城半導體離年線")]
        pe = load("spx_pe")
        side = ("貴不貴另外看", "本益比看的是股價貴不貴，和現在哪一季是兩回事，所以分開寫。", [("標普 500 本益比（估計）", [v for _, v in pe], lambda v: f"{v:.2f} 倍", False)]) if pe else ("", "", [])
    done = lambda rs, least: [(name, fmt(v[-1]), lp) for name, v, fmt, up in rs if v and (lp := SE.lamp(v, up, least))]
    return done(rows, SE.MIN_HISTORY), side[0], side[1], done(side[2], 120)   # 景氣、本益比是每月一筆，10 年＝120 筆就夠比


def lamp_list(rows):
    color = {"偏冷": SEASON_COLORS["冬"], "普通": "#8f8d87", "偏熱": SEASON_COLORS["夏"]}
    return '<ul class="lamps">' + "".join(f'<li><span>{a}</span><b>{v}</b><span class="lp"><i style="background:{color[k]}"></i>{k}</span></li>'
                                          for a, v, k in rows) + "</ul>"


def season_next(code, n):
    """面板最前面：接下來可能是什麼季節（機率），和以前猜得準不準。這裡只管畫面，數字是 season_forecast.py 記在 data/season_forecast.csv、最後一份三期都齊的"""
    log = SF.read_log()
    f = SF.latest(log, code)
    if not f:                                                      # 一份齊的都沒有：只空這一塊，其他照常（2026-12-30）
        return '<div class="fact"><h3>接下來可能是什麼季節</h3><p class="nxw">這次的預測待補，算好會自動出現。</p></div>'

    def when(days):                                                # 幾個交易日後大約是幾月（一年約 240 個交易日）
        d = dt.date.fromisoformat(f["date"]) + dt.timedelta(days=round(days * 365 / SE.YEAR))
        return d, f"{d.month} 月{'初' if d.day <= 10 else '中' if d.day <= 20 else '底'}"

    def row(name, small, p, cls=""):
        p = SF.fives(p)
        words = "・".join(f"{SE.NAMES[k]} {p[k]}%" for k in sorted(range(4), key=lambda k: -p[k]) if p[k])
        bar = "".join(f'<i style="flex:{x};background:{SEASON_COLORS[SE.NAMES[k]]}"></i>' for k, x in enumerate(p) if x)
        return f'<div{cls}><p><b>{name}<small>{small}</small></b><span>{words}</span></p><div class="nb" aria-hidden="true">{bar}</div></div>'

    seen = [x for x in n["states"] if x is not None]
    rows = (row("1 個月後", when(20)[1], f[20]) + row("3 個月後", when(60)[1], f[60], ' class="big"') + row("半年後", "僅供參考", f[120])
            + row("平常", "歷史平均", [seen.count(k) / len(seen) * 100 for k in range(4)], ' class="usual"'))
    exam, done, names = SF.MODEL["exam"][code], SF.score(log, code), dict(zip(SF.DAYS, ("1 個月", "3 個月", "半年")))
    miss, since = exam["miss"], done["since"]
    first = when(20)[0] if since == f["date"] else dt.date.fromisoformat(since) + dt.timedelta(days=round(20 * 365 / SE.YEAR))
    kept = [f"{names[d]}後的對過 {done[d][0]} 次、猜中 {done[d][1]} 次" for d in SF.DAYS if done[d][0]]
    kept = "；".join(kept) + "。" if kept else f"第一次對答案約 {first.year} 年 {first.month} 月{'初' if first.day <= 10 else '中' if first.day <= 20 else '底'}。"
    old = "" if f["date"] == n["s"][-1][0] else f"（用 {f['date']} 的收盤算的）"
    return f"""<div class="fact"><h3>接下來可能是什麼季節{old}</h3><div class="nx">{rows}</div></div>
  <div class="fact"><h3>以前猜得準嗎</h3><ul class="nok">
    <li>3 個月後的季節，過去 {exam["times"]} 次猜中 <b>{exam["hit"]}%</b>；直接猜「不變」是 {exam["same"]}%</li>
    <li>說 70% 的時候，真的發生的大約就是 70%（六個指數合計）</li>
    <li class="no"><b>看不到突然的大跌</b>：{miss["date"]} 說 3 個月後有 {miss["chance"]}% 還是{miss["said"]}天，結果是{miss["was"]}天</li></ul>
    <p class="note">從今天的位置，用過去的漲跌模擬兩萬條可能的走勢，數一數落在哪一季，再照過去的偏差修正。半年後只比歷史平均準一點；一年後就猜不準了，所以不寫。只是機率，不是買賣訊號。</p>
    <p class="note">{since} 起每個交易日記一次，到期自動對答案：{kept}</p></div>"""


def season_door(n):
    """換季還差多少：規則算出來的門檻（seasons.py 的 doors），不是預測"""
    p = [v for _, v in n["s"]]
    now, at = p[-1], dict(SE.doors(p))
    def to(season):
        x = at[season]
        return f"<b>{x:,.0f}</b>（{'再漲' if x >= now else '再跌'} {abs(x / now - 1) * 100:.1f}%）"
    if n["name"] == "冬":
        lo = at[SE.SPRING] / (1 + SE.REBOUND)
        day = min(n["s"][n["start"]:], key=lambda x: abs(x[1] - lo))[0]
        say = f"從冬天的低點 {lo:,.0f}（{day}）漲回 {(now / lo - 1) * 100:.1f}% 了，漲滿 20% 才換春天：要到 {to(SE.SPRING)}。如果再跌破低點，就從新的低點重新算。"
    elif n["name"] == "秋":
        say = f"漲到 {to(SE.SUMMER)}就回夏天；跌到 {to(SE.WINTER)}就入冬。"
    elif n["name"] == "夏":
        say = f"跌到 {to(SE.AUTUMN)}就入秋。再創新高，這個價位會跟著往上。"
    else:
        say = f"漲到 {to(SE.SUMMER)}就到夏天；跌到 {to(SE.WINTER)}就回冬天。"
    return f'<div class="fact"><h3>換季還差多少</h3><p>{say}都看收盤。</p></div>'


WAY = 60    # 「這一路上」看幾個交易日（和 3 個月後的季節同一個長度）


def season_way(n, idx):
    """這一路上會晃多大（2026-12-30，墨羽提的）：只數真的發生過的，不是預測。漲跌兩邊都寫；例子固定用最近走完的一段，不挑"""
    s = n["s"]
    p = [v for _, v in s]
    runs = [(min(w) / a - 1, max(w) / a - 1, w[-1] / a - 1) for a, w in ((p[i], p[i + 1:i + WAY + 1]) for i in range(len(p) - WAY))]
    pct = lambda ok: 100 * sum(map(ok, runs)) / len(runs)
    rows = ""
    for word, ever, end, color in (("低", pct(lambda r: r[0] <= -.1), pct(lambda r: r[2] <= -.1), DN), ("高", pct(lambda r: r[1] >= .1), pct(lambda r: r[2] >= .1), UP)):
        rows += (f'<div><p><b>曾經{word}一成以上</b><span>{ever:.0f} 段</span></p><div class="wb" aria-hidden="true"><i style="width:{ever:.1f}%;background:{color}"></i>'
                 f'<i style="width:{end:.1f}%;background:{color}"></i></div><p class="we">這 {ever:.0f} 段裡，有 {end:.0f} 段到最後一天還{word}一成以上</p></div>')
    a, w = p[-WAY - 1], p[-WAY - 1:]
    z = [(x / a - 1) * 100 for x in w]
    top, bot = max(z), min(z)
    X, Y = (lambda i: i / WAY * 1000), (lambda x: 4 + 92 * (top - x) / (top - bot))
    k = z.index(bot)
    line = " ".join(f"{X(i):.0f},{Y(x):.1f}" for i, x in enumerate(z))
    tail = f"途中最低 {minus(bot)}（{s[-WAY - 1 + k][0]}），走到最後是 {minus(z[-1])}。" if bot < -0.05 else f"途中沒有低於起點，走到最後是 {minus(z[-1])}。"
    return f"""<div class="fact"><h3>這一路上，會晃多大</h3>
    <p>{s[0][0][:4]} 年以來，隨便挑一天當起點，往後 {WAY} 個交易日（約 3 個月）只看收盤。平均每 100 段裡：</p><div class="way">{rows}</div>
    <details class="wex"><summary>看最近的一段：{s[-WAY - 1][0]} 到 {s[-1][0]}</summary>
      <div class="wpl" role="img" aria-label="{idx} {s[-WAY - 1][0]} 到 {s[-1][0]}，{tail}"><svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><path d="M0 {Y(0):.1f}H1000" stroke="#8f8d87" stroke-dasharray="4 4" vector-effect="non-scaling-stroke"/><polyline points="{line}" fill="none" stroke="#c9c7c0" stroke-width="2" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg></div>
      <p>{tail}虛線是起點。</p></details>
    <p class="note">數的是過去真的發生過的，不是預測。起點每天往後挪一天，同一次大跌會被數很多次。</p></div>"""


def season_history(n):
    """走勢線（等比例刻度）＋下面一條季節色帶。圖形隨寬度伸縮，年份用文字另外放，才不會跟著變形。"""
    s, sp = n["s"], n["spells"]
    a0 = sp[0][1]
    day = lambda i: dt.date.fromisoformat(s[i][0]).toordinal()
    x0, x1 = day(a0), day(len(s) - 1)
    X = lambda i: (day(i) - x0) / (x1 - x0) * 1000
    idx = sorted({*range(a0, len(s), max(1, (len(s) - a0) // 500)), n["hi"], n["low"], len(s) - 1})   # 約 500 點就夠畫；高點、低點一定留著
    lo, hi = math.log(min(s[i][1] for i in idx)), math.log(max(s[i][1] for i in idx))
    line = " ".join(f"{X(i):.1f},{2 + 74 * (1 - (math.log(s[i][1]) - lo) / (hi - lo)):.1f}" for i in idx)
    band = ""
    for j, (k, a, _) in enumerate(sp):
        end = X(sp[j + 1][1]) if j + 1 < len(sp) else 1000
        band += f'<rect x="{X(a):.1f}" y="84" width="{max(end - X(a), 1):.1f}" height="16" fill="{SEASON_COLORS[SE.NAMES[k]]}"/>'
    y0, y1 = int(s[a0][0][:4]) + 1, int(s[-1][0][:4])
    step = 5 if y1 - y0 < 35 else 10
    years = "".join(f'<span style="left:{(dt.date(y, 1, 1).toordinal() - x0) / (x1 - x0) * 100:.1f}%">{y}</span>'
                    for y in range(y0 + -y0 % step, y1 + 1, step))
    return (f'<div class="shist" role="img" aria-label="{s[a0][0][:4]} 年到現在的走勢和季節，每個冬天的日期列在下面的表格">'
            f'<svg viewBox="0 0 1000 100" preserveAspectRatio="none" aria-hidden="true"><polyline points="{line}" fill="none" stroke="#c9c7c0" stroke-width="1.5" '
            f'vector-effect="non-scaling-stroke" stroke-linejoin="round"/>{band}</svg><div class="syears" aria-hidden="true">{years}</div></div>')


def season_winters(n):
    """過去的冬天：日期、多長、那段期間離當時的歷史高點最多跌到哪。資料一開始就在冬天的那個不知道真正的開頭，不算。"""
    s, sp = n["s"], n["spells"]
    W = [x for j, x in enumerate(sp) if x[0] == SE.WINTER and j > 0]
    done = [x for x in W if x is not sp[-1]]
    if not done:
        return ""
    top, peaks = 0, []
    for _, v in s:
        top = max(top, v)
        peaks.append(top)
    rows = ""
    for x in reversed(W[-WINTER_ROWS:]):
        now = x is sp[-1]
        deep = min(s[i][1] / peaks[i] - 1 for i in range(x[1], x[2] + 1)) * 100
        rows += (f'<tr{" class=now" if now else ""}><td>{s[x[1]][0][:7]} → {"現在" if now else s[sp[sp.index(x) + 1][1]][0][:7]}</td>'
                 f'<td class="num">{x[2] - x[1] + 1}</td><td class="num">{minus(deep)}</td></tr>')
    L = [b - a + 1 for _, a, b in done]
    cold, every = SE.after_a_year(s, n["states"], SE.WINTER), SE.after_a_year(s, n["states"])
    return (f'<div class="fact"><h3>以前的冬天</h3><p>{s[sp[0][1]][0][:4]} 年以來，完整過完的冬天有 {len(L)} 個，最短 {min(L)} 個交易日、最長 {max(L)}，'
            f'中間的約 {statistics.median(L):.0f}。{f"最近 {WINTER_ROWS} 個：" if len(W) > WINTER_ROWS else ""}</p>'
            '<div class="tbl"><table><thead><tr><th scope="col">開始 → 結束</th><th scope="col">交易日</th><th scope="col">離當時歷史高點最深</th></tr></thead>'
            f'<tbody>{rows}</tbody></table></div>'
            f'<p class="note">冬天裡的每一天，往後一年平均 {minus(cold)}；全部日子平均 {minus(every)}（不含股息）。只有 {len(L)} 個冬天，樣本少，'
            '看不出冬天之後比較會漲還是比較會跌。</p></div>')


def season_panel(key, code, place, idx, series_map):
    n = season_now(series_map.get(code) or [])
    if not n:
        return ""
    s, name = n["s"], n["name"]
    f = lambda i: f"{s[i][1]:,.2f}（{s[i][0]}）"
    now = f"{s[n['start']][0]} 起進入{name}天：{idx}{' ' if idx[-1].isdigit() else ''}{n['enter']}。{n['stay']}</p><p>"
    if n["dd"] <= -0.05:
        now += f"高點（歷史最高收盤）{f(n['hi'])}，之後最低 {f(n['low'])}，最深跌 {abs(n['deep']):.1f}%；現在 {s[-1][1]:,.2f}，離高點 <b>{minus(n['dd'])}</b>。"
    else:
        now += f"現在就在歷史最高收盤 {f(n['hi'])}。"
    rows, side_t, side_n, side = season_lamps(key, series_map)
    cold, hot = (sum(k == x for *_, k in rows) for x in ("偏冷", "偏熱"))
    count = "、".join(f"{c} 項{x}" for c, x in ((cold, "偏冷"), (hot, "偏熱")) if c) or "都普通"
    # 圖例放在圖的上面，先知道顏色是什麼意思再看圖；.sbox 整塊可以分享、存圖（chart.js 的 seasonImage）
    legend = "".join(f'<li><i style="background:{SEASON_COLORS[x]}"></i><span><b>{x}天</b>{t}</span></li>' for x, t in SEASON_RULES)
    far = f"離高點 {minus(n['dd'])}" if n["dd"] <= -0.05 else "就在最高點"
    body = f"""<div class="facts sfacts">
  {season_next(code, n)}
  {season_door(n)}
  {season_way(n, idx)}
  <div class="fact"><h3>為什麼是{name}天</h3><p>{now}</p></div>
  <div class="fact"><h3>佐證：{len(rows)} 項裡{' ' if cold or hot else ''}{count}</h3>{lamp_list(rows)}
    <p class="note">和自己過去的紀錄比：排在最高的 1/4 叫偏熱，最低的 1/4 叫偏冷；震盪和 VIX 越大算越冷。只是佐證，不影響季節。</p></div>
  {f'<div class="fact"><h3>{side_t}</h3>{lamp_list(side)}<p class="note">{side_n}</p></div>' if side else ""}
  <div class="fact"><h3>{s[n["spells"][0][1]][0][:4]} 年以來的季節</h3>
    <div class="sbox" data-last="{s[-1][0]}" data-src="{SRC_OF.get(code, "Yahoo Finance")}" data-line="{s[n["start"]][0]} 起 · {far}">
      <ul class="srules" aria-label="圖例">{legend}</ul>
      {season_history(n)}
      {XP_MENU}
    </div>
    <p class="note">只看每天收盤價，台灣、美國同一套規則。一年＝{SE.YEAR} 個交易日；「高點」是這一輪的最高收盤，不一定是歷史最高。春天又跌 20%，或跌破冬天的低點，會回到冬天。</p></div>
  {season_winters(n)}
</div>"""
    return panel(f"season-{key}", f"{place}的季節", f"{idx} · 資料到 {s[-1][0]}", f'<span class="sval">{seal(name)}{name}天</span>', f"第 {n['days']} 個交易日", "#c9c7c0", "", body, flags(code))


def facts_block(code, kind, s):
    """展開後、走勢圖下面的固定數字。價格類：距最高點、52 週高低、過去大跌；點數類只有 52 週高低。"""
    if len(s) < 2:
        return ""
    last_d, last_v = s[-1]
    cut = (dt.date.fromisoformat(last_d) - dt.timedelta(days=365)).isoformat()
    win = [x for x in s if x[0] > cut]
    hi_d, hi_v = max(win, key=lambda x: x[1])
    lo_d, lo_v = min(win, key=lambda x: x[1])
    pos = (last_v - lo_v) / (hi_v - lo_v) * 100 if hi_v > lo_v else 50
    f = lambda v: fmt_value(code, v)
    rng = "52 週" if s[0][0] <= cut else f"{'上市以來' if code in LISTED_LATE else '有資料以來'}（{s[0][0]} 起）"   # 2026-11-29：SpaceX 上市不到一年
    parts = [f"""<div class="fact">
    <h3>{rng}{"單日最大賣超、買超" if kind == "flow" else "高低"}</h3>
    <div class="range" role="img" aria-label="{rng}最低 {f(lo_v)}，最高 {f(hi_v)}，現在 {f(last_v)}，在區間的 {pos:.0f}% 位置">
      <span class="bar"><i style="left:{pos:.1f}%"></i></span>
      <span class="lo">{f(lo_v)}<small>{lo_d}</small></span><span class="hi">{f(hi_v)}<small>{hi_d}</small></span>
    </div>
  </div>"""]
    vol = swing_fact(code, kind, s)
    if vol:
        parts.append(vol)
    if kind != "price":
        return f'<div class="facts">{"".join(parts)}</div>'

    peak, eps = drawdowns(s)
    ath_d, ath_v = s[peak]
    dd = (last_v / ath_v - 1) * 100
    if dd > -0.05:
        now = f"現在就在歷史最高點附近（{ath_d}，{f(ath_v)}）。"
    else:
        now = f'距歷史最高點 <b style="color:{DN}">−{abs(dd):.1f}%</b>（最高點 {ath_d}，{f(ath_v)}）。'
    ongoing = eps[-1] if eps and eps[-1][2] is None else None
    if ongoing:
        p_, t_, _ = ongoing
        depth = (s[t_][1] / s[p_][1] - 1) * 100
        if t_ == len(s) - 1:                         # 谷底就是今天：跌幅和上一句一樣，不重複寫
            now += f"從高點下跌到現在 {span_text(s[p_][0], last_d)}，還沒回到前高。"
        elif depth <= -5:
            now += f"這一波最深跌到 −{abs(depth):.1f}%（{s[t_][0]}），從高點算起已 {span_text(s[p_][0], last_d)}，還沒回到前高。"
    parts.insert(0, f'<div class="fact"><h3>距最高點</h3><p>{now}</p></div>')

    big = [e for e in eps if (s[e[1]][1] / s[e[0]][1] - 1) * 100 <= BEAR]
    since = s[0][0][:4]
    pays = code not in ("gold", "btc")   # 黃金、比特幣沒有股息
    basis = "指數" if code in ("taiex", "otc", "spx", "dji", "ixic", "sox") else "價格"
    if big:
        done = [e for e in big if e[2] is not None]
        rec = sorted((dt.date.fromisoformat(s[r][0]) - dt.date.fromisoformat(s[t][0])).days / 30.44 for _, t, r in done)
        med = ""
        if rec:
            m = rec[len(rec) // 2] if len(rec) % 2 else (rec[len(rec) // 2 - 1] + rec[len(rec) // 2]) / 2
            med = f"已回到前高的 {len(done)} 次，從谷底回到前高的時間中位數約 {m:.0f} 個月。"
        rows = []
        ep = lambda d: (dt.date.fromisoformat(d) - EPOCH).days
        for p_, t_, r_ in reversed(big[-FACT_ROWS:]):
            depth = (s[t_][1] / s[p_][1] - 1) * 100
            # 2026-12-25（Robert）：寫出哪個月回到前高，數字才對得回圖上；手機窄的時候日期換到下一行
            back = f'{span_text(s[t_][0], s[r_][0])}<wbr><span class="nw">（{s[r_][0][:7]}）</span>' if r_ is not None else "還沒回到"
            cls = ' class="now"' if r_ is None else ""
            end = s[r_][0] if r_ is not None else last_d
            # 2026-11-23：點日期，走勢圖切到「最長」，從高點到回到前高塗一段底色
            under = span_text(s[p_][0], end)
            label = f"{'水面下' if r_ is not None else '從高點到現在'} {under}"
            btn = (f'<button type="button" class="ddbtn" aria-pressed="false" data-a="{ep(s[p_][0])}" data-b="{ep(end)}" '
                   f'data-label="{label}">{s[p_][0][:7]} → {s[t_][0][:7]}</button>')
            rows.append(f'<tr{cls}><td>{btn}</td><td class="num" style="color:{DN}">−{abs(depth):.1f}%</td>'
                        f'<td class="num">{span_text(s[p_][0], s[t_][0])}</td><td class="num back">{back}</td></tr>')
            inner = deepest_inside(s, t_, r_) if r_ is None or (dt.date.fromisoformat(end) - dt.date.fromisoformat(s[t_][0])).days > 3 * 365 else None
            if inner:
                (hd, hv), (ld, lv), d = inner
                rows.append(f'<tr class="inside"><td colspan="4">這段期間裡，還從 {hd}（{fmt_value(code, hv)}）跌到 {ld}（{fmt_value(code, lv)}），'
                            f'<span style="color:{DN}">−{abs(d):.1f}%</span>；因為沒有回到前高，不另外算一次。</td></tr>')
        more = f"（只列最近 {FACT_ROWS} 次）" if len(big) > FACT_ROWS else ""
        parts.append(f"""<div class="fact">
    <h3>過去跌超過 {abs(BEAR):.0f}% 的幾次</h3>
    <p>{since} 年以來共 {len(big)} 次{more}。{med}「回到前高」從谷底起算。</p>
    <div class="tbl"><table>
      <thead><tr><th scope="col">高點 → 谷底</th><th scope="col">最大跌幅</th><th scope="col">跌了多久</th><th scope="col">回到前高</th></tr></thead>
      <tbody>{"".join(rows)}</tbody>
    </table></div>{f'<p class="note">只算{basis}、不含股息；{"" if basis == "指數" else "有配息的話，"}把股息算進去會更早回到前高。</p>' if pays else ""}
  </div>""")
    else:
        parts.append(f'<div class="fact"><h3>過去跌超過 {abs(BEAR):.0f}% 的幾次</h3><p>{since} 年以來沒有從前高跌超過 {abs(BEAR):.0f}% 過。</p></div>')
    parts.append(f'<p class="note">用每天收盤價計算，{since} 年起{"；不含股息或配息，和實際持有的報酬會有差距" if pays and not big else ""}。只是歷史紀錄，不代表之後會怎麼走。</p>')
    return f'<div class="facts">{"".join(parts)}</div>'


# ---------- 互動走勢圖（瀏覽器端，純 JavaScript，不用套件） ----------
CHART_JS = js("chart.js")


# ---------- 回測頁（第 6 輪，2026-11-23）：website/backtest.html ----------
sys.path.insert(0, str(Path(__file__).resolve().parent))   # python -I 不會把程式所在資料夾放進搜尋路徑
import backtest as bt   # noqa: E402
import seasons as SE    # noqa: E402
import season_forecast as SF    # noqa: E402

BT_NAMES = {"taiex": "加權指數", "spx": "標普 500", "qqq": "那斯達克 100（QQQ）"}

BT_CSS = css("shared.css") + "\n"


def _x(m):
    return f"{m:.1f} 倍" if m < 100 else f"{m:.0f} 倍"


def backtest_page(series_map, ndc, w, built, nav_links, has_ndc):
    """回測頁：作者的長期原則＋年線進出、藍燈紅燈兩個回測。數字每次建站用最新資料重算。"""
    ma_rows, as_of = [], ""
    for code in bt.MA_MARKETS:
        s = series_map.get(code) or []
        r = bt.ma_backtest(s)
        if not r:
            continue
        as_of = max(as_of, r["end"])
        bh, st = r["bh"], r["st"]
        win_bh = bh["mult"] >= st["mult"]
        fee = ""
        if code == "taiex":   # 台股的交易成本有官方費率，另外算一次扣成本後
            rf = bt.ma_backtest(s, fee_buy=bt.TW_FEE_BUY, fee_sell=bt.TW_FEE_SELL)
            fee = (f'<tr><td class="muted">　扣台股交易成本後</td><td></td><td></td>'
                   f'<td>{_x(rf["st"]["mult"])}（{rf["st"]["cagr"]:.1f}%）</td><td></td><td></td></tr>')
        ma_rows.append(
            f'<tr><td>{BT_NAMES[code]}<br><span class="muted">{r["start"][:4]}–{r["end"][:4]}</span></td>'
            f'<td class="{"win" if win_bh else ""}">{_x(bh["mult"])}（{bh["cagr"]:.1f}%）</td><td>{bh["mdd"]:.0f}%</td>'
            f'<td class="{"" if win_bh else "win"}">{_x(st["mult"])}（{st["cagr"]:.1f}%）</td><td>{st["mdd"]:.0f}%</td>'
            f'<td>{r["switches"]}</td></tr>{fee}')
    ndc_html = ""
    if has_ndc and series_map.get("taiex"):
        lights = [(m, l, sc) for m, sc, l, *_ in ndc if sc is not None]
        r = bt.ndc_backtest(series_map["taiex"], lights)
        trades = "".join(
            f'<tr><td>{t["buy_month"]} 藍</td><td>{t["buy_date"]}</td><td>{t["buy"]:,.0f}</td>'
            f'<td>{(t["sell_month"] + " 紅") if t["sell_month"] else "—"}</td><td>{t["sell_date"] or "還抱著"}</td>'
            f'<td>{t["sell"]:,.0f}</td><td>{t["ret"]:+.1f}%</td></tr>' for t in r["trades"])
        ll = r["last_light"]
        bh, st = r["bh"], r["st"]
        win_bh = bh["mult"] >= st["mult"]
        done = sum(1 for t in r["trades"] if t["sell_month"])
        ndc_html = f"""<section>
  <h2>景氣燈號：藍燈買、紅燈賣</h2>
  <p>國發會景氣燈號出現藍燈（9–16 分）就全部買進加權指數，出現紅燈（38–45 分）就全部賣出，再等下一次藍燈；一開始是現金。燈號約在下個月 27 日才公布，所以 M 月的燈號用 M+2 月第一個交易日的收盤價進出。</p>
  <div class="tbl"><table>
    <thead><tr><th scope="col">{r["start"][:4]}–{r["end"][:4]}</th><th scope="col">倍數（年化）</th><th scope="col">最大跌幅</th><th scope="col">在市場裡</th></tr></thead>
    <tbody>
      <tr><td>長期持有</td><td class="{"win" if win_bh else ""}">{_x(bh["mult"])}（{bh["cagr"]:.1f}%）</td><td>{bh["mdd"]:.0f}%</td><td>100%</td></tr>
      <tr><td>藍燈買、紅燈賣</td><td class="{"" if win_bh else "win"}">{_x(st["mult"])}（{st["cagr"]:.1f}%）</td><td>{st["mdd"]:.0f}%</td><td>{r["in_mkt"]:.0f}%</td></tr>
    </tbody>
  </table></div>
  <p>{r["years"]:.0f} 年裡只有 {done} 次完整的藍燈買、紅燈賣。燈號反映的是已經發生的景氣，比股市慢：2000 年和 2008 年兩次大跌，這個做法都是抱著股票跌下去，最大跌幅沒有比較小。</p>
  <div class="tbl"><table>
    <thead><tr><th scope="col">買進燈號</th><th scope="col">買進日</th><th scope="col">點數</th><th scope="col">賣出燈號</th><th scope="col">賣出日</th><th scope="col">點數</th><th scope="col">漲跌</th></tr></thead>
    <tbody>{trades}</tbody>
  </table></div>
  <p class="muted">燈號資料到 {ll[0]}（{ll[1]}燈 {ll[2]} 分）。</p>
</section>"""

    body = f"""<div class="doc">
<section>
  <h1>長期來看</h1>
  <p class="lead">這個小工具的出發點：長期持有台灣、美國這樣長期向上的整體市場，加上不被斷頭的資金管理（不借錢、不加槓桿、持股比例放在自己睡得著的程度）。</p>
  <p>網站上的均線、本益比、景氣燈號，是用來看清現在的環境、穩住心情的儀表板，不是進出訊號。下面兩個回測，是為什麼這樣想。這裡沒有分析任何單一個股；這是作者自己的做法，不是給你的投資建議。</p>
</section>
<section>
  <h2>年線進出 vs 長期持有</h2>
  <p>年線進出：收盤在年線（240 個交易日平均）上方就持有，跌破就全部賣出，站回去再買；當天收盤判斷、隔天收盤才動作。長期持有從同一天買進，之後不動。</p>
  <div class="tbl"><table>
    <thead><tr><th scope="col">市場</th><th scope="col">長期持有<br>倍數（年化）</th><th scope="col">最大<br>跌幅</th><th scope="col">年線進出<br>倍數（年化）</th><th scope="col">最大<br>跌幅</th><th scope="col">進出<br>次數</th></tr></thead>
    <tbody>{"".join(ma_rows)}</tbody>
  </table></div>
  <p>看得出來的事：</p>
  <ul>
    <li>年線進出最大的好處是跌得比較淺，大盤的最大跌幅少了三分之一以上。</li>
    <li>代價是幾十年要進出一兩百次以上，每一次都要照規則執行，而且常常剛賣就漲回來。</li>
    <li>報酬：歷史最長的標普 500 是長期持有大幅領先。加權指數不算成本時差不多，扣掉台股的手續費和證交稅後，長期持有明顯領先。那斯達克 100 的資料從 2000 年網路泡沫最高點附近開始，長期持有一開始就跌了八成多，這個起點對長期持有特別不利。</li>
    <li>這裡都沒算股息。長期持有一直在市場裡，領到的股息比較多（台股一年約 3～4%），實際差距比表上更偏向長期持有。</li>
  </ul>
</section>
{ndc_html}
<section>
  <h2>方法和限制</h2>
  <ul>
    <li>只用每天收盤價（價格指數，不含股息），賣出後的現金沒算利息。</li>
    <li>交易成本只對加權指數另外算（手續費 0.1425%、證交稅 0.3%）；美股沒算。</li>
    <li>年化報酬＝期末倍數換算成每年平均。最大跌幅＝資產從前高跌到谷底最深的一次。</li>
    <li>這些是過去的紀錄，不代表之後會一樣。資料截至 {as_of}，每次網站更新都用最新資料重算。</li>
  </ul>
</section>
</div>"""
    nav = "".join(f'<a href="{h}"{" aria-current=page" if cur else ""}>{t}</a>' for h, t, cur in nav_links)
    page = f"""<!doctype html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>長期來看（回測）· market_weather</title>
<style>{BT_CSS}.brand .icon{{color:{WEATHER[w]['color']}}}</style>
</head>
<body>
<header class="site-header">
  <div class="hwrap">
    <a class="brand" href="index.html">{ICONS[w]}<span class="sr">今天{w}，回首頁，</span>market_weather</a>
    <nav aria-label="網站導覽">{nav}</nav>
  </div>
</header>
<main>
{body}
</main>
<footer class="site-footer">
  <div class="foot">
    <p>網頁更新於 {built}（台灣時間）。數字整理自公開資料，可能延遲或有誤，以原始來源為準；不構成投資建議，也不推介任何標的。</p>
    <p><a href="index.html">回到今天的天氣</a></p>
    <p><a href="https://robert3h.github.io/lsa711/">Robert Huang 黃星翰</a> 的小工具 · © 2026</p>
  </div>
</footer>
</body>
</html>
"""
    (OUT.parent / "backtest.html").write_text(themed(page, "backtest.html"), encoding="utf-8", newline="\n")
    return as_of


# ---------- 手冊頁（第 7 輪，2026-11-23）：website/guide.html ----------
# 圖由 工具/publish_guide.py 放進 website/guide/<比例>/01.jpg…（投影片原檔在 說明手冊/，產生器 工具/make_guide_v2.py）。
# 兩個比例都放，用翻頁書看（flip_book()；2026-12-24 前是左右滑）。
DECK_LABEL = {"16x9": ("電腦版 16:9", "頁"), "4x5": ("手機版 4:5", "張")}


def deck_sets(folder):
    """website/<folder>/<比例>/*.jpg（工具/publish_guide.py 放的）。"""
    base = OUT.parent / folder
    return {r: sorted((base / r).glob("*.jpg")) for r in DECK_LABEL}


def deck_downloads(folder, name, labels):
    """下載 PDF 的按鈕＋第幾版、出版日期、之後網站又改版幾次。"""
    # 2026-11-27 Robert：可以下載 PDF（publish_guide.py 把 PDF 和 JPG 放在同一個資料夾）
    pdfs = [(r, f) for r in labels for f in sorted((OUT.parent / folder / r).glob("*.pdf"))]
    dls = ""
    if pdfs:
        dls = ('<p class="dls">下載 PDF：' + "　".join(
            f'<a href="{folder}/{r}/{f.name}" download>{labels[r]}（{f.stat().st_size / 1048576:.1f} MB）</a>' for r, f in pdfs)
            + '</p>')
        # 2026-12-04 Robert：「手冊應該要標記出版日期，下載處也標註網站目前最新的版本日期」
        # 出版日期、版次從 PDF 檔名讀（<比例>_<名稱>_<YYYYMMDD>_v<版>.pdf）；網站版本＝歷史版本清單最新一筆
        m = re.search(r"_(\d{8})_v(\d+)\.pdf$", pdfs[0][1].name)
        site = site_version()
        if m:
            pub = f"{m.group(1)[:4]}-{m.group(1)[4:6]}-{m.group(1)[6:]}"
            line = f'第 {m.group(2)} 版 · 出版日期 {pub}'
            if site:
                later = sum(1 for v in site["all"] if v["date"] > pub)
                line += (f'　網站目前版本 {site["date"]}（{html.escape(site["title"])}）'
                         + (f'<br><span class="stale">手冊出版後網站又改版 {later} 次，畫面可能和手冊不完全一樣，以網站為準。</span>' if later else ""))
            dls += f'<p class="dls muted">{line}</p>'
    return dls


# ---------- 翻頁書（2026-12-24 Robert：「看起來可以有那種翻頁的效果，手機跟行動裝置比例各自不同」，參考他個人網站的星際護照） ----------
# 使用教學、維修日誌都用。直式 4:5：電腦攤開兩頁、手機一次一頁；橫式 16:9：一次一頁。沒有 JS 時是一排可以左右滑的圖。
# 翻法：按左右半邊、拖著翻、方向鍵、‹ ›、「跳到」選單、目錄頁直接點；最後一頁再按就回到封面。
BOOK_NAMES = {"4x5": "書本（直式）", "16x9": "投影片（橫式）"}
GUIDE_ALTS = ["封面：股市晴雨表使用教學，雙宇和子琦在登機門迎接", "目錄", "今天的天氣：大字、原因、季節卡、晴雨日曆", "四季①：現在的季節、接下來的機率、歷年的季節",
              "四季②：離換季多遠、這一路上會晃多大",
              "磚塊和面板：30 個指標一頁看完，點一塊打開走勢圖和細節",
              "走勢圖：選期間、看某一天、量一段", "比較①：挑指標", "比較②：看圖，由高到低", "分享・存圖：傳到 LINE 給家人",
              "走勢圖下面還有：河流圖、跌得多深、問子琦", "籌碼和風向：成交金額、三大法人、市場氣氛", "找路和設定：段落選單、深淺色、回測頁", "使用須知"]
BOOK_CSS = css("book.css") + "\n"

BOOK_JS = js("book.js")


def flip_book(folder, name, alts):
    """翻頁書的 HTML。圖和 toc.json 由 工具/publish_guide.py 放進 website/<folder>/<比例>/。alts＝{比例: 每一頁的替代文字}。"""
    sets = {r: v for r, v in deck_sets(folder).items() if v}
    order = [r for r in ("4x5", "16x9") if r in sets]
    same = len({len(v) for v in sets.values()}) == 1   # 兩個版本頁數一樣＝內容一對一（使用教學）；不一樣就在按鈕寫頁數（維修日誌）
    # 換了投影片忘了改文字時用「第幾頁」，不讓每日更新停下來
    alt = lambda r, i: alts[r][i] if len(alts.get(r, ())) == len(sets[r]) else f"{name} 第 {i + 1} 頁"

    def short(x):   # 「跳到」選單用的短名：「MX-…：標題」取標題，其他取冒號前面
        a, _, b = x.partition("：")
        return b if b and (a.startswith("MX-") or "封面" in b) else a
    strips, has_toc = "", False
    for r in order:
        f = OUT.parent / folder / r / "toc.json"
        has_toc |= f.exists()
        toc = html.escape(f.read_text(encoding="utf-8")) if f.exists() else ""
        strips += (f'<div class="bk-strip" data-r="{r}" data-a="{0.8 if r == "4x5" else 16 / 9:.5f}" data-toc="{toc}">'
                   + "".join(f'<img src="{folder}/{r}/{x.name}" alt="{html.escape(alt(r, i))}" data-t="{html.escape(short(alt(r, i)))}" loading="lazy">'
                             for i, x in enumerate(sets[r])) + "</div>")
    picks = "".join(f'<button type="button" data-r="{r}" aria-pressed="false">{BOOK_NAMES[r]}{"" if same else f" · {len(sets[r])} 頁"}</button>' for r in order)
    tip = "點左右兩邊或用手拖著翻" + ("，目錄裡的項目可以直接點。" if has_toc else "，也可以用選單跳到某一頁。")
    return f"""<div class="bk">
    <div class="bk-pick" role="group" aria-label="選擇版本" hidden>{picks}</div>
    {strips}
    <div class="bk-stage" tabindex="0" role="group" aria-label="{name}翻頁書，用左右方向鍵翻頁" hidden><div class="bk-book">
      <div class="bk-pg bk-l"><img alt=""><span class="bk-under"></span></div><div class="bk-pg bk-r"><img alt=""><span class="bk-under"></span></div>
      <div class="bk-leaf" aria-hidden="true" hidden><div class="bk-face bk-f"><img alt=""><i></i></div><div class="bk-face bk-b"><img alt=""><i></i></div></div>
    </div></div>
    <div class="bk-ctl" hidden><button type="button" class="prev" aria-label="上一頁">‹</button><span class="pos" aria-live="polite"></span><button type="button" class="next" aria-label="下一頁">›</button><select aria-label="跳到哪一頁"></select><button type="button" class="fs">全螢幕</button></div>
    <p class="bk-tip" hidden>{tip}</p>
  </div>
  {deck_downloads(folder, name, BOOK_NAMES)}"""


def site_version():
    """網站目前版本＝scripts/site_versions.json 最新一筆（snapshot_site.py 每次改版推上線前存的）。
    2026-12-05 起歷史版本不再放網站，只存本機壓縮檔；這份清單留在 scripts/，GitHub 上重建網站也讀得到。"""
    f = Path(__file__).resolve().parent / "site_versions.json"
    try:
        vs = json.loads(f.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not vs:
        return None
    last = max(vs, key=lambda v: (v["date"], vs.index(v)))
    return {"date": last["date"], "title": last.get("title", ""), "all": vs}


def guide_page(w, built, nav_links):
    """手冊頁：16:9、4:5 兩組使用教學。website/guide/ 沒有圖就不產生，回傳 False。"""
    if not any(deck_sets("guide").values()):
        return False
    body = f"""<div class="doc wide">
<section>
  <h1>使用教學</h1>
  <p>雙宇和子琦帶你看懂這個網站。前面六項每天都會用到，後面的有空再看。</p>
  {flip_book("guide", "使用教學", {"4x5": GUIDE_ALTS, "16x9": GUIDE_ALTS})}
  <p class="muted">想知道這個小工具是怎麼一步步改出來的？看<a href="logbook.html">維修日誌</a>。</p>
</section>
</div>"""
    page = doc_shell("使用教學 · market_weather", body, w, built, nav_links, BOOK_CSS, BOOK_JS)
    (OUT.parent / "guide.html").write_text(themed(page, "guide.html"), encoding="utf-8", newline="\n")
    return True


def doc_shell(title, body, w, built, nav_links, extra_css="", extra_js=""):
    """回測頁、手冊頁共用的外框：釘選頁首＋頁尾，樣式和首頁一致。"""
    nav = "".join(f'<a href="{h}"{" aria-current=page" if cur else ""}>{t}</a>' for h, t, cur in nav_links)
    js = f"<script>{extra_js}</script>" if extra_js else ""
    return f"""<!doctype html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{BT_CSS}{extra_css}.brand .icon{{color:{WEATHER[w]['color']}}}</style>
</head>
<body>
<header class="site-header">
  <div class="hwrap">
    <a class="brand" href="index.html">{ICONS[w]}<span class="sr">今天{w}，回首頁，</span>market_weather</a>
    <nav aria-label="網站導覽">{nav}</nav>
  </div>
</header>
<main>
{body}
</main>
<footer class="site-footer">
  <div class="foot">
    <p>網頁更新於 {built}（台灣時間）。數字整理自公開資料，可能延遲或有誤，以原始來源為準；不構成投資建議，也不推介任何標的。</p>
    <p><a href="index.html">回到今天的天氣</a> · <a href="guide.html">使用教學</a> · <a href="logbook.html">維修日誌</a></p>
    <p><a href="https://robert3h.github.io/lsa711/">Robert Huang 黃星翰</a> 的小工具 · © 2026</p>
  </div>
</footer>
{js}
</body>
</html>
"""


# ---------- 維修日誌頁（第 8 輪，2026-11-23）：website/logbook.html ----------
# 照 LSA 網站 /logbook/ 的做法：三個設計初衷，每張改裝卡分「讀者遇到什麼／○ 選擇這樣做／✕ 選擇不做」，加上 Robert 當天說的話。
# 卡片文字只寫在 scripts/logbook_data.py（投影片產生器 工具/make_logbook_v*.py 也讀它）。
# 卡片用 <details> 收折：平常只露編號、日期、標題，一眼掃完全部改裝；沒有 JS 也能開合，網址帶 #mx-… 時自動打開那一張。
import logbook_data as LBD   # noqa: E402

LB_CSS = css("logbook.css") + "\n"

# 維修日誌「依主題看」（2026-12-06，Robert：「卡片越來越多，是不是也可以分類一下」）：點一個主題只留那類卡片，三個初衷裡沒有卡片的整段先藏起來
LB_TOPIC_JS = js("logbook-topics.js")


# 主題按鈕的向量圖示（2026-12-07）：32×32、線條跟著文字顏色、每個只點一個重點色 #d97757（換主題時 themed() 會換成淺色版）
_TI = 'viewBox="0 0 32 32" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"'
TOPIC_ICON = {
    "": f'<svg {_TI}><rect x="5" y="5" width="9" height="9" rx="2"/><rect x="18" y="5" width="9" height="9" rx="2" fill="#d97757" stroke="#d97757"/>'
        '<rect x="5" y="18" width="9" height="9" rx="2"/><rect x="18" y="18" width="9" height="9" rx="2"/></svg>',
    "today": f'<svg {_TI}><circle cx="11" cy="11" r="4" fill="#d97757" stroke="#d97757"/><path d="M11 3v1.5M3 11h1.5M5.3 5.3l1.1 1.1M16.7 5.3l-1.1 1.1"/>'
             '<path d="M10 26h14a5 5 0 0 0 0-10 7 7 0 0 0-12.6 2.2A4 4 0 0 0 10 26z"/></svg>',
    "chart": f'<svg {_TI}><path d="M5 5v22h22"/><path d="M9 21l5-6 4 3 7-9"/><circle cx="25" cy="9" r="2.6" fill="#d97757" stroke="#d97757"/></svg>',
    "data": f'<svg {_TI}><path d="M5 27h22"/><rect x="7" y="16" width="4" height="8" rx="1"/><rect x="14" y="7" width="4" height="17" rx="1" fill="#d97757" stroke="#d97757"/>'
            '<rect x="21" y="12" width="4" height="12" rx="1"/></svg>',
    "share": f'<svg {_TI}><path d="M11.5 14.5l9-5M11.5 17.5l9 5"/><circle cx="8" cy="16" r="3.5"/><circle cx="24" cy="7.5" r="3.5" fill="#d97757" stroke="#d97757"/>'
             '<circle cx="24" cy="24.5" r="3.5"/></svg>',
    "page": f'<svg {_TI}><rect x="4" y="5" width="22" height="18" rx="2.5"/><path d="M4 10h22M11 10v13"/>'
            '<path d="M20 17l8.5 3.2-3.6 1.4-1.4 3.6z" fill="#d97757" stroke="#d97757" stroke-width="1.6"/></svg>',
}


def _topic_btn(k, name, n, on=False):
    return (f'<button type="button" data-t="{k}" aria-pressed="{str(on).lower()}">{TOPIC_ICON.get(k, "")}'
            f'<b>{html.escape(name)}</b><span class="n">{n}</span></button>')


def _mx_card(c):
    k, mx, date, title, reader, mine, no, quote, href, go = c
    E = html.escape
    q = (f'<blockquote class="mx-quote"><p>「{E(quote)}」</p><footer class="log">改裝當天 Robert 說的話</footer></blockquote>'
         if quote else "")
    link = f'<a class="mx-go" href="{href}">{E(go)} →</a>' if href else ""
    t = LBD.TOPIC_OF.get(mx, "page")
    tname = dict(LBD.TOPICS).get(t, "")
    ico = (f'<span class="mx-ico" role="img" aria-label="主題：{E(tname)}" title="{E(tname)}">'
           + TOPIC_ICON.get(t, "").replace("#d97757", "currentColor") + "</span>")
    return f"""<li data-t="{t}"><details class="mx-card" id="{mx.lower()}">
  <summary><span class="log">{ico}{mx} · {date}</span><h3>{E(title)}</h3></summary>
  <div class="mx-body"><dl class="mx-dl">
    <div><dt>{E(LBD.LABELS['reader'])}</dt><dd>{E(reader)}</dd></div>
    <div class="mx-mine"><dt>{E(LBD.LABELS['mine'])}</dt><dd>{E(mine)}</dd></div>
    <div><dt>{E(LBD.LABELS['no'])}</dt><dd>{E(no)}</dd></div>
  </dl>{q}{link}</div>
</details></li>"""


def logbook_page(w, built, nav_links):
    E = html.escape
    sets = deck_sets("logbook")
    has_deck = any(sets.values())
    stack = "".join(f'<li><a href="#{k}"><span class="log">初衷 {n}</span><b>{E(name)}</b><span>{E(short)}</span></a></li>'
                    for k, n, name, short, _ in LBD.PRINCIPLES)
    quick = ""
    if has_deck:
        quick = f'<p class="quick">字太多了嗎？<a href="#deck">看機長和座艙長的翻頁書（{max(len(v) for v in sets.values())} 頁）↓</a></p>'
    sections = "".join(f"""
<section aria-labelledby="{k}">
  <h2 id="{k}"><span class="log">初衷 {n}</span>{E(name)}</h2>
  <p class="sub">{E(short)}：{E(longer)}</p>
  <ul class="mx-list">{"".join(_mx_card(c) for c in sorted((c for c in LBD.CARDS if c[0] == k), key=lambda c: c[2], reverse=True))}</ul>
</section>""" for k, n, name, short, longer in LBD.PRINCIPLES)
    n_of = {k: sum(LBD.TOPIC_OF.get(c[1], "page") == k for c in LBD.CARDS) for k, _ in LBD.TOPICS}
    topics = ('<nav class="lb-topics" aria-label="依主題看" hidden><span class="log">依主題看</span>'
              + _topic_btn("", "全部", len(LBD.CARDS), True)
              + "".join(_topic_btn(k, name, n_of[k]) for k, name in LBD.TOPICS)
              + "</nav>")
    ground = "".join(f'<li><p class="log">{mx}</p><h3>{E(t)}</h3><p>{E(d)}</p></li>' for mx, t, d in LBD.GROUND)
    deck = (f"""
<section aria-labelledby="deck">
  <h2 id="deck">翻頁書</h2>
  <p class="sub">雙宇和子琦挑出重點，帶你看改裝前、現在差在哪裡。每一次改裝的完整紀錄，在上面的卡片。</p>
  {flip_book("logbook", "維修日誌", {"4x5": LBD.DECK_ALTS, "16x9": LBD.DECK_ALTS})}
</section>""" if has_deck else "")
    first = min(c[2] for c in LBD.CARDS)
    body = f"""<div class="doc wide">
<header class="lb-head">
  <p class="log">SW711 TECH LOG // 維修日誌</p>
  <h1>這個小工具是怎麼改出來的</h1>
  <p class="lead">從 {first} 開工到現在，進廠改裝過 {len(LBD.CARDS)} 次。每一次，都在回答同樣三件事。</p>
  <ol class="lb-stack">{stack}</ol>
  {quick}
</header>
<div class="lb-cards">
{topics}
{sections}
<section aria-labelledby="ground">
  <h2 id="ground"><span class="log">GROUND CREW</span>看不見的地勤</h2>
  <p class="sub">讀者看不到這些，但每天準時更新，都靠它們。</p>
  <ul class="lb-ground">{ground}</ul>
</section>
</div>
{deck}
</div>"""
    page = doc_shell("維修日誌 · market_weather", body, w, built, nav_links, BOOK_CSS + LB_CSS, BOOK_JS + OPEN_HASH_JS + LB_TOPIC_JS)
    (OUT.parent / "logbook.html").write_text(themed(page, "logbook.html"), encoding="utf-8", newline="\n")


# 網址帶 #某個 <details> 的 id 時打開它（維修日誌 #mx-…）；首頁的 #i-<代號> 由 sheet.js 開面板
OPEN_HASH_JS = js("open-hash.js")

# ---------- 首頁：磚塊總覽＋指標面板 ----------
# 2026-11-26 磚塊下面還有一長串可以收合的列表；2026-12-25 合併（Robert：「開始做磚塊和列表合併」）：
# 同一個指標只剩磚塊一個入口，點下去開面板看走勢圖和細節，看完回到原本的位置，不用往下找
SHEET_JS = js("sheet.js")
SHEET_NAV = ('<div class="sh-nav"><button type="button" class="sh-prev" aria-label="上一個">‹</button>'
             '<button type="button" class="sh-next" aria-label="下一個">›</button>'
             '<button type="button" class="sh-x" aria-label="關閉">✕</button></div>')


def tint(hex_color, alpha):
    """'#ef6a5f', 0.3 → color-mix(…30%…)：磚塊底色（深淺主題都疊在底色上）。
    2026-11-27 從 rgba 改成 color-mix：色碼會被 themed() 換成 --c-up／--c-down，漲跌顏色切換時才會跟著換。"""
    return f"color-mix(in srgb,{hex_color} {alpha * 100:.0f}%,transparent)"


def spark(values):
    """磚塊裡的小走勢線（電腦才顯示，手機的磚塊維持短短的）。不上紅綠：底色已經是今天的漲跌，線只看方向。"""
    return (f'<svg class="spark" viewBox="0 0 84 28" preserveAspectRatio="none" aria-hidden="true"><polyline points="{spark_points(values)}" '
            'stroke="currentColor" stroke-width="1.4" fill="none" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>')


def tile(code, name, kind, s, stale):
    """一塊磚：名稱、今天漲跌、近 3 個月小走勢線、最新數字。漲跌類（price）顏色深淺＝漲跌幅（4% 以上最深）；點數類不上紅綠。"""
    chg, _ = fmt_change(code, kind, s)
    if kind == "price" and len(s) >= 2:
        c = day_pct(code, s)
        bg = tint(UP if c > 0 else DN, 0.10 + 0.45 * min(abs(c) / 4, 1)) if c else "#1f2126"
    else:
        bg = "#1f2126"
    st = f'<small class="stale">停在 {md(s[-1][0])}</small>' if stale else ""
    val = fmt_value(code, s[-1][1])
    # 磚塊窄（手機約 110px），兩個字最多的指標用短一點的寫法，面板裡是完整寫法（2026-12-25）
    sv = [v for _, v in s[-SPARK_DAYS:]]
    if kind == "flow":   # 大字＝今天買賣超（和其他磚塊一樣看今天），小字＝近 5 日合計；線畫累計，每天的數字跳來跳去看不出方向
        chg, val = val, f"5日 {sum(v for _, v in s[-5:]):+,.0f} 億"
        sv = [sum(sv[:k + 1]) for k in range(len(sv))]
    elif code == "txf_foreign":
        val = val.replace("淨多單", "淨多").replace("淨空單", "淨空")
    return (f'<a class="tile" href="#i-{code}" aria-haspopup="dialog" style="background:{bg}"><span class="tn">{name}</span>'
            f'<b class="tc">{chg}</b>{spark(sv)}<span class="tb"><span class="tv">{val}</span>{flags(code)}</span>{st}</a>')


def group_stats(items):
    """組標題列：幾漲幾跌；全部是漲跌類（price）時加平均漲跌。items＝[(kind, series)]"""
    chgs = [(k, pct(s, len(s) - 1) if k == "price" else s[-1][1] if k == "flow" else s[-1][1] - s[-2][1]) for k, s in items if len(s) >= 2]
    up, dn = sum(c > 0 for _, c in chgs), sum(c < 0 for _, c in chgs)
    if chgs and all(k == "price" for k, _ in chgs):
        avg = sum(c for _, c in chgs) / len(chgs)
        col = UP if avg > 0 else DN if avg < 0 else FLAT
        return (f'<span style="color:{UP}">▲{up}</span> <span style="color:{DN}">▼{dn}</span>'
                f'<span class="avg">平均 <span style="color:{col}">{"+" if avg > 0 else ""}{avg:.2f}%</span></span>')
    return f'<span>▲{up} ▼{dn}</span>'   # 點數類（VIX、殖利率、匯率）漲跌不分好壞，不上紅綠


# ---------- 深色（預設）／淺色主題（2026-11-23）----------
# 配色照 網站配色圖卡/網站配色圖卡_20261020.md（LSA 網站同一套）：淺色底白、主要文字 #1B1C1E、橘 #B4532E。
# 做法：程式裡照舊寫深色的色碼；寫出每一頁之前，themed() 把這些色碼換成 CSS 變數，深淺兩組值放在 :root。
#   切換時顏色直接跟著變，走勢圖不用重畫。SVG 的 fill／stroke 屬性不吃變數，所以畫圖的 el() 和靜態小走勢圖改用 style。
#   選擇存在瀏覽器的 localStorage「theme」：和 LSA 網站同一個網域、同一個名稱，在 LSA 選了淺色，這裡也是淺色。
# 投影片是圖片，維持深色。景氣燈號五個燈的顏色兩種主題都一樣（它們是燈號本身的顏色）。
PALETTE = {   # 深色色碼: (變數名稱, 淺色色碼)
    "#14161a": ("bg", "#ffffff"),
    "#181a1f": ("surface", "#f6f3f1"),
    "#1c1f24": ("surface2", "#f6f3f1"),
    "#1f2126": ("surface3", "#f0ece9"),
    "#1f2227": ("rule0", "#eceef0"),
    "#262930": ("rule", "#e3e5e8"),
    "#2c2f36": ("rule2", "#dfe1e5"),
    "#3a3d44": ("rule3", "#c4c7cc"),
    "#5a5d64": ("faint", "#9aa0a6"),
    "#8f8d87": ("muted2", "#686c71"),
    "#a7a59e": ("muted", "#5f6368"),
    "#c9c7c0": ("ink2", "#3c4043"),
    "#ecebe6": ("ink", "#1b1c1e"),
    "#d97757": ("accent", "#b4532e"),
    "#eb9474": ("accent-strong", "#8f3f20"),
    "#ef6a5f": ("up", "#c5302a"),        # 紅漲：白底上要深一點才看得清楚
    "#3fb27f": ("down", "#18794e"),      # 綠跌
    "#3fb380": ("ndc-green", "#18794e"),  # 景氣綠燈：和「跌」分開，漲跌顏色切換時不跟著變（2026-11-27）
    "#6b9bf0": ("rain", "#2a62c9"),
    "#e0a95a": ("ma60", "#a96d12"),
    "#7fa7d9": ("ma240", "#3b6aa8"),
    "#5fc4b8": ("teal", "#12806f"),
    "#d58fb5": ("pink", "#a8487c"),
    "#6cc070": ("spring", "#1d7d4f"),    # 四季（2026-12-26）：春綠、夏紅、秋橘、冬藍白
    "#e0393e": ("summer", "#d0252c"),
    "#f2952e": ("autumn", "#d97706"),
    "#b9dcfb": ("winter", "#3f8fd6"),    # 白底上藍白色會看不見，淺色版深一點
}
# scripts/site/theme.css：__DARK__、__LIGHT__ 換成上面 PALETTE 的兩組色碼；註解和換行拿掉再放進網頁
THEME_CSS = "".join(l for l in css("theme.css").split("\n") if not l.startswith("/*"))
THEME_CSS = (THEME_CSS.replace("__DARK__", "".join(f"--c-{n}:{d};" for d, (n, _) in PALETTE.items()))
             .replace("__LIGHT__", "".join(f"--c-{n}:{l};" for _, (n, l) in PALETTE.items())))
THEME_HEAD = ("<script>/* 畫面出現前套用上次選的主題和漲跌顏色，避免閃一下 */try{if(localStorage.getItem('theme')==='light')"
              "document.documentElement.setAttribute('data-theme','light');"
              # 2026-12-01 Robert：預設改成綠漲紅跌（美股）——「紅色代表危險」比較直觀；只有選過「台股」的人才是紅漲綠跌。
              # 記憶換新名字 updn2：舊的 updn 裡可能存著以前點過的 tw，不換的話這些人看不到新預設
              "if(localStorage.getItem('updn2')!=='tw')document.documentElement.setAttribute('data-updn','us');}catch(e){"
              "document.documentElement.setAttribute('data-updn','us');}</script>")
THEME_JS = "<script>" + js("theme.js") + "</script>"


# 分頁小圖示：深底白色雨雲（2026-11-27 Robert）。本機預覽台用橘底，兩個分頁一眼分得出來。
# 寫成 data URI，色碼用 %23 而不是 #，才不會被上面的 PALETTE 換成 CSS 變數
FAVICON = ('<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 72 72\'%3E'
           '%3Crect width=\'72\' height=\'72\' rx=\'16\' fill=\'%2322262e\'/%3E'
           '%3Cg fill=\'none\' stroke=\'%23fff\' stroke-width=\'6\' stroke-linecap=\'round\' stroke-linejoin=\'round\'%3E'
           '%3Cpath d=\'M20 40h32a10 10 0 0 0 0-20 14 14 0 0 0-26-4 10 10 0 0 0-6 24z\'/%3E'
           '%3Cline x1=\'26\' y1=\'50\' x2=\'22\' y2=\'60\' stroke=\'%236b9bf0\'/%3E%3Cline x1=\'38\' y1=\'50\' x2=\'34\' y2=\'60\' stroke=\'%236b9bf0\'/%3E'
           '%3Cline x1=\'50\' y1=\'50\' x2=\'46\' y2=\'60\' stroke=\'%236b9bf0\'/%3E%3C/g%3E%3C/svg%3E">')


# 顯示設定（2026-12-25）：以前頁首直接放「切換淺色」和「台股｜美股」，後者看起來像在切換市場。
# 收成一顆按鈕，打開才選，直接寫「綠漲紅跌／紅漲綠跌」；按鈕上的 ▲▼ 就是現在的漲跌顏色
DISPLAY_SET = ('<div class="dset"><button type="button" class="dset-btn" aria-expanded="false" aria-controls="dset-panel">顯示設定'
               '<span class="updn-key" aria-hidden="true"><b class="k-up">▲</b><b class="k-dn">▼</b></span></button>'
               '<div class="dset-panel" id="dset-panel" hidden>'
               '<div class="dset-row" role="group" aria-labelledby="dset-t1"><span id="dset-t1">底色</span><div class="seg theme-seg">'
               '<button type="button" data-v="dark" aria-pressed="true">深色</button><button type="button" data-v="light" aria-pressed="false">淺色</button></div></div>'
               '<div class="dset-row" role="group" aria-labelledby="dset-t2"><span id="dset-t2">漲跌顏色</span><div class="seg updn">'
               f'<button type="button" data-v="us" aria-pressed="true" title="美股習慣">{FLAG_SVG["us"][1]}綠漲紅跌</button>'
               f'<button type="button" data-v="tw" aria-pressed="false" title="台股習慣">{FLAG_SVG["tw"][1]}紅漲綠跌</button></div></div>'
               '</div></div>')

# 分享網站（2026-12-04 Robert：「直接快速分享給其他應用程式或 LINE」）：手機叫出系統分享選單（iPhone、Android 各自的樣子），
# 電腦不支援的就複製網址。分享出去的是線上網址，不是本機檔案
SHARE_BTN = ('<button type="button" class="share-site" title="分享這一頁" aria-label="分享這一頁">'
             '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
             '<path d="M12 15V3"/><path d="M7 8l5-5 5 5"/><path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/></svg><span>分享</span></button>')
SHARE_JS = "<script>" + js("share.js") + "</script>"


# LINE、Facebook 預覽卡片（2026-12-04 Robert：分享到 LINE）：貼網址時顯示標題、一句話和預覽圖 og.png
# （scripts/make_og.py 每次更新時用無頭 Chrome 截一張）。圖網址帶資料日期，LINE 才會換新圖
SITE_URL = "https://robert3h.github.io/market_weather/"
OG = {"w": "", "desc": "", "ver": ""}   # build() 算出今天的天氣後填
PAGE_DESC = {"backtest.html": "長期來看：台股、美股長期持有和年線進出、景氣燈號的回測。只是過去的紀錄，不是投資建議。",
             "guide.html": "股市晴雨表使用教學：怎麼看今天晴或雨、走勢圖、比較和存圖。",
             "logbook.html": "股市晴雨表維修日誌：網站每一次改裝的紀錄。"}


def og_tags(page, path):
    m = re.search(r"<title>(.*?)</title>", page, re.S)
    title = m.group(1).strip() if m else "股市晴雨表"
    if path == "index.html":
        title = f"股市晴雨表｜今天{OG['w']}" if OG["w"] else "股市晴雨表"
        desc = OG["desc"] or "每天收盤後更新的台股、美股觀察小工具。"
    else:
        desc = PAGE_DESC.get(path, "每天收盤後更新的台股、美股觀察小工具。")
    url = SITE_URL + ("" if path == "index.html" else path)
    img = SITE_URL + "og.png" + (f"?v={OG['ver']}" if OG["ver"] else "")
    e = lambda t: html.escape(t, quote=True)
    return (f'<meta name="description" content="{e(desc)}">\n'
            f'<meta property="og:type" content="website">\n<meta property="og:site_name" content="股市晴雨表 market_weather">\n'
            f'<meta property="og:title" content="{e(title)}">\n<meta property="og:description" content="{e(desc)}">\n'
            f'<meta property="og:url" content="{url}">\n<meta property="og:image" content="{img}">\n'
            '<meta property="og:image:width" content="1200">\n<meta property="og:image:height" content="630">\n'
            f'<meta property="og:image:alt" content="股市晴雨表今天的天氣和台股、美股漲跌">\n'
            '<meta name="twitter:card" content="summary_large_image">\n')


def themed(page, path="index.html"):
    for dark, (name, _) in PALETTE.items():
        page = re.sub(dark, f"var(--c-{name})", page, flags=re.I)
    page = re.sub(r'\b(fill|stroke)="(var\(--c-[a-z0-9-]+\))"', r'style="\1:\2"', page)   # 靜態 SVG（小走勢圖）
    page = page.replace("</head>", f"{og_tags(page, path)}<style>{THEME_CSS}</style>\n{THEME_HEAD}\n{FAVICON}\n</head>", 1)
    # 2026-11-27 Robert：手冊（使用教學）和維修日誌另開新分頁
    page = re.sub(r'<a href="(guide|logbook)\.html"(?![^>]*target=)', r'<a href="\1.html" target="_blank" rel="noopener"', page)
    page = re.sub(r'(<nav aria-label="(?:網站導覽|跳到這一頁的區塊)">.*?</nav>)', lambda m: m.group(1) + "\n    " + DISPLAY_SET + SHARE_BTN, page, count=1, flags=re.S)
    # 頁首底線上的進度線＋小飛機（機頭朝右；Material Icons 的 flight 轉 90 度）
    page = re.sub(r'(<header class="site-header">.*?)(</header>)',
                  r'\1  <span class="scroll-line" aria-hidden="true"></span>'
                  r'<svg class="scroll-plane" viewBox="0 0 24 24" aria-hidden="true"><path transform="rotate(90 12 12)" fill="currentColor" '
                  r'd="M21 16v-2l-8-5V3.5c0-.83-.67-1.5-1.5-1.5S10 2.67 10 3.5V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg>\n\2',
                  page, count=1, flags=re.S)
    to_top = ('<button type="button" class="to-top" aria-label="回到頂端" title="回到頂端">'
              '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
              '<path d="M12 19V5"/><path d="M5 12l7-7 7 7"/></svg></button>')
    return page.replace("</body>", to_top + '<p class="share-msg" role="status" hidden></p>' + "\n" + THEME_JS + SHARE_JS + "\n</body>", 1)


# ---------- 組頁面 ----------
def build():
    series_map = {code: load(code) for code, *_ in ROWS}
    v3 = dict(load("vix3m"))   # 期限結構＝同一天的 VIX ÷ VIX3M（兩個都是 Yahoo，日期一樣）
    series_map["vixts"] = [(d, round(v / v3[d], 4)) for d, v in series_map["vix"] if v3.get(d)]
    for tot, (ca, cb) in PARTS.items():   # 合計：只算上市、上櫃兩邊都有資料的日子（補歷史時兩邊進度可能差幾天）
        sa, sb = load(ca), load(cb)
        ob = dict(sb)
        both = [(d, v, ob[d]) for d, v in sa if d in ob]
        series_map[tot] = [(d, round(a + b, 2)) for d, a, b in both]
        SERIES_EXTRA[tot] = {"a": [round(a) for _, a, _ in both], "b": [round(b) for _, _, b in both]}
        for code_, s_ in ((ca, sa), (cb, sb)):   # 單獨看上市、上櫃時用的完整走勢檔
            if s_:
                write_series(code_, s_)
    # 三大法人（2026-12-05）：走勢檔的 c＝外資，另帶投信 t、自營商 s；只算三個都有的日子
    fo, tr, de = load("inst_foreign"), dict(load("inst_trust")), dict(load("inst_dealer"))
    inst = [(d, v, tr[d], de[d]) for d, v in fo if d in tr and d in de]
    series_map["inst"] = [(d, v) for d, v, _, _ in inst]
    SERIES_EXTRA["inst"] = {"t": [round(x, 1) for _, _, x, _ in inst], "s": [round(x, 1) for _, _, _, x in inst]}
    load_official_pct()
    missing = [name for code, name, *_ in ROWS if not series_map[code]]
    hist = weather_history(series_map["taiex"], series_map["spx"], series_map["vix"])
    if not hist:
        raise SystemExit("台股、標普或 VIX 沒有資料，無法判斷晴雨。請先跑 fetch_quotes.py")

    # 標題用「台股、美股各自最新的收盤」：週六早上美股週五收盤已出來，不能還停在週四。
    # 日曆（每個台股交易日配前一晚美股）照舊，所以日曆最後一格可能和標題不同。
    tx, sx, vx = series_map["taiex"], series_map["spx"], series_map["vix"]
    today = {"date": tx[-1][0], "us_date": sx[-1][0], "tw": pct(tx, len(tx) - 1),
             "spx": pct(sx, len(sx) - 1), "vix": vx[-1][1]}
    today["w"] = w = judge_day(today["tw"], today["spx"], today["vix"])
    OG.update(w=w, desc=f"今天{w}。" + reason_text(today), ver=max(today["date"], today["us_date"]).replace("-", ""))
    # 台指期夜盤：只在它比台股最新收盤還新時（＝今天台股開盤前）顯示一行，收盤後就不顯示，免得拿過去的夜盤誤導（2026-11-27）
    night_line = ""
    nt = series_map.get("txn") or []
    if nt and nt[-1][0] > tx[-1][0] and "txn" in OFFICIAL_PCT:
        c = OFFICIAL_PCT["txn"]
        col = UP if c > 0 else DN if c < 0 else FLAT
        night_line = (f'<p class="night">台指期夜盤（{md(nt[-1][0])} 05:00 收）<b>{nt[-1][1]:,.0f}</b>，'
                      f'比前一天結算 <b style="color:{col}">{"▲" if c > 0 else "▼" if c < 0 else "－"} {abs(c):.2f}%</b>'
                      f'<span>　參考 {md(nt[-1][0])} 台股開盤方向，不是收盤預測</span></p>')
    streak = 0
    for d in reversed(hist):
        if d["w"] != w:
            break
        streak += 1
    streak = max(streak, 1)
    streak_txt = f"連續第 {streak} 個{w}天。" if streak > 1 else ""

    tw_last = series_map["taiex"][-1][0]
    us_last = series_map["spx"][-1][0]
    built = dt.datetime.now(TPE).strftime("%Y-%m-%d %H:%M")

    # 天氣日曆
    # 2026-11-30 Robert：一列＝一週（一～五），看得出每一週的變化；休市的日子留空格
    last_day = dt.date.fromisoformat(hist[-1]["date"])
    cal_start = last_day - dt.timedelta(days=last_day.weekday() + 7 * (CALENDAR_WEEKS - 1))
    cal = [d for d in hist if dt.date.fromisoformat(d["date"]) >= cal_start]
    counts = {k: sum(1 for d in cal if d["w"] == k) for k in "晴陰雨"}
    ct = {k: sum(1 for d in cal if d["wt"] == k) for k in "晴陰雨"}   # 台股（上半）
    cu = {k: sum(1 for d in cal if d["wu"] == k) for k in "晴陰雨"}   # 美股（下半）

    def cal_cell(i, d):   # 上半台股、下半前一晚美股；滑過／點一下看細節（2026-11-24 Robert）
        sgn = lambda c: f"{'▲' if c > 0 else '▼' if c < 0 else '－'} {abs(c):.2f}%"
        tip = (f"{md(d['date'])} 台股 {d['wt']}｜加權 {d['tw_close']:,.2f} {sgn(d['tw'])}&#10;"
               f"{md(d['us_date'])} 美股 {d['wu']}｜標普 {d['spx_close']:,.2f} {sgn(d['spx'])}&#10;"
               f"VIX {d['vix']:.1f}" + ("（高於 25，天氣降一級）" if d["vix"] > 25 else "（20～25，晴最多算陰）" if d["vix"] >= 20 else "")
               + f"&#10;規則：{RULE_TEXT}")
        return (f'<button type="button" class="cell{" today" if i == len(cal) - 1 else ""}" data-tip="{tip}" '
                f'aria-label="{md(d["date"])} 台股{d["wt"]}、美股{d["wu"]}">{cal_half(d["wt"])}{cal_half(d["wu"])}</button>')

    def cal_half(k):   # 半格：淡淡的天氣底色＋太陽／雲／雨圖示（2026-11-27 Robert：用圖示更直觀）
        c = WEATHER[k]["color"]
        return f'<span class="ch" style="background:{tint(c, 0.16 if k == "陰" else 0.28)};color:{c}">{CAL_ICONS[k]}</span>'

    by_date = {d["date"]: (i, d) for i, d in enumerate(cal)}
    cells = '<span aria-hidden="true"></span>' + "".join(f'<span class="calwd" aria-hidden="true">{w}</span>' for w in "一二三四五")
    for wk in range(CALENDAR_WEEKS):   # 不能叫 w：w 是今天的天氣，後面還要用
        mon = cal_start + dt.timedelta(days=7 * wk)
        cells += (f'<span class="calside" aria-hidden="true"><small>{mon.month}/{mon.day}</small>'
                  '<span class="tu"><span>台</span><span>美</span></span></span>')
        for k in range(5):
            day = (mon + dt.timedelta(days=k)).isoformat()
            cells += cal_cell(*by_date[day]) if day in by_date else '<span class="cell-off" aria-hidden="true"></span>'

    # 值得注意
    notes = notable(series_map)
    notes_html = ""
    if notes:
        notes_html = '<section class="block"><h2>今天值得注意</h2>' + "".join(f"<p>{html.escape(n)}</p>" for n in notes) + "</section>"

    # 指標：磚塊（tiles_html）和點開的面板（panels）
    tiles_html, panels = [], [season_panel(*m, series_map) for m in SEASON_MARKETS]   # 季節兩頁放最前面
    newest = {"台股": tw_last, "美股": us_last, "風向": us_last, "台股籌碼": tw_last, "其他資產": us_last}
    for group in ("台股", "美股", "風向", "台股籌碼", "其他資產"):
        group_tiles, stats_in = [], []
        gid = GROUP_IDS[group]
        for code, name, sub, g, kind in ROWS:
            if g != group:
                continue
            s = series_map[code]
            if not s:
                group_tiles.append(f'<span class="tile nodata"><span class="tn">{name}</span><span class="tb"><span class="stale">抓不到資料</span>{flags(code)}</span></span>')
                continue
            chg, color = fmt_change(code, kind, s)
            stale = ""
            if s[-1][0] < newest[group]:
                stale = f'<small class="stale">資料停在 {md(s[-1][0])}</small>'
            group_tiles.append(tile(code, name, kind, s, bool(stale)))
            if code != "txn":   # 夜盤跟著加權指數，不重複算進組的漲跌統計
                stats_in.append((kind, s))
            panels.append(panel(code, name, sub, fmt_value(code, s[-1][1]), chg, color, stale,
                                f"{chart_block(code, kind)}\n  {facts_block(code, kind, s)}"))
            write_series(code, s, SERIES_EXTRA.get(code))
            if PE_FOR.get(code) and load(PE_FOR[code]):   # 本益比也寫一份，點「本益比」時才載入
                pe_code = PE_FOR[code]
                extra = {"monthly": 1} if pe_code == "spx_pe" else {}   # 每月資料
                est = first_estimate(pe_code)
                if est:   # 記下從哪天起是估計值，圖上才能標「估計」
                    extra["est"] = (dt.date.fromisoformat(est) - EPOCH).days
                write_series(pe_code, load(pe_code), extra)
        # 組標題（id：台股＝#list、美股＝#us…，維修日誌的「去看看」連到這裡）旁邊是幾漲幾跌、平均
        tiles_html.append(f'<div class="tghead"><h2 id="{gid}">{group}</h2><span class="gstat">{group_stats(stats_in)}</span></div>'
                          f'<div class="tiles">{"".join(group_tiles)}</div>')
    ndc = load_ndc()
    if ndc:   # 國發會景氣燈號（每月）
        write_ndc_series(ndc)
        panels.append(ndc_row(ndc))
        last = next((r for r in reversed(ndc) if r[1] is not None), None)
        if last:   # 磚塊最後加一塊景氣燈號（底色＝燈號顏色）
            lc = dict((nm, col) for nm, col, _ in NDC_LIGHTS).get(last[2], "#5a5d64")
            tiles_html.append(f'<div class="tghead"><h2 id="ndc">景氣（每月）</h2></div><div class="tiles">'
                              f'<a class="tile" href="#i-ndc" aria-haspopup="dialog" style="background:{tint(lc, 0.35)}"><span class="tn">景氣燈號</span>'
                              f'<b class="tc">{last[2]}燈 {last[1]} 分</b>{spark([r[1] for r in ndc if r[1] is not None][-36:])}<span class="tb"><span class="tv">{int(last[0][5:7])} 月</span>{flags("ndc")}</span></a></div>')
    n_all = sum(1 for code, *_ in ROWS if series_map[code])
    overview = (f'<section class="overview" id="overview"><div class="ovhead"><h2>全部 {n_all} 個指標</h2>'
                f'<span>顏色深淺＝今天漲跌幅大小<span class="wide"> · 線＝近 3 個月</span> · 點一下看走勢</span></div>{"".join(tiles_html)}</section>')
    compare = f'<section class="group" id="compare"><h2>比較</h2>{compare_block(bool(ndc))}</section>'

    nav = [("today", "今天"), ("overview", "指標"), ("compare", "比較")] + ([("i-ndc", "景氣")] if ndc else [])   # 景氣：直接開面板
    pages = [("backtest.html", "回測")] + ([("guide.html", "手冊")] if any((OUT.parent / "guide").glob("*/*.jpg")) else [])
    nav_html = "".join(f'<a href="#{a}">{t}</a>' for a, t in nav) + "".join(f'<a href="{h}">{t}</a>' for h, t in pages)
    links = lambda here: [(f"index.html#{a}", t, False) for a, t in nav] + [(h, t, h == here) for h, t in pages]
    backtest_page(series_map, ndc, w, built, links("backtest.html"), bool(ndc))
    guide_page(w, built, links("guide.html"))
    logbook_page(w, built, links("logbook.html"))
    missing_html = f'<p class="warn">抓不到：{"、".join(missing)}</p>' if missing else ""
    ma_js = json.dumps([{"n": n, "color": col} for n, col, _ in MA_LINES])
    cmp_meta = {code: {"name": name, "kind": kind, "dg": DIGITS.get(code, 2), "suf": SUFFIX.get(code, "")}
                for code, name, _, _, kind in ROWS if series_map[code] and kind != "flow"}   # 買賣超要畫累計，比較圖先不放
    if ndc:
        cmp_meta["ndc"] = {"name": "景氣燈號", "kind": "score", "dg": 0, "suf": " 分"}
    cmp_meta = json.dumps(cmp_meta, ensure_ascii=False)
    events = load_events()
    events_js = json.dumps([[(dt.date.fromisoformat(d) - EPOCH).days, mk, t, u] for d, mk, t, u in events], ensure_ascii=False)
    chart_js = CHART_JS.replace("__BUILD__", dt.datetime.now(TPE).strftime("%Y%m%d%H%M"))   # 讓瀏覽器拿到最新的資料檔

    home_css = css("home.css").replace("__WEATHER__", WEATHER[w]["color"])

    page = f"""<!doctype html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{w} · market_weather {md(today['date'])}</title>
<style>
{home_css}
</style>
</head>
<body id="top">
<header class="site-header">
  <div class="hwrap">
    <a class="brand" href="#top">{ICONS[w]}<span class="sr">今天{w}，</span>market_weather</a>
    <nav aria-label="跳到這一頁的區塊">{nav_html}</nav>
  </div>
</header>
<div class="wrap">
  <p class="disclaim">觀察市場用的小工具，只整理公開數字，<b>不是投資建議</b>。</p>
  {missing_html}
  <div class="cols">
    <aside id="today">
      <div>
        <div class="hero">{ICONS[w]}<span class="word">{w}</span></div>
      </div>
      <div>
        <p class="why">{html.escape(reason_text(today))}{streak_txt}</p>
        <p class="dates">台股 {md(today['date'])} 收盤 · 美股 {md(today['us_date'])} 收盤</p>{night_line}
      </div>
      {season_block(series_map)}
      {notes_html}
      <section class="block calbox" data-last="{today['date']}">
        <div class="calhead"><h2>最近 {len(cal)} 個交易日</h2><span>台股 晴 {ct['晴']} · 陰 {ct['陰']} · 雨 {ct['雨']}<br>美股 晴 {cu['晴']} · 陰 {cu['陰']} · 雨 {cu['雨']}</span></div>
        <div class="calwrap"><div class="cal">{cells}</div><div class="caltip" role="status" hidden></div></div>
        <p class="calnote">每格上半「台」＝台股當天、下半「美」＝前一晚美股；滑過或點一下看收盤</p>
        {XP_MENU}
      </section>
    </aside>
    <main>
      {NOTICE}
      {overview}
      {compare}
    </main>
  </div>
</div>
<!-- 來自 LSA-711 的傳訊（2026-12-01）：子琦推薦一篇 Robert 的文章、雙宇說一句原文，和行情無關。
     小卡的程式和文章清單都在 LSA 網站（js/lsa-recs.js、avionics/recs.json），這裡只放位置；讀不到就不顯示。 -->
<div class="lsa-recs" data-tool="market_weather"></div>
<script src="https://robert3h.github.io/lsa711/js/lsa-recs.js" defer></script>
<footer class="site-footer">
  <div class="foot">
    <p>點任一塊看走勢，可切換 5 天到最長；手指或滑鼠移到圖上看當天數字；滑鼠按住拖曳、手指左右滑，量一段期間的漲跌。資料來源：{SOURCES_TEXT}。</p>
    <details>
      <summary>晴雨怎麼判斷（草案）</summary>
      <p style="margin:6px 0 0">先看漲跌：台股和前一晚標普 500 都收紅是晴；有一個跌超過 1% 是雨；其他是陰。<br>再看 VIX：高於 25 降一級（晴→陰、陰→雨）；在 20～25 之間時，晴最多算陰。<br>日曆每格上半是台股、下半是前一晚美股，各自用同一套規則；滑過或點一下格子看收盤。</p>
    </details>
    <p><a href="guide.html">使用教學</a>（雙宇和子琦帶你看懂這個網站）</p>
    <p><a href="backtest.html">長期來看：回測</a>（年線進出、景氣燈號 vs 長期持有）</p>
    <p><a href="logbook.html">維修日誌</a>（這個小工具每一次改了什麼、為什麼這樣改）</p>
    <p>網頁更新於 {built}（台灣時間）。數字整理自公開資料，可能延遲或有誤，以原始來源為準；不構成投資建議，也不推介任何標的。</p>
    <p><a href="https://robert3h.github.io/lsa711/">Robert Huang 黃星翰</a> 的小工具 · © 2026</p>
  </div>
</footer>
<noscript><p class="warn" style="text-align:center">走勢圖需要開啟 JavaScript。</p></noscript>
<dialog class="sheet" id="sheet">
{SHEET_NAV}
<div class="sh-body">
{"".join(panels)}
</div>
</dialog>
<script>
const UP="{UP}", DN="{DN}", NEUTRAL="#c9c7c0";
const MA_LINES = {ma_js};
const PE_MEAN = "{PE_MEAN}", PE_BAND = "{PE_BAND}";
const RIVER_COLORS = {json.dumps(RIVER_COLORS)};
const STACK_COLORS = {json.dumps(STACK_COLORS)}, FLOW_LINES = {json.dumps(FLOW_LINES, ensure_ascii=False)};
const NDC_COLORS = {json.dumps([c for _, c, _ in NDC_LIGHTS])}, NDC_NAMES = {json.dumps([n for n, _, _ in NDC_LIGHTS], ensure_ascii=False)};
const NDC_LEAD = "{NDC_LEAD}", NDC_COIN = "{NDC_COIN}";
const EVENTS = {events_js}, EV_COLOR = "#8f8d87";
const CMP_META = {cmp_meta}, CMP_COLORS = {json.dumps(CMP_COLORS)}, CMP_DEFAULT = {json.dumps(CMP_DEFAULT)};
{chart_js}
{NDC_JS}
{CMP_JS}
{SHEET_JS}
{CAL_JS}
</script>
</body>
</html>
"""
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(themed(page), encoding="utf-8")
    # 每天寄信用的摘要（2026-11-30，scripts/send_mail.py 讀）：只有公開行情，和首頁寫的一樣
    summary = {"weather": w, "reason": reason_text(today) + streak_txt, "tw_date": today["date"], "us_date": today["us_date"],
               "tw": round(today["tw"], 2), "spx": round(today["spx"], 2), "vix": round(today["vix"], 2),
               "notes": notes, "built": built}
    (OUT.parent / "today.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"已產生 {OUT.relative_to(ROOT)}：今天 {w}（台股 {today['date']}、美股 {today['us_date']}），"
          f"值得注意 {len(notes)} 則，日曆 晴{counts['晴']} 陰{counts['陰']} 雨{counts['雨']}")


if __name__ == "__main__":
    build()
