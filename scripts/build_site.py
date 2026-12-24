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
import sys
import unicodedata
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
OUT = ROOT / "website" / "index.html"
SERIES_DIR = ROOT / "website" / "series"   # 每個指標的完整歷史，點開時才載入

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


def ndc_row(rows):
    """「景氣（每月）」那一行：最新燈號、分數、和上個月比，展開是每月燈號長條圖。"""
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
    spark = spark_points([r[1] for r in scored[-36:]])
    buttons = "".join(f'<button type="button" data-r="{r}" aria-pressed="{str(r == "5Y").lower()}">{lab}</button>'
                      for r, lab in NDC_RANGES)
    legend = "".join(f'<span><i class="sw" style="background:{c}"></i>{n} {rg}</span>' for n, c, rg in NDC_LIGHTS)
    return f"""<details id="i-ndc">
  <summary class="row">
    <span class="name"><span class="nm">景氣燈號{flags("ndc")}</span><small>國發會 · {int(ym[:4])} 年 {int(ym[5:])} 月</small></span>
    <span class="value">{score} 分</span>
    <span class="chg"><span style="color:{color}">● {light}燈</span><small class="sub">{diff_txt}</small></span>
    <svg class="spark" viewBox="0 0 84 28" preserveAspectRatio="none" aria-hidden="true"><polyline points="{spark}" stroke="{color}" stroke-width="1.4" fill="none" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>
  </summary>
  <div class="ndc" data-streak="{streak}" data-src="國發會">
  <div class="modes" role="group" aria-label="圖表類型"><button type="button" data-m="signal" aria-pressed="true">燈號</button><button type="button" data-m="lead" aria-pressed="false">領先指標</button></div>
  <div class="ranges r6" role="group" aria-label="選擇期間">{buttons}</div>
  <p class="readout" aria-live="polite">載入中…</p>
  <div class="plot"></div>
  <p class="legend" data-for="signal">{legend}</p>
  <p class="legend" data-for="lead" hidden><span><i style="border-color:{NDC_LEAD};border-top-style:solid"></i>領先指標</span><span><i style="border-color:{NDC_COIN};border-top-style:solid"></i>同時指標</span><span>（不含趨勢；100＝長期趨勢）</span></p>
  <p class="note">每月一筆，約每月 27 日公布上個月，所以比股市慢 1～2 個月。9 個構成項目裡有一項是股價指數。領先指標通常比燈號早幾個月轉彎。</p>
  {XP_MENU}
  {explain_html("ndc")}
  </div>
</details>"""


NDC_JS = r"""
// 景氣燈號：每月一根長條（顏色＝燈號），另一個模式畫領先、同時指標
function ndcRender(box) {
  const data = box._data; if (!data) return;
  const lead = box._mode === "lead", n = data.s.length, last = n - 1;
  const [y0, m0] = data.start.split("-").map(Number);
  const ym = i => { const t = y0 * 12 + m0 - 1 + i; return Math.floor(t / 12) + "-" + String(t % 12 + 1).padStart(2, "0"); };
  const first = data.s.findIndex(v => v != null);
  const months = {"1Y":12,"3Y":36,"5Y":60,"10Y":120,"20Y":240}[box._range];
  const i0 = Math.max(lead ? 0 : first, months ? n - months : 0);
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const W = Math.max(plot.clientWidth, 280), H = 220, pl = 4, pr = 58, pt = 10, pb = 24;
  const cnt = n - i0, slot = (W - pl - pr) / cnt;
  const X = i => pl + (i - i0 + 0.5) * slot;
  let lo, hi;
  if (lead) {
    lo = Infinity; hi = -Infinity;
    for (let i = i0; i < n; i++) for (const v of [data.ld[i], data.co[i]]) if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    lo = Math.min(lo, 100); hi = Math.max(hi, 100); const pad = (hi - lo) * 0.05 || 1; lo -= pad; hi += pad;
  } else { lo = 8; hi = 45; }   // 最低分是 9，底線放 8，9 分的月份才看得到長條
  const Y = v => pt + (1 - (v - lo) / (hi - lo)) * (H - pt - pb);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `景氣${lead ? "領先指標" : "燈號"}：${ym(i0)} 到 ${ym(last)}`});
  if (lead) {
    const ticks = niceTicks(lo, hi, 4);
    for (const t of ticks) {
      el("line", {x1: pl, x2: W - pr, y1: Y(t), y2: Y(t), stroke: t === 100 ? "#5a5d64" : "#262930", "stroke-dasharray": t === 100 ? "3 4" : ""}, svg);
      el("text", {x: W - pr + 6, y: Y(t) + 4}, svg).textContent = t;
    }
    for (const [key, col] of [["co", NDC_COIN], ["ld", NDC_LEAD]]) {
      const p = []; for (let i = i0; i < n; i++) if (data[key][i] != null) p.push(X(i).toFixed(1) + "," + Y(data[key][i]).toFixed(1));
      el("polyline", {points: p.join(" "), fill: "none", stroke: col, "stroke-width": 1.6, "stroke-linejoin": "round"}, svg);
    }
  } else {
    for (const [v, t] of [[17, "17"], [23, "23"], [32, "32"], [38, "38"]]) {   // 燈號分界：黃藍、綠、黃紅、紅的起點
      el("line", {x1: pl, x2: W - pr, y1: Y(v - 0.5), y2: Y(v - 0.5), stroke: "#262930"}, svg);
      el("text", {x: W - pr + 6, y: Y(v - 0.5) + 4}, svg).textContent = t;
    }
    const bw = Math.max(slot * 0.78, 0.8);
    for (let i = i0; i < n; i++) if (data.s[i] != null)
      el("rect", {x: (X(i) - bw / 2).toFixed(2), y: Y(data.s[i]).toFixed(1), width: bw.toFixed(2), height: (Y(8) - Y(data.s[i])).toFixed(1), fill: NDC_COLORS[data.l[i]]}, svg);
  }
  el("text", {x: pl, y: H - 6}, svg).textContent = ym(i0);
  el("text", {x: W - pr, y: H - 6, "text-anchor": "end"}, svg).textContent = ym(last);
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  plot.replaceChildren(svg);

  const lastScored = data.s.map((v, i) => v != null ? i : -1).filter(i => i >= 0).pop();
  const dot = (k) => `<span style="color:${NDC_COLORS[k]}">●</span>`;
  let summary;
  if (lead) {
    const li = data.ld.map((v, i) => v != null ? i : -1).filter(i => i >= 0).pop();
    const d6 = li >= 6 && data.ld[li - 6] != null ? data.ld[li] - data.ld[li - 6] : null;
    summary = `<b>${ym(li)}</b>　領先 ${data.ld[li].toFixed(2)}　同時 ${data.co[li] != null ? data.co[li].toFixed(2) : "—"}` +
      (d6 != null ? `　<span class="nw"><span style="color:#8f8d87">領先較半年前</span> ${d6 >= 0 ? "+" : "−"}${Math.abs(d6).toFixed(2)}</span>` : "");
  } else {
    const c = [0, 0, 0, 0, 0]; for (let i = i0; i < n; i++) if (data.l[i] != null) c[data.l[i]]++;
    const order = [4, 3, 2, 1, 0];
    summary = `<b>${ym(i0)} 起</b>　` + order.filter(k => c[k]).map(k => `<span class="nw">${dot(k)} ${NDC_NAMES[k]} ${c[k]}</span>`).join("　") +
      `　<span style="color:#8f8d87">（個月）</span>　<span class="nw"><span style="color:#8f8d87">最新</span> ${NDC_NAMES[data.l[lastScored]]}燈連續 ${box.dataset.streak} 個月</span>`;
  }
  readout.innerHTML = summary;
  const show = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    const i = Math.max(i0, Math.min(last, Math.floor(i0 + (x - pl) / slot)));
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("visibility", "visible");
    readout.innerHTML = lead
      ? `<b>${ym(i)}</b>　領先 ${data.ld[i] != null ? data.ld[i].toFixed(2) : "—"}　同時 ${data.co[i] != null ? data.co[i].toFixed(2) : "—"}`
      : data.s[i] != null ? `<b>${ym(i)}</b>　${dot(data.l[i])} ${NDC_NAMES[data.l[i]]}燈　${data.s[i]} 分` : `<b>${ym(i)}</b>　還沒公布`;
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); readout.innerHTML = summary; };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("pointercancel", hide);
}
document.querySelectorAll(".ndc").forEach(box => {
  box._range = "5Y"; box._mode = "signal";
  const det = box.closest("details");
  det.addEventListener("toggle", () => {
    if (!det.open) return;
    if (box._data) return ndcRender(box);
    loadSeries("ndc").then(d => { box._data = d; ndcRender(box); })
      .catch(() => { box.querySelector(".readout").textContent = "景氣資料載入失敗。"; });
  });
  box.querySelectorAll(".ranges button").forEach(b => b.addEventListener("click", () => {
    box._range = b.dataset.r;
    box.querySelectorAll(".ranges button").forEach(x => x.setAttribute("aria-pressed", x === b));
    ndcRender(box);
  }));
  box.querySelectorAll(".modes button").forEach(b => b.addEventListener("click", () => {
    box._mode = b.dataset.m;
    box.querySelectorAll(".modes button").forEach(x => x.setAttribute("aria-pressed", x === b));
    box.querySelectorAll(".legend").forEach(l => { l.hidden = l.dataset.for !== box._mode; });
    ndcRender(box);
  }));
});
window.addEventListener("resize", () => setTimeout(() => document.querySelectorAll("details[open] .ndc").forEach(ndcRender), 160));
"""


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
CAL_JS = r"""
(() => {
  const wrap = document.querySelector(".calwrap"); if (!wrap) return;
  const tip = wrap.querySelector(".caltip"); let pinned = null;
  const show = c => { tip.textContent = c.dataset.tip; tip.hidden = false;
    tip.style.top = (c.offsetTop + c.offsetHeight + 6) + "px"; };
  const hide = () => { if (!pinned) tip.hidden = true; };
  wrap.querySelectorAll(".cell").forEach(c => {
    c.addEventListener("mouseenter", () => show(c));
    c.addEventListener("mouseleave", hide);
    c.addEventListener("focus", () => show(c));
    c.addEventListener("blur", hide);
    c.addEventListener("click", e => { e.stopPropagation(); pinned = pinned === c ? null : c; pinned ? show(c) : (tip.hidden = true); });
  });
  document.addEventListener("click", () => { pinned = null; tip.hidden = true; });
})();
"""


CMP_JS = r"""
// 比較：勾選幾個指標放在一起看
const CMP_MAX = 5;
function lastLE(days, t) { let lo = 0, hi = days.length - 1, ans = -1; while (lo <= hi) { const m = (lo + hi) >> 1; if (days[m] <= t) { ans = m; lo = m + 1; } else hi = m - 1; } return ans; }
function ndcMonthly(raw) {   // 景氣燈號（每月）→ 比較用的格式：每個月放在該月 1 日，end＝最後一個月的下個月 1 日
  const [y, m] = raw.start.split("-").map(Number), days = [], c = [], l = [];
  raw.s.forEach((v, i) => { if (v != null) { days.push(Date.UTC(y, m - 1 + i, 1) / DAY); c.push(v); l.push(raw.l[i]); } });
  const e = new Date(days[days.length - 1] * DAY);
  return {days, c, l, monthly: true, end: Date.UTC(e.getUTCFullYear(), e.getUTCMonth() + 1, 1) / DAY};
}
function cmpRender(box) {
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const ser = box._sel.filter(c => box._d[c]).map(code => ({code, m: CMP_META[code], d: box._d[code], color: CMP_COLORS[box._slot[code]]}));
  if (!ser.length) { plot.replaceChildren(); readout.textContent = "按「＋ 加指標」挑幾個來比較（最多 5 個）。"; return; }
  const stack = box._mode !== "overlay", r = box._range;
  const lastDay = s => s.d.days[s.d.days.length - 1];
  const ref = ser.reduce((a, b) => lastDay(b) > lastDay(a) ? b : a);   // 用最晚收盤的那個指標對齊日期
  const T0 = r === "MAX" ? Math.max(...ser.map(s => s.d.days[0])) : ref.d.days[startIndex(ref.d.days, r)];   // 最長＝大家都有資料的那天起
  const T1 = lastDay(ref); box._T1 = iso(T1);   // 存圖時寫「資料至」
  for (const s of ser) {
    s.i0 = Math.max(0, lastLE(s.d.days, T0)); s.last = s.d.days.length - 1; s.base = s.d.c[s.i0];
    s.pct = i => (s.d.c[i] - s.base) / (Math.abs(s.base) || 1) * 100;   // 除以絕對值：利差、外資淨口數起點是負的時候，方向才不會相反
    s.isPct = !stack || s.m.kind === "price" || s.m.kind === "vol";
  }
  // 圖例和上下排的順序：依這段期間的漲跌幅由高到低（2026-12-24 Robert）；上下排時，不是用 % 表示的（殖利率、VIX、燈號）排後面、照挑選順序
  ser.sort((a, b) => (b.isPct - a.isPct) || (a.isPct ? b.pct(b.last) - a.pct(a.last) : 0));
  const W = Math.max(plot.clientWidth, 280), pl = 4, pr = 58, pt = 8, pb = ser.some(s => s.d.l) ? 30 : 22, GAP = 18;   // 有景氣燈號色帶時，底下多留一點給日期
  const PH = stack ? (ser.length > 3 ? 84 : 104) : 250;
  const H = pt + (stack ? ser.length * PH + (ser.length - 1) * GAP : PH) + pb;
  const X = day => pl + (day - T0) / Math.max(T1 - T0, 1) * (W - pl - pr);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "比較：" + ser.map(s => s.m.name).join("、")});
  svg.style.height = H + "px";
  const tickText = (t, step, suf) => { const d = Math.max(0, Math.min(3, -Math.floor(Math.log10(step) + 1e-9))); return t.toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}) + suf; };
  const Xc = day => Math.max(pl, X(day));   // 期間起點前的那一筆（例如上個月的燈號）畫在最左邊
  const line = (s, Y) => {
    let pts;
    if (s.d.monthly) {   // 每月資料畫成階梯：一整個月同一個高度
      pts = [];
      for (let i = s.i0; i <= s.last; i++) {
        const y = Y(i).toFixed(1), x1 = Math.min(X(i < s.last ? s.d.days[i + 1] : s.d.end), W - pr);
        pts.push(Xc(s.d.days[i]).toFixed(1) + "," + y, x1.toFixed(1) + "," + y);
      }
    } else pts = sample(s.i0, s.last + 1, s.d.c, Math.min(800, W * 2)).map(i => Xc(s.d.days[i]).toFixed(1) + "," + Y(i).toFixed(1));
    el("polyline", {points: pts.join(" "), fill: "none", stroke: s.color, "stroke-width": 1.6, "stroke-linejoin": "round"}, svg);
  };
  const strip = (s, y) => {   // 景氣燈號色帶（2026-11-23）：每個月一格，顏色＝當月燈號
    for (let i = s.i0; i <= s.last; i++) {
      const x0 = Xc(s.d.days[i]), x1 = Math.min(X(i < s.last ? s.d.days[i + 1] : s.d.end), W - pr);
      if (x1 > x0) el("rect", {x: x0.toFixed(1), y: y.toFixed(1), width: (x1 - x0 + 0.3).toFixed(2), height: 5, fill: NDC_COLORS[s.d.l[i]]}, svg);
    }
  };
  const labels = [];
  const chg = (s, i) => {   // 上下排的漲跌：照指標自己的單位（%、bp、點、分），小圖和圖例寫一樣的
    const ch = change(s.base, s.d.c[i], s.m.kind, s.m.dg);
    if (s.m.kind === "score") ch.text += " 分";
    return ch;
  };
  if (stack) {
    ser.forEach((s, k) => {
      const top = pt + k * (PH + GAP);
      let lo = Infinity, hi = -Infinity;
      for (let i = s.i0; i <= s.last; i++) { const v = s.d.c[i]; if (v < lo) lo = v; if (v > hi) hi = v; }
      if (lo === hi) { lo -= 1; hi += 1; }
      const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
      const Yv = v => top + (1 - (v - lo) / (hi - lo)) * PH;
      if (s.d.l) for (const [a, b, k] of [[8.5, 16.5, 0], [16.5, 22.5, 1], [22.5, 31.5, 2], [31.5, 37.5, 3], [37.5, 45.5, 4]]) {
        const y0 = Yv(Math.min(b, hi)), y1 = Yv(Math.max(a, lo));   // 燈號分數區間：9–16 藍、17–22 黃藍、23–31 綠、32–37 黃紅、38–45 紅
        if (y1 > y0) el("rect", {x: pl, y: y0.toFixed(1), width: W - pl - pr, height: (y1 - y0).toFixed(1), fill: NDC_COLORS[k], opacity: 0.14}, svg);
      }
      const ticks = niceTicks(lo, hi, 3), step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
      for (const t of ticks) {
        el("line", {x1: pl, x2: W - pr, y1: Yv(t), y2: Yv(t), stroke: "#262930"}, svg);
        el("text", {x: W - pr + 6, y: Yv(t) + 4}, svg).textContent = tickText(t, step, s.m.suf);
      }
      el("line", {x1: pl, x2: W - pr, y1: Yv(s.base), y2: Yv(s.base), stroke: "#5a5d64", "stroke-dasharray": "3 4"}, svg);
      s.Y = i => Yv(s.d.c[i]);
      line(s, s.Y);
      if (s.d.l) strip(s, top + PH + 3);
      labels.push([top + 13, s, chg(s, s.last)]);
    });
  } else {
    let lo = 0, hi = 0;
    for (const s of ser) for (let i = s.i0; i <= s.last; i++) { const v = s.pct(i); if (v < lo) lo = v; if (v > hi) hi = v; }
    if (lo === hi) { lo -= 1; hi += 1; }
    const Yp = v => pt + (1 - (v - lo) / (hi - lo)) * PH;
    const ticks = niceTicks(lo, hi, 4), step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
    for (const t of ticks) {
      el("line", {x1: pl, x2: W - pr, y1: Yp(t), y2: Yp(t), stroke: t === 0 ? "#5a5d64" : "#262930", "stroke-dasharray": t === 0 ? "3 4" : ""}, svg);
      el("text", {x: W - pr + 6, y: Yp(t) + 4}, svg).textContent = (t > 0 ? "+" : "") + tickText(t, step, "%");
    }
    for (const s of ser) { s.Y = i => Yp(s.pct(i)); line(s, s.Y); }
    for (const s of ser) if (s.d.l) strip(s, pt + PH + 3);
  }
  for (const [y, s, ch] of labels) {   // 每張小圖左上角：名稱＋期間漲跌（最後畫，才不會被線蓋住）
    const t = el("text", {x: pl + 2, y, style: "paint-order:stroke;stroke:#14161a;stroke-width:4px;stroke-linejoin:round;font-size:12px"}, svg);
    const a = el("tspan", {style: `fill:${s.color}`}, t); a.textContent = s.m.name + "  ";
    const b = el("tspan", {style: `fill:${ch.color}`}, t); b.textContent = ch.text;
  }
  timeAxis(svg, T0, T1, X, W, pl, pr, H - 6, pt, H - pb, null);
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dots = ser.map(s => el("circle", {r: 3.5, fill: s.color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg));
  plot.replaceChildren(svg);

  const dot = s => `<span style="color:${s.color}">●</span>`;
  const pctText = v => `${v > 0 ? "▲" : v < 0 ? "▼" : "－"} ${Math.abs(v).toFixed(2)}%`;
  const chgHtml = (s, i) => {
    if (stack) { const ch = chg(s, i); return `<span style="color:${ch.color}">${ch.text}</span>`; }
    const v = s.pct(i);
    return `<span style="color:${v >= 0 ? UP : DN}">${pctText(v)}</span>`;
  };
  const summary = `<b>${RANGE_LABEL[r]}</b>　` + ser.map(s => `<span class="nw">${dot(s)} ${s.m.name} ${chgHtml(s, s.last)}</span>`).join("　") +
    `　<span class="nw" style="color:#8f8d87">${iso(T0)} 起</span>`;
  readout.innerHTML = summary;
  const show = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    const want = T0 + (x - pl) / (W - pl - pr) * (T1 - T0);
    const day = ref.d.days[Math.max(ref.i0, lastLE(ref.d.days, want))];
    vline.setAttribute("x1", X(day)); vline.setAttribute("x2", X(day)); vline.setAttribute("visibility", "visible");
    readout.innerHTML = `<b>${iso(day)}</b>　` + ser.map((s, k) => {
      const i = Math.max(s.i0, lastLE(s.d.days, day));
      dots[k].setAttribute("cx", s.d.monthly ? X(day) : Xc(s.d.days[i])); dots[k].setAttribute("cy", s.Y(i)); dots[k].setAttribute("visibility", "visible");
      const extra = s.d.monthly ? ` ${iso(s.d.days[i]).slice(0, 7)}` : "";   // 每月資料標出是哪個月的
      const light = s.d.l ? ` ${NDC_NAMES[s.d.l[i]]}燈` : "";
      return `<span class="nw">${dot(s)} ${s.m.name}${extra} ${fmt(s.d.c[i], s.m.dg, s.m.suf)}${light} ${chgHtml(s, i)}</span>`;
    }).join("　");
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); dots.forEach(d => d.setAttribute("visibility", "hidden")); readout.innerHTML = summary; };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("pointercancel", hide);
}
document.querySelectorAll(".cmp").forEach(box => {
  box._d = {}; box._range = "1Y"; box._mode = "stack";
  try { box._sel = JSON.parse(localStorage.getItem("mw_compare")); } catch (e) {}   // 記住上次勾了哪些（只存在這台裝置的瀏覽器）
  if (!Array.isArray(box._sel)) box._sel = CMP_DEFAULT.slice();
  box._sel = box._sel.filter(c => CMP_META[c]).slice(0, CMP_MAX);
  const $ = q => box.querySelector(q), $$ = q => [...box.querySelectorAll(q)], readout = $(".readout");
  const opts = $$(".opt"), picker = $(".picker"), bg = $(".pick-bg"), add = $(".add"), find = $(".picker input"), msg = $(".pmsg");
  const optOf = c => opts.find(o => o.dataset.c === c);
  const norm = x => x.normalize("NFKC").toLowerCase().replace(/臺/g, "台").replace(/[^\p{L}\p{N}]/gu, "");
  const small = matchMedia("(max-width:640px)");
  let tab = $(".ptabs button").dataset.g;
  box._slot = {};   // 指標 → 第幾個顏色。加進來時拿第一個沒人用的顏色，之後不變；移除別的指標也不會換色
  const sync = () => {
    for (const c in box._slot) if (!box._sel.includes(c)) delete box._slot[c];
    for (const c of box._sel) if (!(c in box._slot)) { const used = Object.values(box._slot); box._slot[c] = CMP_COLORS.findIndex((_, i) => !used.includes(i)); }
    const full = box._sel.length >= CMP_MAX;
    opts.forEach(o => {
      const on = box._sel.includes(o.dataset.c);
      o.setAttribute("aria-pressed", on);
      o.style.setProperty("--c", on ? CMP_COLORS[box._slot[o.dataset.c]] : "transparent");
      o.disabled = !on && full;
    });
    $(".plist").replaceChildren(...box._sel.map(c => {
      const chip = document.createElement("span"), x = document.createElement("button");
      chip.className = "pchip"; chip.style.setProperty("--c", CMP_COLORS[box._slot[c]]);
      chip.innerHTML = optOf(c).querySelector(".on").innerHTML;
      x.type = "button"; x.textContent = "×"; x.dataset.x = c; x.setAttribute("aria-label", "移除" + CMP_META[c].name);
      chip.append(x); return chip;
    }));
    $(".cnt").textContent = `${box._sel.length}／${CMP_MAX}` + (full ? "　已選滿，按 × 移除再加" : "");
    $(".done").textContent = `完成 ${box._sel.length}／${CMP_MAX}`;   // 手機選單蓋住上面，選了幾個寫在這裡
    $$(".presets button").forEach(p => p.setAttribute("aria-pressed", p.dataset.set.split(",").sort().join() === [...box._sel].sort().join()));
  };
  const filter = () => {   // 有打字：跨組搜尋；沒打字：看選中的那一組
    const q = norm(find.value); let n = 0;
    opts.forEach(o => { const hit = q ? o.dataset.k.replace(/ /g, "").includes(q) : o.dataset.g === tab; o.hidden = !hit; n += hit; });
    $$(".ptabs button").forEach(t => t.setAttribute("aria-pressed", !q && t.dataset.g === tab));
    msg.hidden = n > 0; msg.textContent = n ? "" : `找不到「${find.value.trim()}」，換個名稱或代號試試。`;
  };
  const showPicker = on => {
    picker.hidden = !on; bg.hidden = !on; add.setAttribute("aria-expanded", on);
    document.documentElement.classList.toggle("pick-lock", on && small.matches);
    if (on) { find.value = ""; filter(); if (!small.matches) find.focus({preventScroll: true}); else $(".done").focus({preventScroll: true}); }
    else add.focus({preventScroll: true});
  };
  add.addEventListener("click", () => showPicker(picker.hidden));
  $(".done").addEventListener("click", () => showPicker(false));
  bg.addEventListener("click", () => showPicker(false));
  small.addEventListener("change", () => document.documentElement.classList.toggle("pick-lock", !picker.hidden && small.matches));
  picker.addEventListener("keydown", e => {
    if (e.isComposing) return;   // 注音選字時的 Enter、Esc 不算
    if (e.key === "Escape") { e.preventDefault(); showPicker(false); }
    else if (e.key === "Enter" && e.target === find) { e.preventDefault(); const o = opts.find(o => !o.hidden); if (norm(find.value) && o && !o.disabled) o.click(); }
    else if (e.key === "Tab" && small.matches) {   // 手機版蓋住整頁：Tab 留在選單裡
      const f = [...picker.querySelectorAll("input,button")].filter(x => !x.disabled && x.offsetParent), a = f[0], z = f[f.length - 1];
      if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
    }
  });
  find.addEventListener("input", filter);
  $$(".ptabs button").forEach(t => t.addEventListener("click", () => { tab = t.dataset.g; find.value = ""; filter(); }));
  const load = () => Promise.all([...box._sel].map(c => box._d[c] || loadSeries(c).then(d => { box._d[c] = c === "ndc" ? ndcMonthly(d) : d; })))
    .then(() => cmpRender(box)).catch(() => { readout.textContent = "走勢資料載入失敗。"; });
  sync();
  const body = box.querySelector(".body"), open = box.querySelector(".open");
  const setOpen = on => {   // 展開／收起比較圖
    body.hidden = !on;
    open.setAttribute("aria-expanded", on);
    open.firstChild.textContent = on ? "收起比較圖" : "看比較圖";
    open.lastChild.textContent = on ? "▴" : "▾";
    if (on) load();
  };
  open.addEventListener("click", () => setOpen(body.hidden));
  const pick = (sel, show) => {   // 換一組選擇：記住、更新按鈕；挑新的就自動展開圖
    box._sel = sel;
    try { localStorage.setItem("mw_compare", JSON.stringify(box._sel)); } catch (e) {}
    sync();
    if (!body.hidden) load(); else if (show) setOpen(true);
  };
  opts.forEach(o => o.addEventListener("click", () => {
    const c = o.dataset.c, on = box._sel.includes(c);
    if (on || box._sel.length < CMP_MAX) pick(on ? box._sel.filter(x => x !== c) : [...box._sel, c], !on);
  }));
  $(".plist").addEventListener("click", e => {
    const c = e.target.dataset.x; if (!c) return;
    const k = box._sel.indexOf(c); pick(box._sel.filter(x => x !== c), false);
    const rest = $$(".plist button"); (rest[Math.min(k, rest.length - 1)] || add).focus({preventScroll: true});   // 鍵盤使用者不會掉焦點
  });
  $$(".presets button").forEach(p => p.addEventListener("click", () => pick(p.dataset.set.split(",").filter(c => CMP_META[c]), true)));
  box.querySelectorAll(".ranges button").forEach(b => b.addEventListener("click", () => {
    box._range = b.dataset.r;
    box.querySelectorAll(".ranges button").forEach(x => x.setAttribute("aria-pressed", x === b));
    cmpRender(box);
  }));
  box.querySelectorAll(".modes button").forEach(b => b.addEventListener("click", () => {
    box._mode = b.dataset.m;
    box.querySelectorAll(".modes button").forEach(x => x.setAttribute("aria-pressed", x === b));
    cmpRender(box);
  }));
});
window.addEventListener("resize", () => setTimeout(() => document.querySelectorAll(".cmp").forEach(box => { if (!box.querySelector(".body").hidden) cmpRender(box); }), 170));
"""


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
            back = span_text(s[t_][0], s[r_][0]) if r_ is not None else "還沒回到"
            cls = ' class="now"' if r_ is None else ""
            end = s[r_][0] if r_ is not None else last_d
            # 2026-11-23：點日期，走勢圖切到「最長」，從高點到回到前高塗一段底色
            under = span_text(s[p_][0], end)
            label = f"{'水面下' if r_ is not None else '從高點到現在'} {under}"
            btn = (f'<button type="button" class="ddbtn" aria-pressed="false" data-a="{ep(s[p_][0])}" data-b="{ep(end)}" '
                   f'data-label="{label}">{s[p_][0][:7]} → {s[t_][0][:7]}</button>')
            rows.append(f'<tr{cls}><td>{btn}</td><td class="num" style="color:{DN}">−{abs(depth):.1f}%</td>'
                        f'<td class="num">{span_text(s[p_][0], s[t_][0])}</td><td class="num">{back}</td></tr>')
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
    </table></div>
  </div>""")
    else:
        parts.append(f'<div class="fact"><h3>過去跌超過 {abs(BEAR):.0f}% 的幾次</h3><p>{since} 年以來沒有從前高跌超過 {abs(BEAR):.0f}% 過。</p></div>')
    parts.append(f'<p class="note">用每天收盤價計算，{since} 年起；是價格、不含股息或配息，和實際持有的報酬會有差距。只是歷史紀錄，不代表之後會怎麼走。</p>')
    return f'<div class="facts">{"".join(parts)}</div>'


# ---------- 互動走勢圖（瀏覽器端，純 JavaScript，不用套件） ----------
CHART_JS = r"""
window.MW_SERIES = window.MW_SERIES || {};
const DAY = 86400000, SVGNS = "http://www.w3.org/2000/svg";
const SITE = "https://robert3h.github.io/market_weather/";   // 分享出去的連結一律用線上網址（本機預覽也一樣）
const RANGE_LABEL = {"5D":"5天","1M":"1個月","3M":"3個月","6M":"6個月","YTD":"今年以來","1Y":"1年","3Y":"3年","5Y":"5年","10Y":"10年","20Y":"20年","MAX":"最長"};
const loading = {};

// 點開才載入那個指標的完整歷史（website/series/<代號>.js）
function loadSeries(code) {
  if (MW_SERIES[code]) return Promise.resolve(decode(MW_SERIES[code]));
  if (!loading[code]) loading[code] = new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = "series/" + code + ".js?v=__BUILD__";
    s.onload = () => MW_SERIES[code] ? ok(decode(MW_SERIES[code])) : fail();
    s.onerror = fail;
    document.head.appendChild(s);
  });
  return loading[code];
}
function decode(raw) {            // 日期是「和前一筆差幾天」，還原成 1970 起的天數（景氣燈號是每月資料，沒有 d，不用還原）
  if (!raw.days && raw.d) { let t = 0; raw.days = raw.d.map(x => (t += x)); }
  return raw;
}
const iso = day => new Date(day * DAY).toISOString().slice(0, 10);

// 走勢圖底下的時間刻度（2026-12-18 Robert：「依照不同區間，在底下標記 m 月、y 年」）。看盤軟體常見的做法：
//   1 個半月以內標日期（12/15）；1 年左右標月份（12月、2026年1月：跨年那格和最左邊那格帶年份）；更長標年份（2025年）。
//   太擠就自動隔幾個標一次（手機 1 年＝每 2 個月）。每個刻度畫一條淡淡的直線，方便對到圖上。
// d0、d1：起訖日（天數）；xOf(day)：那天在圖上的 x（交易日圖回傳那天或之後第一個交易日的位置）；
// tdays：交易日清單（只有標日期時用，避免把週末標在週一的位置），沒有就跳過週末。
function timeAxis(svg, d0, d1, xOf, W, pl, pr, y, gTop, gBot, tdays) {
  const tw = t => [...t].reduce((w, ch) => w + (ch.charCodeAt(0) > 255 ? 11 : 6.3), 0);   // 11px 字大約寬度
  const span = Math.max(d1 - d0, 1), room = W - pl - pr, pxDay = room / span;
  const U = (yy, mm, dd) => Date.UTC(yy, mm, dd) / DAY, D = d => new Date(d * DAY);
  const ticks = [];   // {d, long, short}
  if (span <= 45) {
    const cand = tdays ? tdays.filter(d => d >= d0 && d <= d1) : [];
    if (!tdays) for (let d = d0; d <= d1; d++) { const w = D(d).getUTCDay(); if (w && w < 6) cand.push(d); }
    const per = room / Math.max(cand.length, 1), k = Math.max(1, Math.ceil(40 / per));
    for (let j = cand.length - 1; j >= 0; j -= k) { const t = D(cand[j]); const lb = `${t.getUTCMonth() + 1}/${t.getUTCDate()}`; ticks.unshift({d: cand[j], long: lb, short: lb}); }
  } else if (span <= 400) {
    const step = [1, 2, 3, 6].find(k => k * 30.4 * pxDay >= 36) || 6;
    const a = D(d0);
    for (let yy = a.getUTCFullYear(), mm = a.getUTCMonth() + 1; ; mm++) {
      if (mm > 11) { yy++; mm = 0; }
      const d = U(yy, mm, 1); if (d > d1) break;
      if (mm % step) continue;
      const first = !ticks.length;
      ticks.push({d, long: mm === 0 || first ? `${yy}年${mm + 1}月` : `${mm + 1}月`, short: mm === 0 ? `${yy}年` : `${mm + 1}月`});
    }
  } else {
    const step = [1, 2, 5, 10, 20].find(k => k * 365.25 * pxDay >= 46) || 20;
    for (let yy = D(d0).getUTCFullYear() + 1; U(yy, 0, 1) <= d1; yy++)
      if (yy % step === 0) ticks.push({d: U(yy, 0, 1), long: `${yy}年`, short: `${yy}年`});
  }
  const pos = ticks.map(t => ({...t, x: xOf(t.d)})).filter(t => t.x != null && t.x >= pl - 0.5 && t.x <= W - pr + 0.5);
  let lastR = -Infinity;
  pos.forEach((t, k) => {
    const nx = k + 1 < pos.length ? pos[k + 1].x - tw(pos[k + 1].short) / 2 - 6 : W;
    let lb = tw(t.long) / 2 + t.x <= nx ? t.long : t.short;
    let w = tw(lb), left = Math.max(t.x - w / 2, pl), anchor = left > t.x - w / 2 ? "start" : "middle";
    if (left + w > W - 2) { left = W - 2 - w; anchor = "end"; }
    if (left < lastR + 6) return;   // 和前一個標籤疊到：這個不標
    lastR = left + w;
    svg.prepend(el("line", {x1: t.x.toFixed(1), x2: t.x.toFixed(1), y1: gTop, y2: gBot, stroke: "#1f2227"}, svg));   // 放最底層，不蓋到走勢線
    el("text", {x: anchor === "start" ? left : anchor === "end" ? W - 2 : t.x, y, "text-anchor": anchor}, svg).textContent = lb;
  });
}

// 區間起點：最後一個「日期 <= 目標日」的交易日（和 Google 財經一樣拿那天收盤當基準）
function startIndex(days, r) {
  const n = days.length;
  if (r === "MAX") return 0;
  if (r === "5D") return Math.max(0, n - 6);
  const L = new Date(days[n - 1] * DAY);
  const y = L.getUTCFullYear(), m = L.getUTCMonth(), d = L.getUTCDate();
  let target;
  if (r === "YTD") target = Date.UTC(y, 0, 1) / DAY - 1;      // 去年最後一天
  else {
    const mm = m - {"1M":1,"3M":3,"6M":6,"1Y":12,"3Y":36,"5Y":60}[r];
    const dim = new Date(Date.UTC(y, mm + 1, 0)).getUTCDate();
    target = Date.UTC(y, mm, Math.min(d, dim)) / DAY;
  }
  let lo = 0, hi = n - 1, ans = 0;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (days[mid] <= target) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
  return ans;
}

// 點太多（例如最長 1 萬多天）時，每一小段只留最高和最低，畫起來一樣但快很多
function sample(i0, n, c, maxPts) {
  const len = n - i0;
  if (len <= maxPts) return Array.from({length: len}, (_, k) => i0 + k);
  const buckets = Math.floor(maxPts / 2), size = len / buckets, out = [i0];
  for (let b = 0; b < buckets; b++) {
    const s = i0 + Math.floor(b * size), e = Math.min(n, i0 + Math.floor((b + 1) * size));
    let mi = s, ma = s;
    for (let i = s; i < e; i++) { if (c[i] < c[mi]) mi = i; if (c[i] > c[ma]) ma = i; }
    if (mi === ma) out.push(mi); else out.push(Math.min(mi, ma), Math.max(mi, ma));
  }
  out.push(n - 1);
  return out;
}

function sma(c, n) {              // 簡單移動平均：前 n 天收盤的平均，不足 n 天是 null
  const out = new Array(c.length).fill(null); let sum = 0;
  for (let i = 0; i < c.length; i++) { sum += c[i]; if (i >= n) sum -= c[i - n]; if (i >= n - 1) out[i] = sum / n; }
  return out;
}
function niceTicks(lo, hi, count) {
  const span = hi - lo || Math.abs(hi) || 1, raw = span / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw))), e = raw / mag;
  const step = (e < 1.5 ? 1 : e < 3 ? 2 : e < 7 ? 5 : 10) * mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

function fmt(v, dg, suf) {
  const min = dg === 1 ? 0 : dg;
  return v.toLocaleString("en-US", {minimumFractionDigits: min, maximumFractionDigits: dg}) + (suf || "");
}
function change(a, b, kind, dg) {
  const diff = b - a, arrow = diff > 0 ? "▲" : diff < 0 ? "▼" : "－";
  if (kind === "price") {
    const p = (b / a - 1) * 100;
    return {text: arrow + " " + Math.abs(p).toFixed(2) + "%", color: p >= 0 ? UP : DN};
  }
  // 利率：兩天相減 × 100 ＝ bp（1 bp＝0.01 個百分點）
  if (kind === "vol") return {text: arrow + " " + Math.abs((b / a - 1) * 100).toFixed(1) + "%", color: NEUTRAL};
  if (kind === "bp") return {text: arrow + " " + (Math.abs(diff) * 100).toFixed(1) + " bp", color: NEUTRAL};
  return {text: arrow + " " + Math.abs(diff).toFixed(dg), color: NEUTRAL};
}
function el(tag, attrs, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) {
    const v = attrs[k];
    if ((k === "fill" || k === "stroke") && typeof v === "string" && v.startsWith("var(")) e.style.setProperty(k, v);   // 主題色是 CSS 變數
    else e.setAttribute(k, v);
  }
  if (parent) parent.appendChild(e);
  return e;
}

// 河流圖（2026-11-29）：每天對上當天（或前幾天內最近一天）的本益比 → 每股盈餘＝股價 ÷ 本益比；
// 倍數＝所選期間本益比的第 10～90 百分位，切成大約 5 帶、取整數好讀的間隔（例 10、15、20、25、30 倍）
function riverPrep(pe, days, c, i0, last) {
  const pd = pe.days, pc = pe.c, peAt = new Array(last + 1).fill(null);
  let j = 0;
  for (let i = 0; i <= last; i++) {
    while (j + 1 < pd.length && pd[j + 1] <= days[i]) j++;
    if (pd[j] <= days[i] && days[i] - pd[j] <= 10 && pc[j] > 0) peAt[i] = pc[j];   // 虧損（本益比是空的或 0）就不畫
  }
  while (i0 < last && peAt[i0] == null) i0++;
  // 2026-12-11：倍數範圍改用期間本益比的第 10～90 百分位（原本是最低～最高）。
  // 輝達、特斯拉獲利很低的那幾季本益比衝到幾百倍，用最高值會把色帶拉到 250、1500 倍，股價線被壓扁看不到
  const vals = [];
  for (let i = i0; i <= last; i++) if (peAt[i] != null) vals.push(peAt[i]);
  if (!vals.length) return null;
  vals.sort((a, b) => a - b);
  const pct = q => vals[Math.min(vals.length - 1, Math.floor(q * (vals.length - 1)))];
  const lo = pct(0.1), hi = pct(0.9);
  if (hi / lo > 3) {   // 範圍很寬（特斯拉 50～900 倍）：等距切會讓最低一帶從 200 倍起跳 → 改用等比例的整數倍數（50、100、200、500…）
    const cand = [];
    for (let k = 0; k <= 4; k++) for (const b of [1, 1.5, 2, 3, 5, 7]) cand.push(b * 10 ** k);
    let a = cand.filter(v => v <= lo).pop() || cand[0], z = cand.find(v => v >= hi) || cand[cand.length - 1];
    let ms = cand.filter(v => v >= a && v <= z);
    if (ms.length > 6) ms = [0, 1, 2, 3, 4, 5].map(k => ms[Math.round(k * (ms.length - 1) / 5)]);
    return {i0, peAt, mults: ms, eps: i => peAt[i] == null ? null : c[i] / peAt[i]};
  }
  const raw = Math.max((hi - lo) / 5, 0.5), p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(k => k * p).find(s => s >= raw - 1e-9);
  const mults = [];
  // 最低從一個間隔開始，不畫「0 倍」；最多 12 條線，保證一定會停
  for (let m = Math.max(Math.floor(lo / step) * step, step); mults.length < 12; m += step) { mults.push(+m.toFixed(2)); if (m >= hi - 1e-9) break; }
  if (mults.length < 2) mults.push(+(mults[0] + step).toFixed(2));
  return {i0, peAt, mults, eps: i => peAt[i] == null ? null : c[i] / peAt[i]};
}

// 三大法人買賣超（2026-12-05 Robert）：每條線＝從期間起點開始把每天的買賣超加起來（起點那天＝0）；
// 可以多選外資、投信、自營商、合計。有買超也有賣超（正負混在一起），所以畫成幾條線，不疊面積。
function renderFlow(box) {
  const data = box._data; if (!data) return;
  const r = box._range, days = data.days, n = days.length, last = n - 1, i0 = startIndex(days, r);
  const on = FLOW_LINES.filter(([k]) => box.querySelector(`.flowsel button[data-f="${k}"]`).getAttribute("aria-pressed") === "true");
  const daily = k => k === "sum" ? (i => data.c[i] + data.t[i] + data.s[i]) : (i => data[k][i]);
  const lines = on.map(([k, name, color]) => {
    const f = daily(k), cum = new Array(n).fill(0);
    for (let i = i0 + 1; i <= last; i++) cum[i] = cum[i - 1] + f(i);
    return {k, name, color, f, cum};
  });
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const bs = v => `${v >= 0 ? "買超" : "賣超"} ${Math.abs(v).toLocaleString("en-US", {maximumFractionDigits: 0})} 億`;
  if (!lines.length) { plot.replaceChildren(); readout.textContent = "點上面的按鈕，選要看哪幾個法人。"; return; }
  const W = Math.max(plot.clientWidth, 280), H = 230, pl = 4, pr = 58, pt = 10, pb = 34;
  const step = Math.max(1, Math.floor((last - i0) / (W * 2)));
  const pts = []; for (let i = i0; i <= last; i += step) pts.push(i); if (pts[pts.length - 1] !== last) pts.push(last);
  let lo = 0, hi = 0;
  for (const L of lines) for (let i = i0; i <= last; i++) { if (L.cum[i] < lo) lo = L.cum[i]; if (L.cum[i] > hi) hi = L.cum[i]; }
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.05; lo -= pad; hi += pad;
  const span = Math.max(last - i0, 1);
  const X = i => pl + (i - i0) / span * (W - pl - pr), Y = v => pt + (1 - (v - lo) / (hi - lo)) * (H - pt - pb);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${RANGE_LABEL[r]}三大法人累計買賣超：${iso(days[i0])} 到 ${iso(days[last])}`});
  const ticks = niceTicks(lo, hi, 4);
  for (const t of ticks) {
    el("line", {x1: pl, x2: W - pr, y1: Y(t), y2: Y(t), stroke: t === 0 ? "#5a5d64" : "#262930", "stroke-dasharray": t === 0 ? "3 4" : ""}, svg);
    el("text", {x: W - pr + 6, y: Y(t) + 4}, svg).textContent = t.toLocaleString("en-US", {maximumFractionDigits: 0}) + " 億";
  }
  if (!ticks.includes(0)) el("line", {x1: pl, x2: W - pr, y1: Y(0), y2: Y(0), stroke: "#5a5d64", "stroke-dasharray": "3 4"}, svg);
  timeAxis(svg, days[i0], days[last], d => { if (d > days[last]) return null; let a = i0, b = last; while (a < b) { const m = (a + b) >> 1; if (days[m] < d) a = m + 1; else b = m; } return X(a); },
    W, pl, pr, H - 6, pt, H - pb, days);
  for (const L of lines) el("polyline", {points: pts.map(i => X(i).toFixed(1) + "," + Y(L.cum[i]).toFixed(1)).join(" "), fill: "none",
    stroke: L.color, "stroke-width": L.k === "sum" ? 1.2 : 1.8, "stroke-dasharray": L.k === "sum" ? "6 3" : "", "stroke-linejoin": "round"}, svg);
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dots = lines.map(L => el("circle", {r: 3.5, fill: L.color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg));
  plot.replaceChildren(svg);
  const dot = L => `<span style="color:${L.color}">●</span>`;
  const summary = `<b>${RANGE_LABEL[r]}累計</b>　` + lines.map(L => `<span class="nw">${dot(L)} ${L.name} ${bs(L.cum[last])}</span>`).join("　")
    + `　<span class="nw" style="color:#8f8d87">${iso(days[i0])} 起</span>`;
  readout.innerHTML = summary;
  const show = ev => {
    const rect = svg.getBoundingClientRect(), x = (ev.clientX - rect.left) / rect.width * W;
    const i = Math.max(i0, Math.min(last, Math.round(i0 + (x - pl) / (W - pl - pr) * span)));
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("visibility", "visible");
    lines.forEach((L, k) => { dots[k].setAttribute("cx", X(i)); dots[k].setAttribute("cy", Y(L.cum[i])); dots[k].setAttribute("visibility", "visible"); });
    readout.innerHTML = `<b>${iso(days[i])}</b>　` + lines.map(L => `<span class="nw">${dot(L)} ${L.name} 當天${bs(L.f(i))}・累計${bs(L.cum[i])}</span>`).join("　");
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); dots.forEach(d => d.setAttribute("visibility", "hidden")); readout.innerHTML = summary; };
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("pointercancel", hide);
}

function render(box) {
  if (box.dataset.kind === "flow") return renderFlow(box);
  const pe = box._mode === "pe";                 // 「本益比」模式：畫本益比＋期間平均 ±1 標準差
  const river = box._mode === "river";           // 「河流圖」模式：股價＋每股盈餘 × 倍數的色帶（2026-11-29）
  // 成交金額、融資（2026-12-04）：選「上市」「上櫃」時換成那一條自己完整的走勢檔；預設合計，畫成堆疊（Y 軸從 0 起，才看得出比例）
  const part = !pe && !river && (box._mode === "a" || box._mode === "b") ? box._mode : null;
  const data = pe ? box._pe : part ? (box._pd || {})[part] : box._data; if (!data || (river && !box._pe)) return;
  const kind = pe ? "pe" : box.dataset.kind, dg = pe ? 2 : +box.dataset.dg, suf = pe ? "" : (box.dataset.suf || "");
  const stack = !pe && !river && !part && data.a && data.b;
  const r = box._range, days = data.days, c = data.c, n = days.length;
  let i0 = pe && data.monthly && (r === "5D" || r === "1M") ? Math.max(0, n - 2) : startIndex(days, r);   // 每月資料：期間太短時至少畫最近兩個月
  const last = n - 1;
  const rv = river ? riverPrep(box._pe, days, c, i0, last) : null;
  if (rv) i0 = rv.i0;
  const estTag = i => pe && data.est != null && days[i] >= data.est ? '<span style="color:#e0a95a">（估計）</span>' : "";
  let stat = null;
  if (pe) {                                      // 平均和標準差用所選期間的每一天算（選 3 年＝3 年平均）
    let s = 0, s2 = 0, k = last - i0 + 1;
    for (let i = i0; i <= last; i++) { s += c[i]; s2 += c[i] * c[i]; }
    const mean = s / k, sd = Math.sqrt(Math.max(s2 / k - mean * mean, 0));
    stat = {mean, sd, z: v => sd ? (v - mean) / sd : 0};
  }
  const zText = v => { const z = stat.z(v); return (z >= 0 ? "+" : "−") + Math.abs(z).toFixed(1) + "σ"; };
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const W = Math.max(plot.clientWidth, 280), H = 230, pl = 4, pr = 58, pt = 10, pb = 34;   // 圖和日期之間留一條放事件三角形
  const pts = sample(i0, n, c, Math.min(800, W * 2));
  // 移動平均線（只有價格類）：季線 60 日、年線 240 日，用完整歷史算，所以期間短也畫得出來
  const mas = kind === "price" && !river ? MA_LINES.map(m => ({...m, v: data["ma" + m.n] || (data["ma" + m.n] = sma(c, m.n))})) : [];
  let lo = Infinity, hi = -Infinity;
  for (const i of pts) {
    if (c[i] < lo) lo = c[i]; if (c[i] > hi) hi = c[i];
    for (const m of mas) { const v = m.v[i]; if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; } }
  }
  if (stat) { lo = Math.min(lo, stat.mean - stat.sd); hi = Math.max(hi, stat.mean + stat.sd); }
  if (rv) for (const i of pts) { const e = rv.eps(i); if (e != null) { lo = Math.min(lo, e * rv.mults[0]); hi = Math.max(hi, e * rv.mults[rv.mults.length - 1]); } }
  // 2026-12-11：縱軸最多到期間最高股價的 1.8 倍，超出的色帶切掉（不然獲利大增後最上面的倍數帶會把股價線壓扁）
  if (rv) { let ph = -Infinity; for (const i of pts) ph = Math.max(ph, c[i]); hi = Math.min(hi, ph * 1.8); lo = Math.max(lo, 0); }
  if (stack) lo = 0;
  if (lo === hi) { lo -= 1; hi += 1; }
  const span = Math.max(last - i0, 1);
  const X = i => pl + (i - i0) / span * (W - pl - pr);
  const Y = v => pt + (1 - (v - lo) / (hi - lo)) * (H - pt - pb);
  const ch = change(c[i0], c[last], kind, dg);
  const color = river ? "#ecebe6" : kind === "price" ? ch.color : NEUTRAL;   // 河流圖的股價線用白色，紅綠留給漲跌、不和色帶搶

  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `${RANGE_LABEL[r]}走勢：${iso(days[i0])} 到 ${iso(days[last])}，${ch.text}`});
  const ticks = niceTicks(lo, hi, 4);
  const step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
  const tdg = Math.max(0, Math.min(3, -Math.floor(Math.log10(step) + 1e-9)));   // 同一軸的刻度用同樣小數位
  for (const t of ticks) {
    el("line", {x1: pl, x2: W - pr, y1: Y(t), y2: Y(t), stroke: "#262930"}, svg);
    el("text", {x: W - pr + 6, y: Y(t) + 4}, svg).textContent =
      t.toLocaleString("en-US", {minimumFractionDigits: tdg, maximumFractionDigits: tdg}) + suf;
  }
  const xOfDay = d => { let a = i0, b = last; if (d > days[last]) return null; while (a < b) { const m = (a + b) >> 1; if (days[m] < d) a = m + 1; else b = m; } return X(a); };
  timeAxis(svg, days[i0], days[last], xOfDay, W, pl, pr, H - 6, pt, H - pb, days);
  if (stack) {   // 下層上市、上層上櫃；頂端那條線＝合計（下面照常畫）
    const A = pts.map(i => X(i).toFixed(1) + "," + Y(data.a[i]).toFixed(1)), T = pts.map(i => X(i).toFixed(1) + "," + Y(c[i]).toFixed(1));
    const floor = [X(pts[pts.length - 1]).toFixed(1) + "," + Y(0).toFixed(1), X(pts[0]).toFixed(1) + "," + Y(0).toFixed(1)];
    el("polygon", {points: A.concat(floor).join(" "), fill: STACK_COLORS[0], "fill-opacity": 0.4, stroke: "none"}, svg);
    el("polygon", {points: T.concat(A.slice().reverse()).join(" "), fill: STACK_COLORS[1], "fill-opacity": 0.4, stroke: "none"}, svg);
  }
  const peLabels = [];
  // 量類：期間平均（交易日平均，只算有資料的日子）；虛線畫在這裡，摘要和指到某天時都跟它比
  const volMode = !!box.dataset.avg && !pe && !rv;   // 成交金額、P/C 比（data-avg）
  let avg = 0; for (let k = i0; k <= last; k++) avg += c[k]; avg /= (last - i0 + 1);
  const vsAvg = v => {   // pct：差幾 %；diff（P/C 比這種比率）：差幾個百分點
    if (box.dataset.avg === "diff") { const d = v - avg; return (d >= 0 ? "+" : "−") + Math.abs(d).toFixed(dg) + " 個百分點"; }
    const p = (v / avg - 1) * 100; return (p >= 0 ? "+" : "−") + Math.abs(p).toFixed(0) + "%"; };
  const unitTxt = kind === "point" && ["億", "口"].includes(suf.trim()) ? suf : "";   // 融資：增減寫「▲ 40 億」；外資期貨：「▼ 74147 口」
  const otcShare = (a, b) => { let sb = 0, st = 0; for (let k = a; k <= b; k++) { sb += data.b[k]; st += c[k]; } return (st ? sb / st * 100 : 0).toFixed(0) + "%"; };
  if (stat) {                                    // 平均線、±1 標準差線，左邊標數字
    for (const [v, col, label] of [[stat.mean, PE_MEAN, "平均"], [stat.mean + stat.sd, PE_BAND, "+1σ"], [stat.mean - stat.sd, PE_BAND, "−1σ"]]) {
      el("line", {x1: pl, x2: W - pr, y1: Y(v), y2: Y(v), stroke: col, "stroke-dasharray": "5 4", "stroke-width": 1.1}, svg);
      peLabels.push([Y(v) - 4, col, `${label} ${v.toFixed(1)}`]);   // 標籤等曲線畫完再放，才不會被蓋住
    }
  } else if (rv) {                               // 色帶：相鄰兩個倍數之間塗一塊，右邊標「N 倍」
    const rp = pts.filter(i => rv.eps(i) != null), nb = rv.mults.length - 1;
    const cid = "rvclip-" + box.dataset.code;   // 色帶只畫在圖框內（縱軸有上限）
    el("rect", {x: pl, y: pt, width: W - pl - pr, height: H - pt - pb}, el("clipPath", {id: cid}, el("defs", {}, svg)));
    const g = el("g", {"clip-path": `url(#${cid})`}, svg);
    const line = m => rp.map(i => X(i).toFixed(1) + "," + Y(rv.eps(i) * m).toFixed(1));
    for (let k = 0; k < nb; k++) {
      const col = RIVER_COLORS[Math.round(nb > 1 ? k / (nb - 1) * (RIVER_COLORS.length - 1) : 2)];
      el("polygon", {points: line(rv.mults[k]).concat(line(rv.mults[k + 1]).reverse()).join(" "), fill: col, "fill-opacity": 0.34, stroke: "none"}, g);
    }
    const eL = rv.eps(rp[rp.length - 1]);
    let prevY = Infinity;
    for (const m of rv.mults) {
      el("polyline", {points: line(m).join(" "), fill: "none", stroke: "#8f8d87", "stroke-width": 0.6, "stroke-opacity": 0.7}, g);
      const y = Y(eL * m);
      if (y >= pt + 6 && prevY - y >= 12) { peLabels.push([y + 4, "#c9c7c0", `${m} 倍`, true]); prevY = y; }
    }
  } else {   // 虛線旁直接標字（2026-12-04 Robert：「虛線需要標記清楚是什麼」）；標在右端，左端是走勢線的起點會疊在一起
    const base = volMode ? avg : c[i0];
    el("line", {x1: pl, x2: W - pr, y1: Y(base), y2: Y(base), stroke: "#5a5d64", "stroke-dasharray": "3 4"}, svg);
    // 「起點」標在右端（左端是走勢線的起點）；「期間平均」標在左端（右端最近的日子線常常很密）
    peLabels.push([Y(base) - 5, "#8f8d87", volMode ? `期間平均 ${fmt(avg, dg, suf)}` : "起點", !volMode]);
  }
  for (const m of mas) {
    const p = pts.filter(i => m.v[i] != null).map(i => X(i).toFixed(1) + "," + Y(m.v[i]).toFixed(1));
    if (p.length > 1) el("polyline", {points: p.join(" "), fill: "none", stroke: m.color, "stroke-width": 1.2,
      "stroke-dasharray": "5 4", "stroke-linejoin": "round"}, svg);
  }
  el("polyline", {points: pts.map(i => X(i).toFixed(1) + "," + Y(c[i]).toFixed(1)).join(" "),
    fill: "none", stroke: color, "stroke-width": 1.6, "stroke-linejoin": "round"}, svg);
  for (const [y, col, t, right] of peLabels)
    el("text", {x: right ? W - pr - 4 : pl + 2, y, "text-anchor": right ? "end" : "start", style: `fill:${col};paint-order:stroke;stroke:#14161a;stroke-width:4px;stroke-linejoin:round`}, svg).textContent = t;
  // 「過去跌超過 20%」表格點了哪一次：從高點到回到前高塗一段底色（只在指數／股價模式）
  if (box._band && !pe) {
    const seek = v => { let a = i0, b = last; while (a < b) { const m = (a + b) >> 1; if (days[m] < v) a = m + 1; else b = m; } return a; };
    const a = seek(box._band.a), b = seek(box._band.b);
    if (b > a) {
      el("rect", {x: X(a), y: pt, width: Math.max(X(b) - X(a), 1), height: H - pt - pb, fill: "#d97757", "fill-opacity": 0.13}, svg);
      for (const k of [a, b]) el("line", {x1: X(k), x2: X(k), y1: pt, y2: H - pb, stroke: "#d97757", "stroke-dasharray": "2 3"}, svg);
      const lx = X(a) + 6, room = W - pr - lx;
      el("text", {x: room > 90 ? lx : X(b) - 6, y: pt + 14, "text-anchor": room > 90 ? "start" : "end",
        style: "fill:#d97757;font-weight:600;paint-order:stroke;stroke:#14161a;stroke-width:4px;stroke-linejoin:round"}, svg).textContent = box._band.label;
    }
  }
  // 政策事件：期間內、這個市場的事件，在圖底部畫小三角形（非交易日的事件，標在下一個交易日）
  const evs = EVENTS.filter(e => e[0] >= days[i0] && e[0] <= days[last] && (e[1] === "全部" || e[1] === box.dataset.mk))
    .map(e => { let a = i0, b = last; while (a < b) { const m = (a + b) >> 1; if (days[m] < e[0]) a = m + 1; else b = m; } return {i: a, x: X(a), e}; });
  const evMarks = evs.map(v => el("path", {d: `M${(v.x - 4.5).toFixed(1)},${H - pb + 11} l4.5,-8 l4.5,8 z`, fill: EV_COLOR}, svg));
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dot = el("circle", {r: 4, fill: color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg);
  plot.replaceChildren(svg);
  const evline = box.querySelector(".evline");
  evline.textContent = evs.length ? `▲ 這段期間有 ${evs.length} 個政策事件` : "";
  evline.classList.remove("on");
  const showEvent = v => {   // 用 textContent 組，事件文字不會被當成 HTML
    evMarks.forEach((m, k) => m.style.fill = evs[k] === v ? "#d97757" : EV_COLOR);
    evline.replaceChildren();
    const b = document.createElement("b"); b.textContent = iso(v.e[0]) + "　"; evline.append(b, v.e[2]);
    if (v.e[3]) {
      const a = document.createElement("a"); a.href = v.e[3]; a.target = "_blank"; a.rel = "noopener"; a.textContent = "原文 ↗";
      evline.append("　", a);
    }
    evline.classList.add("on");
  };

  const band = v => {                            // 本益比落在哪兩個倍數之間
    const m = rv.mults; if (v <= m[0]) return `${m[0]} 倍以下`; if (v >= m[m.length - 1]) return `${m[m.length - 1]} 倍以上`;
    for (let k = 0; k < m.length - 1; k++) if (v < m[k + 1]) return `${m[k]}～${m[k + 1]} 倍那一帶`;
  };
  const riverText = i => rv.peAt[i] == null ? "這天沒有本益比"
    : `本益比 ${rv.peAt[i].toFixed(2)} 倍　<span class="nw"><span style="color:#8f8d87">位置</span> ${band(rv.peAt[i])}</span>　<span class="nw"><span style="color:#8f8d87">每股盈餘（近四季）</span> ${rv.eps(i).toFixed(2)}</span>`;
  const summary = rv
    ? `<b>${RANGE_LABEL[r]}</b>　股價 ${fmt(c[last], dg, suf)}　${riverText(last)}`
    : river ? "這段期間沒有本益比資料。"
    : pe
    ? `<b>${RANGE_LABEL[r]}</b>　本益比 ${c[last].toFixed(2)} 倍${estTag(last)}　<span class="nw"><span style="color:#8f8d87">平均</span> ${stat.mean.toFixed(1)}</span>　<span class="nw"><span style="color:#8f8d87">位置</span> ${zText(c[last])}</span>`
    : volMode
    ? `<b>${RANGE_LABEL[r]}</b>　<span class="nw"><span style="color:#8f8d87">${box.dataset.avg === "diff" ? "期間平均" : "平均每日"}</span> ${fmt(avg, dg, suf)}</span>　<span class="nw"><span style="color:#8f8d87">最新</span> ${fmt(c[last], dg, suf)}（比平均 ${vsAvg(c[last])}）</span>${stack ? `　<span class="nw"><span style="color:#8f8d87">上櫃占</span> ${otcShare(i0, last)}</span>` : ""}`
    : `<b>${RANGE_LABEL[r]}</b>　<span style="color:${ch.color}">${ch.text}${unitTxt}</span>　<span style="color:#8f8d87">${iso(days[i0])} → ${iso(days[last])}</span>${stack ? `　<span class="nw"><span style="color:#8f8d87">上櫃占</span> ${otcShare(i0, last)}</span>` : ""}`;
  readout.innerHTML = summary;

  const show = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    let i = Math.max(i0, Math.min(last, Math.round(i0 + (x - pl) / (W - pl - pr) * span)));
    const tol = 10 * W / rect.width;   // 靠近三角形 10px 內就算指到事件（期間長時一天不到 1px，對不準）
    let near = null;
    for (const v of evs) if (Math.abs(v.x - x) <= tol && (!near || Math.abs(v.x - x) < Math.abs(near.x - x))) near = v;
    if (near) { i = near.i; showEvent(near); }
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("visibility", "visible");
    dot.setAttribute("cx", X(i)); dot.setAttribute("cy", Y(c[i])); dot.setAttribute("visibility", "visible");
    if (rv) { readout.innerHTML = `<b>${iso(days[i])}</b>　股價 ${fmt(c[i], dg, suf)}　${riverText(i)}`; return; }
    if (pe) {
      readout.innerHTML = `<b>${iso(days[i])}</b>　本益比 ${c[i].toFixed(2)} 倍${estTag(i)}　<span class="nw"><span style="color:#8f8d87">較期間平均</span> ${zText(c[i])}</span>`;
      return;
    }
    if (volMode) {
      readout.innerHTML = stack
        ? `<b>${iso(days[i])}</b>　合計 ${fmt(c[i], dg, suf)}　<span class="nw"><span style="color:#8f8d87">上市</span> ${fmt(data.a[i], dg, suf)}＋<span style="color:#8f8d87">上櫃</span> ${fmt(data.b[i], dg, suf)}（上櫃占 ${otcShare(i, i)}）</span>　<span class="nw"><span style="color:#8f8d87">比期間平均</span> ${vsAvg(c[i])}</span>`
        : `<b>${iso(days[i])}</b>　${fmt(c[i], dg, suf)}　<span style="color:#8f8d87">比期間平均</span> ${vsAvg(c[i])}`;
      return;
    }
    const ci = change(c[i0], c[i], kind, dg);
    if (stack) {   // 融資（跟起點比）的堆疊：寫出上市、上櫃各多少
      readout.innerHTML = `<b>${iso(days[i])}</b>　合計 ${fmt(c[i], dg, suf)}　<span class="nw"><span style="color:#8f8d87">上市</span> ${fmt(data.a[i], dg, suf)}＋<span style="color:#8f8d87">上櫃</span> ${fmt(data.b[i], dg, suf)}（上櫃占 ${otcShare(i, i)}）</span>　<span class="nw"><span style="color:#8f8d87">較起點</span> <span style="color:${ci.color}">${ci.text}${unitTxt}</span></span>`;
      return;
    }
    let extra = "";
    const y = mas.find(m => m.n === 240);
    if (y && y.v[i] != null) {
      const d = (c[i] / y.v[i] - 1) * 100;
      extra = `　<span class="nw"><span style="color:#8f8d87">距年線</span> ${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}%</span>`;
    }
    readout.innerHTML = `<b>${iso(days[i])}</b>　${fmt(c[i], dg, suf)}　<span style="color:#8f8d87">較起點</span> <span style="color:${ci.color}">${ci.text}${unitTxt}</span>${extra}`;
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); readout.innerHTML = summary; };

  // 區間量測（2026-12-01 Robert：「選取一個區間時，自動算出這個區間的變化」）：
  // 滑鼠按住拖曳、手指左右滑，量起訖漲跌、經過幾天、這段期間最大回檔；放開後結果留著，再點一下清掉。
  // 本益比、河流圖模式不量（那兩種看的是倍數位置，不是漲跌）。
  const measurable = !pe && !rv;
  const selRect = el("rect", {y: pt, height: H - pt - pb, fill: "#8f8d87", "fill-opacity": 0.16, visibility: "hidden"}, svg);
  const selLine = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dot2 = el("circle", {r: 4, fill: color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg);
  const unit = box.dataset.code === "btc" ? "天" : "個交易日";
  let anchor = null, held = false, downX = 0;
  const idxAt = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    return Math.max(i0, Math.min(last, Math.round(i0 + (x - pl) / (W - pl - pr) * span)));
  };
  const clearSel = () => { held = false; for (const e of [selRect, selLine, dot2]) e.setAttribute("visibility", "hidden"); };
  const measure = b => {
    const a = anchor, lo = Math.min(a, b), hi = Math.max(a, b);
    selRect.setAttribute("x", X(lo)); selRect.setAttribute("width", Math.max(X(hi) - X(lo), 1)); selRect.setAttribute("visibility", "visible");
    selLine.setAttribute("x1", X(a)); selLine.setAttribute("x2", X(a)); selLine.setAttribute("visibility", "visible");
    dot2.setAttribute("cx", X(a)); dot2.setAttribute("cy", Y(c[a])); dot2.setAttribute("visibility", "visible");
    vline.setAttribute("x1", X(b)); vline.setAttribute("x2", X(b)); vline.setAttribute("visibility", "visible");
    dot.setAttribute("cx", X(b)); dot.setAttribute("cy", Y(c[b])); dot.setAttribute("visibility", "visible");
    const ci = change(c[lo], c[hi], kind, dg);
    let dd = "";
    if (kind === "price") {   // 這段期間最大回檔：從期間內的高點往下跌最多的一次
      let peak = c[lo], worst = 0;
      for (let k = lo; k <= hi; k++) { if (c[k] > peak) peak = c[k]; worst = Math.min(worst, c[k] / peak - 1); }
      dd = `　<span class="nw"><span style="color:#8f8d87">期間最大回檔</span> ${worst < 0 ? "−" + Math.abs(worst * 100).toFixed(1) + "%" : "沒有"}</span>`;
    }
    readout.innerHTML = `<b>${iso(days[lo])} → ${iso(days[hi])}</b>　<span style="color:${ci.color}">${ci.text}</span>`
      + `　<span class="nw"><span style="color:#8f8d87">經過</span> ${hi - lo} ${unit}</span>${dd}`;
  };
  svg.addEventListener("pointerdown", ev => {
    clearSel();
    if (measurable) { anchor = idxAt(ev); downX = ev.clientX; if (ev.pointerType === "mouse") svg.setPointerCapture(ev.pointerId); }
    show(ev);
  });
  svg.addEventListener("pointermove", ev => {
    // 移動 6px 以上才算拖曳：手指點一下的晃動不算
    if (anchor != null && (held || Math.abs(ev.clientX - downX) >= 6)) {
      const b = idxAt(ev);
      if (b !== anchor) { held = true; measure(b); return; }
    }
    if (held) return;   // 量好的結果留著，滑鼠經過不蓋掉
    show(ev);
  });
  svg.addEventListener("pointerup", () => { anchor = null; });
  svg.addEventListener("pointerleave", ev => {
    if (held && ev.pointerType !== "mouse") return;   // 手指放開也會觸發，結果要留著
    anchor = null; clearSel(); hide();
  });
  svg.addEventListener("pointercancel", () => { anchor = null; clearSel(); hide(); });
}

document.querySelectorAll(".chart").forEach(box => {
  box._range = "1Y";
  const det = box.closest("details");
  det.addEventListener("toggle", () => {
    if (!det.open || box._data) { if (det.open) render(box); return; }
    loadSeries(box.dataset.code).then(d => { box._data = d; render(box); })
      .catch(() => { box.querySelector(".readout").textContent = "走勢資料載入失敗。"; });
  });
  box.querySelectorAll(".ranges button").forEach(b => b.addEventListener("click", () => {
    box._range = b.dataset.r;
    box.querySelectorAll(".ranges button").forEach(x => x.setAttribute("aria-pressed", x === b));
    render(box);
  }));
  box.querySelectorAll(".flowsel button").forEach(b => b.addEventListener("click", () => {   // 三大法人：可多選
    b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"));
    render(box);
  }));
  box.querySelectorAll(".modes button").forEach(b => b.addEventListener("click", () => {   // 股價｜本益比
    box._mode = b.dataset.m;
    box.querySelectorAll(".modes button").forEach(x => x.setAttribute("aria-pressed", x === b));
    box.querySelectorAll(".legend").forEach(l => { l.hidden = l.dataset.for !== box._mode; });
    const pm = box._mode === "a" || box._mode === "b" ? box._mode : null;   // 上市／上櫃：第一次切過去才載入
    if (pm && !(box._pd || {})[pm]) {
      box.querySelector(".readout").textContent = "載入中…";
      loadSeries(box.dataset["p" + pm]).then(d => { (box._pd = box._pd || {})[pm] = d; render(box); })
        .catch(() => { box.querySelector(".readout").textContent = "走勢資料載入失敗。"; });
    } else if ((box._mode === "pe" || box._mode === "river") && !box._pe) {   // 河流圖也要本益比
      box.querySelector(".readout").textContent = "載入中…";
      loadSeries(box.dataset.pe).then(d => { box._pe = d; render(box); })
        .catch(() => { box.querySelector(".readout").textContent = "本益比資料載入失敗。"; });
    } else render(box);
  }));
});
document.querySelectorAll(".ddbtn").forEach(btn => btn.addEventListener("click", () => {
  const det = btn.closest("details"), box = det.querySelector(".chart"), on = btn.getAttribute("aria-pressed") !== "true";
  det.querySelectorAll(".ddbtn").forEach(b => b.setAttribute("aria-pressed", "false"));
  box._band = on ? {a: +btn.dataset.a, b: +btn.dataset.b, label: btn.dataset.label} : null;
  btn.setAttribute("aria-pressed", String(on));
  if (box._mode === "pe" || box._mode === "river") box.querySelector('.modes button[data-m="price"]').click();   // 本益比、河流圖模式不畫，先切回指數
  if (on) box.querySelector('.ranges button[data-r="MAX"]').click(); else render(box);
  if (on) box.scrollIntoView({block: "nearest"});
}));

// ---------- 存圖（2026-11-27）：把現在畫面上的走勢圖畫到 canvas，照目前的深淺色、漲跌顏色 ----------
// 頁面顏色是 CSS 變數，SVG 單獨變成圖片時讀不到 → 先把每個元素「實際算出來的顏色」寫死在複本上
// 晴雨日曆存圖（2026-12-06 Robert：「日曆也加上」）：日曆是一格一格的 HTML，不是 SVG 圖，照畫面上每一格的位置、顏色畫到 canvas
function calImage(box) {
  const cal = box.querySelector(".cal"), r0 = cal.getBoundingClientRect();
  if (!r0.width) return Promise.reject(new Error("no calendar"));
  const font = getComputedStyle(document.body).fontFamily;
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const bg = css("--c-bg") || getComputedStyle(document.body).backgroundColor, ink = css("--c-ink") || "#ecebe6", muted = css("--c-muted") || "gray";
  const name = "晴雨日曆", title = box.querySelector(".calhead h2").textContent.trim();
  const sub = box.querySelector(".calhead span").innerText.split("\n").map(t => t.trim()).filter(Boolean);
  const rel = el => { const r = el.getBoundingClientRect(); return {x: r.left - r0.left, y: r.top - r0.top, w: r.width, h: r.height}; };
  const icons = [...cal.querySelectorAll(".ch svg")].map(svg => {
    const copy = svg.cloneNode(true), a = svg.querySelectorAll("*"), b = copy.querySelectorAll("*");
    a.forEach((o, k) => { const s = getComputedStyle(o);
      b[k].setAttribute("style", `fill:${s.fill};stroke:${s.stroke};stroke-width:${s.strokeWidth};stroke-linecap:${s.strokeLinecap};stroke-linejoin:${s.strokeLinejoin}`); });
    const r = rel(svg); copy.setAttribute("xmlns", SVGNS); copy.setAttribute("width", r.w * 2); copy.setAttribute("height", r.h * 2); copy.removeAttribute("class");
    const im = new Image(); im.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
    return {im, r, p: im.decode().catch(() => {})};
  });
  return Promise.all(icons.map(i => i.p)).then(() => new Promise((ok, fail) => {
    const S = 2, pad = 20, W = r0.width, H = r0.height, headH = 30 + sub.length * 18 + 8, footH = 50;
    const cw = Math.max(W + pad * 2, 360), chh = pad + headH + H + footH;
    const cv = document.createElement("canvas"); cv.width = cw * S; cv.height = chh * S;
    const g = cv.getContext("2d"); g.scale(S, S);
    g.fillStyle = bg; g.fillRect(0, 0, cw, chh); g.textBaseline = "alphabetic";
    g.font = `700 18px ${font}`; g.fillStyle = ink; g.fillText(name, pad, pad + 18);
    g.font = `13px ${font}`; g.fillStyle = muted; g.fillText(title, pad + g.measureText(name).width + 40, pad + 18);
    sub.forEach((t, k) => g.fillText(t, pad, pad + 30 + 14 + k * 18));
    const ox = pad, oy = pad + headH;
    const rr = (r, rad) => { g.beginPath(); g.roundRect ? g.roundRect(ox + r.x, oy + r.y, r.w, r.h, rad) : g.rect(ox + r.x, oy + r.y, r.w, r.h); };
    cal.querySelectorAll(".ch").forEach(el => { rr(rel(el), 3); g.fillStyle = getComputedStyle(el).backgroundColor; g.fill(); });
    cal.querySelectorAll(".cell-off").forEach(el => { rr(rel(el), 4); g.setLineDash([3, 3]); g.strokeStyle = getComputedStyle(el).borderTopColor; g.lineWidth = 1; g.stroke(); g.setLineDash([]); });
    icons.forEach(({im, r}) => { try { g.drawImage(im, ox + r.x, oy + r.y, r.w, r.h); } catch (e) {} });
    cal.querySelectorAll(".calwd, .calside small, .calside .tu span").forEach(el => {
      const s = getComputedStyle(el), r = rel(el); g.font = `${s.fontSize} ${font}`; g.fillStyle = s.color;
      const t = el.textContent.trim(), tw = g.measureText(t).width;
      g.fillText(t, ox + r.x + (s.textAlign === "left" ? 0 : (r.w - tw) / 2), oy + r.y + r.h / 2 + parseFloat(s.fontSize) * 0.36);
    });
    g.font = `12px ${font}`; g.fillStyle = muted;
    g.fillText(`資料至 ${box.dataset.last}　每格上半＝台股、下半＝前一晚美股`, pad, oy + H + 22, cw - pad * 2);
    g.fillText("股市晴雨表 robert3h.github.io/market_weather・非投資建議", pad, oy + H + 39, cw - pad * 2);
    cv.toBlob(bl => bl ? ok({blob: bl, url: cv.toDataURL("image/png"), name, last: box.dataset.last}) : fail(new Error("toBlob")), "image/png");
  }));
}
function chartImage(box) {
  if (box.classList.contains("calbox")) return calImage(box);
  const svg = box.querySelector(".plot svg");
  if (!svg) return Promise.reject(new Error("no chart"));
  const isCmp = box.classList.contains("cmp");   // 比較圖（2026-11-27 Robert：「疊圖也要可以下載」）
  const row = box.closest("details"), nameEl = row && row.querySelector(".name");
  const name = isCmp ? "比較" : nameEl ? (nameEl.firstChild.textContent || "").trim() : box.dataset.code;
  const src = isCmp ? (box._mode === "overlay" ? "疊在一起：從期間起點算漲跌 %，由高到低" : "各自刻度，依漲跌幅由高到低")
    : nameEl && nameEl.querySelector("small") ? nameEl.querySelector("small").textContent.trim() : "";
  const data = box._mode === "pe" ? box._pe : box._data;
  const isNdc = box.classList.contains("ndc");   // 景氣燈號（2026-12-06 補分享）：每月一筆，資料至＝最後一個有分數的月份
  const ndcLast = d => { const [y0, m0] = d.start.split("-").map(Number); let k = d.s.length - 1; while (k > 0 && d.s[k] == null) k--;
    const t = y0 * 12 + m0 - 1 + k; return Math.floor(t / 12) + "-" + String(t % 12 + 1).padStart(2, "0"); };
  const last = isCmp ? (box._T1 || "") : !data ? "" : isNdc ? ndcLast(data) : iso(data.days[data.days.length - 1]);
  const srcOf = c => c === "ndc" ? "國發會" : ((document.querySelector(`.chart[data-code="${c}"]`) || {dataset: {}}).dataset.src || "");
  const from = isCmp ? [...new Set((box._sel || []).map(srcOf).filter(Boolean))].join("、")
    : box._mode === "pe" ? box.dataset.pesrc : box.dataset.src;
  const cs = getComputedStyle(box), font = getComputedStyle(document.body).fontFamily;
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const bg = css("--c-bg") || getComputedStyle(document.body).backgroundColor, ink = css("--c-ink") || cs.color, muted = css("--c-muted") || "gray";
  const vb = svg.viewBox.baseVal, W = vb.width, H = vb.height;
  const copy = svg.cloneNode(true), a = svg.querySelectorAll("*"), b = copy.querySelectorAll("*");
  a.forEach((o, k) => {
    const s = getComputedStyle(o), t = b[k];
    if (s.visibility === "hidden" || s.display === "none") { t.remove(); return; }   // 滑鼠十字線、圓點不要
    let st = `fill:${s.fill};stroke:${s.stroke};fill-opacity:${s.fillOpacity};stroke-opacity:${s.strokeOpacity};stroke-width:${s.strokeWidth};stroke-dasharray:${s.strokeDasharray};paint-order:${s.paintOrder}`;
    if (o.tagName === "text") st += `;font-family:${font};font-size:${s.fontSize};font-weight:${s.fontWeight};font-variant-numeric:tabular-nums`;
    t.setAttribute("style", st);
  });
  copy.setAttribute("xmlns", SVGNS); copy.setAttribute("width", W); copy.setAttribute("height", H);
  copy.removeAttribute("class");
  const url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
  return new Promise((ok, fail) => {
    const img = new Image();
    img.onerror = fail;
    img.onload = () => {
      const S = 2, pad = 20, titleH = 30, LH = 22, legs = [...box.querySelectorAll(".legend:not([hidden]) span")];
      const cw = W + pad * 2, maxX = cw - pad, FS = 14;
      // 期間、漲跌那一行：每一段照網頁上的顏色畫；放不下就換行（比較圖最多 5 個指標、手機圖窄）
      const m = document.createElement("canvas").getContext("2d");
      const ro = box.querySelector(".readout"), roColor = getComputedStyle(ro).color;
      const draw = (g, n, color, st, paint) => {    // 畫（或只量）一個節點，st.x 往右推
        if (n.nodeType === 3) {
          if (!n.textContent) return;
          if (paint) { g.fillStyle = color; g.fillText(n.textContent, st.x, st.y); }
          st.x += g.measureText(n.textContent).width;
        } else if (n.nodeType === 1) {
          const s = getComputedStyle(n), was = g.font;
          if (+s.fontWeight >= 600) g.font = `700 ${FS}px ${font}`;
          n.childNodes.forEach(c => draw(g, c, s.color, st, paint)); g.font = was;
        }
      };
      m.font = `${FS}px ${font}`;
      const place = [];                             // 每一段：放在第幾行、x 多少
      let line = 0, px = pad;
      for (const n of ro.childNodes) {
        const st = {x: 0, y: 0}; draw(m, n, roColor, st, false);
        const blank = n.nodeType === 3 && !n.textContent.trim();
        if (px + st.x > maxX && px > pad) { line++; px = pad; if (blank) continue; }
        if (blank && px === pad) continue;
        place.push([n, line, px]); px += st.x;
      }
      const readH = (line + 1) * LH + 6;
      m.font = `12px ${font}`;
      const f1 = `資料至 ${last}${from ? "　來源：" + from : ""}`, f2 = "股市晴雨表 robert3h.github.io/market_weather・非投資建議";
      const two = m.measureText(f1 + "　" + f2).width > cw - pad * 2;   // 頁尾放不下就分兩行
      const legH = legs.length ? 22 : 0, footH = two ? 50 : 34;
      const chh = pad + titleH + readH + H + legH + footH;
      const cv = document.createElement("canvas"); cv.width = cw * S; cv.height = chh * S;
      const g = cv.getContext("2d"); g.scale(S, S);
      g.fillStyle = bg; g.fillRect(0, 0, cw, chh);
      g.textBaseline = "alphabetic";
      let y = pad + 18, x;
      g.font = `700 18px ${font}`; g.fillStyle = ink; g.fillText(name, pad, y);
      const nw = g.measureText(name).width;
      if (src && cw - pad * 2 - nw - 10 > 40) { g.font = `13px ${font}`; g.fillStyle = muted; g.fillText(src, pad + nw + 10, y, cw - pad * 2 - nw - 10); }
      g.font = `${FS}px ${font}`;
      for (const [n, ln, x0] of place) draw(g, n, roColor, {x: x0, y: pad + titleH + 14 + ln * LH}, true);
      g.drawImage(img, pad, pad + titleH + readH, W, H);
      y = pad + titleH + readH + H;
      if (legs.length) {                            // 圖例：虛線＋文字
        x = pad; g.font = `12px ${font}`;
        for (const l of legs) {
          const i = l.querySelector("i");
          if (i && i.classList.contains("sw")) {   // 景氣燈號的色塊圖例
            g.fillStyle = getComputedStyle(i).backgroundColor; g.fillRect(x, y - 1, 10, 10); x += 15;
          } else if (i) { g.strokeStyle = getComputedStyle(i).borderTopColor; g.lineWidth = 2; g.setLineDash([4, 3]);
            g.beginPath(); g.moveTo(x, y + 4); g.lineTo(x + 18, y + 4); g.stroke(); g.setLineDash([]); x += 23; }
          g.fillStyle = muted; g.fillText(l.textContent, x, y + 8); x += g.measureText(l.textContent).width + 14;
        }
        y += legH;
      }
      g.font = `12px ${font}`; g.fillStyle = muted;
      if (two) { g.fillText(f1, pad, y + 20, cw - pad * 2); g.fillText(f2, pad, y + 37, cw - pad * 2); }
      else g.fillText(f1 + "　" + f2, pad, y + 20, cw - pad * 2);
      cv.toBlob(bl => bl ? ok({blob: bl, url: cv.toDataURL("image/png"), name, last}) : fail(new Error("toBlob")), "image/png");
    };
    img.src = url;
  });
}
function xpName(box, info) {
  return `股市晴雨表_${info.name}${box._range ? "_" + (RANGE_LABEL[box._range] || box._range) : ""}_資料至${info.last}.png`.replace(/[\\/:*?"<>|\s]+/g, "");
}
document.querySelectorAll(".xp").forEach(xp => {
  const box = xp.closest(".chart, .cmp, .ndc, .calbox"), msg = xp.querySelector(".xp-msg");
  const say = t => { msg.textContent = t; clearTimeout(xp._t); xp._t = setTimeout(() => { msg.textContent = ""; }, 4000); };
  const copyBtn = xp.querySelector('[data-x="copy"]');
  if (!(navigator.clipboard && window.ClipboardItem)) copyBtn.hidden = true;   // 不支援複製圖片的瀏覽器就不顯示這一項
  // 分享（2026-12-04）：手機各自的分享選單（iPhone、Android 自動是自己的樣子），不用分開寫。
  // iPhone 的 Safari 要「點下去的當下」就叫分享選單，所以選單一打開就先把圖做好放著；圖換了（期間、模式、顏色）就重做
  const shareBtn = xp.querySelector('[data-x="share"]');
  if (!navigator.share) shareBtn.textContent = "複製連結";
  const link = SITE + "#" + ((box.closest("[id]") || {}).id || "");
  const sig = () => [box._range, box._mode, (box.querySelector(".readout") || {}).textContent,
    document.documentElement.getAttribute("data-theme"), document.documentElement.getAttribute("data-updn")].join("|");
  const prep = () => { const s = sig(); if (xp._sig === s) return; xp._sig = s; xp._shot = null;
    chartImage(box).then(i => { if (xp._sig === s) xp._shot = i; }).catch(() => { xp._sig = null; }); };
  xp.addEventListener("toggle", () => { if (xp.open && navigator.share) prep(); });
  shareBtn.addEventListener("pointerenter", () => { if (navigator.share) prep(); });
  const copyLink = () => (navigator.clipboard ? navigator.clipboard.writeText(link) : Promise.reject())
    .then(() => say("已複製連結，可以貼到 LINE"), () => say("連結：" + link));
  xp.addEventListener("click", ev => {
    const btn = ev.target.closest("button[data-x]"); if (!btn) return;
    const act = btn.dataset.x;
    if (act === "share") {
      if (!navigator.share) { copyLink(); return; }
      const go = info => {
        const t = `${info.name}（資料至 ${info.last}）`;
        const file = new File([info.blob], xpName(box, info), {type: "image/png"});
        if (navigator.canShare && navigator.canShare({files: [file]}))
          return navigator.share({files: [file], title: t, text: t + "\n" + link});
        return navigator.share({title: t, text: t, url: link});   // 不能分享圖片檔（例如某些 App 內建瀏覽器）→ 分享網址
      };
      const ready = xp._sig === sig() && xp._shot;
      (ready ? go(xp._shot) : chartImage(box).then(go)).then(() => say("已分享"), e => {
        if (e && e.name === "AbortError") return;   // 自己按了取消
        xp._sig = null; prep(); say("圖剛做好，請再按一次「分享」");   // iPhone：等做圖太久就不讓叫分享選單
      });
      return;
    }
    if (act === "copy") {   // Safari 要在點擊當下就呼叫 clipboard.write，所以把「做圖」的 Promise 直接交給它
      const p = chartImage(box);
      navigator.clipboard.write([new ClipboardItem({"image/png": p.then(r => r.blob)})])
        .then(() => { say("已複製，可以直接貼到 PPT、LINE"); })
        .catch(() => say("這個瀏覽器不能複製圖片，請改用「下載 PNG」"));
      return;
    }
    chartImage(box).then(info => {
      if (act === "png") {
        const file = new File([info.blob], xpName(box, info), {type: "image/png"});
        if (matchMedia("(pointer:coarse)").matches && navigator.canShare && navigator.canShare({files: [file]})) {
          navigator.share({files: [file]}).catch(() => {});   // 手機：叫出分享選單，可以存到相簿
        } else {
          const a = document.createElement("a"); a.href = URL.createObjectURL(info.blob); a.download = file.name;
          document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        }
        say("已存成圖片");
      } else {               // 只印這一張圖：放進列印專用的框，印完拿掉；在列印視窗選「另存為 PDF」就是 PDF
        let pr = document.getElementById("xp-print");
        if (!pr) { pr = document.createElement("div"); pr.id = "xp-print"; document.body.appendChild(pr); }
        const im = new Image(); im.alt = info.name + "走勢圖"; im.src = info.url;
        pr.replaceChildren(im);
        const done = () => { document.documentElement.classList.remove("print1"); pr.replaceChildren(); removeEventListener("afterprint", done); };
        addEventListener("afterprint", done);
        document.documentElement.classList.add("print1");
       
        // 2026-12-06 Robert：日曆這種直的圖印出來被切成兩頁 → 整張縮到一頁裡（max-height），直的圖用直向紙、橫的用橫向
        im.decode().catch(() => {}).then(() => {
          let pg = document.getElementById("xp-page");
          if (!pg) { pg = document.createElement("style"); pg.id = "xp-page"; document.head.appendChild(pg); }
          pg.textContent = `@page{size:${im.naturalHeight > im.naturalWidth ? "portrait" : "landscape"}}`;
          window.print();
        });
      }
    }).catch(() => say("圖還沒畫好，請先展開走勢圖"));
  });
});
// 分享出去的連結（#i-代號）：打開那一列和所在的分組，捲過去（2026-12-04）
function openHash() {
  const id = decodeURIComponent(location.hash.slice(1)), t = /^i-/.test(id) && document.getElementById(id);
  if (!t) return;
  for (let p = t; p; p = p.parentElement) if (p.tagName === "DETAILS") p.open = true;
  setTimeout(() => t.scrollIntoView({block: "start"}), 120);
}
openHash(); addEventListener("hashchange", openHash);
let resizeTimer;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => document.querySelectorAll("details[open] > .chart").forEach(render), 150);
});
"""


# ---------- 回測頁（第 6 輪，2026-11-23）：website/backtest.html ----------
sys.path.insert(0, str(Path(__file__).resolve().parent))   # python -I 不會把程式所在資料夾放進搜尋路徑
import backtest as bt   # noqa: E402

BT_NAMES = {"taiex": "加權指數", "spx": "標普 500", "qqq": "那斯達克 100（QQQ）"}

BT_CSS = """*{box-sizing:border-box}
html{scroll-padding-top:64px}
@media (max-width:480px){html{scroll-padding-top:92px}}
body{margin:0;background:#14161a;color:#ecebe6;font-family:"Noto Sans TC","Microsoft JhengHei","PingFang TC",system-ui,sans-serif;-webkit-text-size-adjust:100%}
.site-header{position:sticky;top:0;z-index:20;background:#14161a;border-bottom:1px solid #262930}
.hwrap{max-width:1180px;margin:0 auto;padding:8px 1rem;display:flex;align-items:center;gap:4px 16px}
.brand{display:inline-flex;align-items:center;gap:8px;min-height:40px;color:#ecebe6;text-decoration:none;font-size:15px;font-weight:600;letter-spacing:.04em}
.brand .icon{width:22px;height:22px;flex:none}
.brand:hover{color:#d97757}
.brand:focus-visible,.site-header nav a:focus-visible,a:focus-visible{outline:2px solid #d97757;outline-offset:2px;border-radius:4px}
.site-header nav{margin-left:auto;display:flex;gap:2px}
.site-header nav a{display:inline-flex;align-items:center;min-height:40px;padding:0 10px;color:#a7a59e;text-decoration:none;font-size:14px;white-space:nowrap}
.site-header nav a:hover{color:#d97757;text-decoration:underline;text-underline-offset:4px}
.site-header nav a[aria-current=page]{color:#d97757;font-weight:600}
.sr{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}
.doc{max-width:760px;margin:0 auto;padding:1.5rem 1rem 3rem;display:flex;flex-direction:column;gap:28px}
h1{margin:0 0 10px;font-size:28px;line-height:1.3}
h2{margin:0 0 8px;font-size:18px}
p{margin:0 0 10px;font-size:15px;line-height:1.8;color:#c9c7c0}
.lead{font-size:16px;color:#ecebe6}
.muted{font-size:13px;color:#8f8d87}
a{color:#d97757}a:hover{color:#eb9474}
.tbl{overflow-x:auto;margin:8px 0 10px}
table{border-collapse:collapse;width:100%;font-size:14px;font-variant-numeric:tabular-nums;white-space:nowrap}
th{font-weight:600;color:#8f8d87;text-align:right;padding:7px 8px;border-bottom:1px solid #262930}
td{padding:8px;border-bottom:1px solid #1f2227;text-align:right;color:#c9c7c0}
th:first-child,td:first-child{text-align:left;padding-left:0}
td.win{color:#ecebe6;font-weight:600}
ul{margin:0;padding-left:1.2em;color:#c9c7c0;font-size:14px;line-height:1.8}
.site-footer{border-top:1px solid #262930}
.site-footer .foot{max-width:760px;margin:0 auto;padding:20px 1rem 40px}
.site-footer p{margin:0 0 6px;font-size:12px;color:#8f8d87;line-height:1.7}
.site-footer a{color:#a7a59e}
@media (max-width:480px){.hwrap{padding:4px 12px 0;gap:0;flex-wrap:wrap}.brand{font-size:14px;gap:6px;min-height:36px}
.site-header nav{margin-left:0;width:100%;justify-content:space-between}.site-header nav a{padding:0 4px}
table{font-size:12px}th,td{padding:6px 4px}h1{font-size:24px}}
"""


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
# 兩個比例都放：依螢幕推薦（手機直拿先 4:5，電腦或橫放先 16:9），「建議」那顆、正在看的那顆用橘底；右邊露出下一張；可全螢幕。
GUIDE_CSS = """.doc.wide{max-width:1040px}
.pick{display:flex;gap:10px;flex-wrap:wrap;margin:4px 0 16px}
.pick button{font:inherit;font-size:15px;min-height:44px;padding:0 16px;border-radius:10px;border:1px solid #3a3d44;background:transparent;color:#c9c7c0;cursor:pointer;display:inline-flex;align-items:center;gap:8px}
.pick button:hover{border-color:#d97757;color:#ecebe6}
.pick button:focus-visible,.ctl button:focus-visible,.strip:focus-visible{outline:2px solid #d97757;outline-offset:2px}
.pick button[aria-pressed=true]{background:#d97757;border-color:#d97757;color:#14161a;font-weight:600}
.pick .rec{font-size:12px;line-height:1.4;padding:0 6px;border-radius:4px;border:1px solid currentColor}
.deck[hidden]{display:none}
.strip{display:flex;gap:12px;overflow-x:auto;scroll-snap-type:x mandatory;scrollbar-width:none;padding-bottom:2px}
.strip::-webkit-scrollbar{display:none}
.strip img{flex:0 0 88%;width:88%;height:auto;scroll-snap-align:start;border-radius:10px;border:1px solid #262930;display:block;background:#1c1f24}
.deck[data-r="4x5"] .strip img{flex-basis:min(88%,440px);width:min(88%,440px)}
.ctl{display:flex;align-items:center;gap:8px;margin-top:10px}
.ctl button{font:inherit;font-size:15px;min-width:44px;min-height:44px;padding:0 12px;border-radius:8px;border:1px solid #3a3d44;background:transparent;color:#ecebe6;cursor:pointer}
.ctl button:hover{border-color:#d97757;color:#d97757}
.ctl .pos{font-variant-numeric:tabular-nums;color:#a7a59e;font-size:14px;margin-right:auto}
.deck:fullscreen{background:#000;display:flex;flex-direction:column;justify-content:center;padding:12px}
.deck:fullscreen .strip img,.deck[data-r="4x5"]:fullscreen .strip img{flex-basis:100%;width:100%;max-height:calc(100vh - 84px);object-fit:contain;border:0;background:#000}
"""

GUIDE_JS = r"""
(function(){
  const picks=[...document.querySelectorAll('.pick button')], decks=[...document.querySelectorAll('.deck')];
  const phone=matchMedia('(orientation: portrait) and (max-width: 820px)').matches;   // 手機直拿：先看 4:5
  const rec=phone?'4x5':'16x9';
  picks.forEach(b=>{ if(b.dataset.r===rec){ b.insertAdjacentHTML('beforeend','<small class="rec">建議</small>'); b.parentNode.prepend(b); } });
  const show=r=>{ picks.forEach(b=>b.setAttribute('aria-pressed',b.dataset.r===r)); decks.forEach(d=>d.hidden=d.dataset.r!==r); };
  picks.forEach(b=>b.addEventListener('click',()=>show(b.dataset.r)));
  show(rec);
  decks.forEach(d=>{
    const strip=d.querySelector('.strip'), imgs=[...strip.children], pos=d.querySelector('.pos');
    const cur=()=>{ let best=0,dist=1e9; imgs.forEach((im,i)=>{ const x=Math.abs(im.offsetLeft-strip.scrollLeft-strip.offsetLeft); if(x<dist){dist=x;best=i;} }); return best; };
    const go=i=>{ i=Math.max(0,Math.min(imgs.length-1,i)); strip.scrollTo({left:imgs[i].offsetLeft-strip.offsetLeft,behavior:'smooth'}); };
    const upd=()=>{ pos.textContent=(cur()+1)+' / '+imgs.length; };
    strip.addEventListener('scroll',()=>{ clearTimeout(strip._t); strip._t=setTimeout(upd,60); });
    d.querySelector('.prev').addEventListener('click',()=>go(cur()-1));
    d.querySelector('.next').addEventListener('click',()=>go(cur()+1));
    strip.addEventListener('keydown',e=>{ if(e.key==='ArrowRight'){go(cur()+1);e.preventDefault();} if(e.key==='ArrowLeft'){go(cur()-1);e.preventDefault();} });
    const fs=d.querySelector('.fs');
    if(!d.requestFullscreen){ fs.hidden=true; }
    // 16:9 全螢幕時要求手機轉成橫向（Screen Orientation API：Android Chrome 支援；iPhone Safari 不支援，失敗就照原樣）
    const lockLand=()=>{ if(d.dataset.r==='16x9' && screen.orientation && screen.orientation.lock) screen.orientation.lock('landscape').catch(()=>{}); };
    const unlock=()=>{ if(screen.orientation && screen.orientation.unlock) try{ screen.orientation.unlock(); }catch(e){} };
    fs.addEventListener('click',()=>{ const i=cur(); (document.fullscreenElement?document.exitFullscreen():d.requestFullscreen().then(lockLand)).then(()=>setTimeout(()=>go(i),200)); });
    // 兩組投影片都會收到 fullscreenchange：只處理自己的。之前 4:5 那組在 16:9 進全螢幕時誤以為「離開了」而解除橫向鎖定，
    // 手機轉一下又轉回來（2026-11-23 用 Android 手機實測發現）。所以記住「自己有沒有在全螢幕」，自己離開時才解除。
    document.addEventListener('fullscreenchange',()=>{
      const on=document.fullscreenElement===d;
      if(on){ d._fs=true; fs.textContent='離開全螢幕'; strip.focus(); }
      else if(d._fs){ d._fs=false; fs.textContent='全螢幕'; unlock(); }
    });
    upd();
  });
})();
"""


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
# 使用教學用。直式 4:5：電腦攤開兩頁、手機一次一頁；橫式 16:9：一次一頁。沒有 JS 時是一排可以左右滑的圖。
# 翻法：按左右半邊、拖著翻、方向鍵、‹ ›、「跳到」選單、目錄頁直接點；最後一頁再按就回到封面。
BOOK_NAMES = {"4x5": "書本（直式）", "16x9": "投影片（橫式）"}
GUIDE_ALTS = ["封面：股市晴雨表使用教學，雙宇和子琦在登機門迎接", "目錄", "今天的天氣：大字、原因、晴雨日曆", "磚塊和列表：30 個指標一頁看完",
              "走勢圖：選期間、看某一天、量一段", "比較①：挑指標", "比較②：看圖，由高到低", "分享・存圖：傳到 LINE 給家人",
              "走勢圖下面還有：河流圖、跌得多深、問子琦", "籌碼和風向：成交金額、三大法人、市場氣氛", "找路和設定：段落選單、深淺色、回測頁", "使用須知"]
BOOK_CSS = """.doc.wide{max-width:1240px}
.bk-pick{display:flex;gap:8px;flex-wrap:wrap;margin:4px 0 12px}
.bk-pick button{font:inherit;font-size:15px;min-height:44px;padding:0 16px;border-radius:10px;border:1px solid #3a3d44;background:transparent;color:#c9c7c0;cursor:pointer}
.bk-pick button:hover{border-color:#d97757;color:#ecebe6}
.bk-pick button[aria-pressed=true]{background:#d97757;border-color:#d97757;color:#14161a;font-weight:600}
.bk :is(button,select):focus-visible,.bk-stage:focus-visible{outline:2px solid #d97757;outline-offset:2px}
.bk-strip{display:flex;gap:12px;overflow-x:auto;scroll-snap-type:x mandatory}
.bk-strip img{flex:0 0 min(88%,440px);width:min(88%,440px);height:auto;scroll-snap-align:start;border-radius:10px}
.bk.on .bk-strip{display:none}
.bk-stage{position:relative;overflow-x:clip;padding:14px 0 22px;cursor:pointer;touch-action:pan-y pinch-zoom;user-select:none;-webkit-user-select:none;-webkit-tap-highlight-color:transparent}
.bk-book{position:relative;margin:0 auto;perspective:2400px;transition:transform .6s cubic-bezier(.45,.05,.3,1)}
.bk-pg,.bk-leaf{position:absolute;top:0;height:100%}
.bk-pg{background:#101214;box-shadow:0 14px 34px rgba(0,0,0,.38);overflow:hidden}
.bk-pg[hidden]{display:none}
.bk-stage img{display:block;width:100%;height:100%;pointer-events:none;-webkit-user-drag:none}
.bk-l{left:0;border-radius:10px 2px 2px 10px}.bk-r{right:0;border-radius:2px 10px 10px 2px}
.bk-l,.bk-r{width:50%}
.bk-one .bk-l{display:none}.bk-one .bk-r{width:100%;border-radius:4px 12px 12px 4px}
.bk-l::after,.bk-r::after,.bk-face::after{content:"";position:absolute;inset:0;pointer-events:none}
.bk-r::after,.bk-f::after{background:linear-gradient(90deg,rgba(0,0,0,.42),rgba(0,0,0,.08) 4%,transparent 9%)}
.bk-l::after,.bk-b::after{background:linear-gradient(270deg,rgba(0,0,0,.42),rgba(0,0,0,.08) 4%,transparent 9%)}
.bk-leaf{right:0;width:50%;transform-origin:left center;transform-style:preserve-3d;z-index:3;will-change:transform}
.bk-one .bk-leaf{width:100%}
.bk-leaf[hidden]{display:none}
.bk-face{position:absolute;inset:0;overflow:hidden;background:#101214;backface-visibility:hidden;-webkit-backface-visibility:hidden}
.bk-f{border-radius:2px 10px 10px 2px}.bk-b{transform:rotateY(180deg);border-radius:10px 2px 2px 10px}
.bk-face i{position:absolute;inset:0;background:linear-gradient(90deg,rgba(0,0,0,.55),rgba(255,255,255,.10) 55%,rgba(0,0,0,.35));opacity:var(--sh,0)}
.bk-under{position:absolute;inset:0;background:#000;opacity:var(--sh,0);pointer-events:none}
.bk-go{position:absolute;padding:0;border:0;background:transparent;border-radius:8px;cursor:pointer}
.bk-go:hover{background:rgba(217,119,87,.16)}
.bk-ctl{display:flex;align-items:center;justify-content:center;gap:8px;flex-wrap:wrap}
.bk-ctl[hidden]{display:none}
.bk-ctl button,.bk-ctl select{font:inherit;font-size:15px;min-width:44px;min-height:44px;padding:0 12px;border-radius:8px;border:1px solid #3a3d44;background:#14161a;color:#ecebe6;cursor:pointer}
.bk-ctl button:hover:not(:disabled),.bk-ctl select:hover{border-color:#d97757}
.bk-ctl button:disabled{opacity:.35;cursor:default}
.bk-ctl .pos{min-width:76px;text-align:center;font-variant-numeric:tabular-nums;color:#a7a59e;font-size:14px}
.bk-ctl select{max-width:190px}
.bk-tip{margin:8px 0 14px;text-align:center;font-size:13px;color:#a7a59e}
.bk.full{position:fixed;inset:0;z-index:200;background:#0c0d0f;display:flex;flex-direction:column;justify-content:center;padding:8px 8px max(8px,env(safe-area-inset-bottom))}
.bk.full .bk-pick,.bk.full .bk-tip{display:none}
.bk.full .bk-stage{padding:0 0 10px}
.bk.full .bk-ctl button,.bk.full .bk-ctl select{background:#1a1c20;color:#eee;border-color:#444}
html.bk-lock{overflow:hidden}
@media (max-width:640px){.bk-stage{margin:0 -8px}.bk-ctl{gap:5px;flex-wrap:nowrap}.bk-ctl button{padding:0 8px;white-space:nowrap}.bk-ctl select{max-width:112px;padding:0 6px}.bk-ctl .pos{min-width:48px;font-size:13px}}
@media (prefers-reduced-motion:reduce){.bk-book{transition:none}}
@media print{.bk-stage,.bk-ctl,.bk-pick,.bk-tip{display:none}}
"""

BOOK_JS = r"""
(function(){
  const bk=document.querySelector('.bk'); if(!bk) return;
  const $=q=>bk.querySelector(q), stage=$('.bk-stage'), book=$('.bk-book'), L=$('.bk-l'), R=$('.bk-r'), leaf=$('.bk-leaf'), F=$('.bk-f'), B=$('.bk-b');
  const picks=[...bk.querySelectorAll('.bk-pick button')], prev=$('.prev'), next=$('.next'), pos=$('.pos'), jump=$('select'), fs=$('.fs');
  const calm=matchMedia('(prefers-reduced-motion: reduce)');
  const decks={}; bk.querySelectorAll('.bk-strip').forEach(s=>decks[s.dataset.r]={imgs:[...s.querySelectorAll('img')].map(i=>({src:i.getAttribute('src'),alt:i.alt})), a:+s.dataset.a, toc:JSON.parse(s.dataset.toc||'null')});
  // c＝翻過了幾張紙。攤開兩頁：左邊是第 2c 頁、右邊是第 2c+1 頁；一次一頁：就是第 c+1 頁（c 從 0 算）
  let r=innerHeight<480&&decks['16x9']?'16x9':(decks['4x5']?'4x5':'16x9'), two=false, c=0, busy=false;
  const D=()=>decks[r], N=()=>D().imgs.length, last=()=>two?Math.floor(N()/2):N()-1;
  const left=k=>two?2*k-1:-1, right=k=>two?2*k:k, pageOf=k=>Math.min(N()-1,two?Math.max(0,2*k-1):k), at=p=>two?Math.ceil(p/2):p;
  function put(el,i,links){   // 把第 i 頁（從 0 算）放進一面；links＝目錄頁放上可以點的區塊
    el.querySelectorAll('.bk-go').forEach(b=>b.remove());
    const im=el.querySelector('img'), p=D().imgs[i];
    if(!p){ el.hidden=!el.classList.contains('bk-face'); im.removeAttribute('src'); im.alt=''; return; }
    el.hidden=false; if(im.getAttribute('src')!==p.src) im.src=p.src; im.alt=links?p.alt:'';
    const toc=D().toc;
    if(links&&toc&&toc.at===i+1) toc.rows.forEach(t=>{ const b=document.createElement('button'); b.type='button'; b.className='bk-go'; b.setAttribute('aria-label','翻到「'+t.name+'」，第 '+t.page+' 頁');
      b.style.cssText=`left:${t.x}%;top:${t.y}%;width:${t.w}%;height:${t.h}%`; b.dataset.p=t.page-1; el.append(b); });
  }
  const shift=k=>two?(k===0?-25:k===last()?25:0):0;   // 只有封面或封底時，把那一頁放到正中間
  function render(){
    put(L,left(c),true); put(R,right(c),true); leaf.hidden=true; stage.style.setProperty('--sh',0);
    book.style.transform=`translateX(${shift(c)}%)`;
    const a=left(c), b=right(c), shown=[a,b].filter(i=>i>=0&&i<N()).map(i=>i+1);
    pos.textContent=shown.join('–')+' / '+N(); prev.disabled=c===0;
    next.textContent=c===last()?'↺':'›'; next.setAttribute('aria-label',c===last()?'回到封面':'下一頁'); jump.value=pageOf(c);
    for(let k=c-2;k<=c+3;k++) [left(k),right(k)].forEach(i=>{ const p=D().imgs[i]; if(p&&!p.pre){ p.pre=new Image(); p.pre.src=p.src; } });   // 前後幾頁先載好，翻的時候才不會空白
  }
  let turn=null;   // 正在翻的那張紙：{to, dir, t}，t＝0 還沒翻、1 翻完
  function begin(to){
    const dir=to>c?1:-1, lo=dir>0?c:to, hi=dir>0?to:c;
    turn={to,dir,t:0};
    put(L,left(lo)); put(R,right(hi)); put(F,right(lo)); put(B,two?left(hi):-1); leaf.hidden=false; angle(0);
  }
  function angle(t){
    turn.t=t; const k=turn.dir>0?t:1-t;
    leaf.style.transform=`rotateY(${-k*(two?180:92)}deg)`;
    stage.style.setProperty('--sh',(two?Math.sin(Math.PI*k)*.5:k*.5).toFixed(3));
  }
  function settle(end){   // 從現在的角度翻到底（end=1）或放回去（end=0）
    busy=true; const from=turn.t, ms=Math.max(140,(two?760:460)*Math.abs(end-from)), t0=performance.now();
    if(end) book.style.transform=`translateX(${shift(turn.to)}%)`;
    const done=()=>{ if(end) c=turn.to; turn=null; busy=false; render(); };
    if(calm.matches){ done(); return; }
    requestAnimationFrame(function step(now){
      const x=Math.min(1,Math.max(0,(now-t0)/ms)), e=x<.5?2*x*x:1-Math.pow(-2*x+2,2)/2;
      angle(from+(end-from)*e); if(x<1) requestAnimationFrame(step); else done();
    });
  }
  function align(){   // 翻頁時，書如果沒有整本在畫面裡，順手捲到頁首下面，不用自己對位置
    if(bk.classList.contains('full')) return;
    const head=document.querySelector('.site-header'), top=head?head.offsetHeight:0, b=stage.getBoundingClientRect(), end=$('.bk-ctl').getBoundingClientRect().bottom;
    if(b.top<top-1||end>innerHeight) scrollBy({top:b.top-top,behavior:calm.matches?'auto':'smooth'});
  }
  function go(to){ to=Math.max(0,Math.min(last(),to)); if(busy||turn||to===c) return; align(); begin(to); settle(1); }
  const fwd=()=>go(c===last()?0:c+1), back=()=>go(c-1);
  function fit(){   // 書的大小：寬度和高度都塞得下；直式夠寬就攤開兩頁
    const p=turn||busy?null:pageOf(c), full=bk.classList.contains('full'), W=stage.clientWidth, a=D().a;
    const head=document.querySelector('.site-header'), H=innerHeight-(full?$('.bk-ctl').offsetHeight+26:(head?head.offsetHeight:0)+$('.bk-ctl').offsetHeight+56);
    const was=two; two=r==='4x5'&&W>=720;
    const h=Math.max(full?160:Math.min(420,W/a,innerHeight-24),Math.min(H,(two?W/2:W)/a)), w=Math.min(two?W/2:W,h*a);
    book.style.width=(two?2*w:w)+'px'; book.style.height=w/a+'px'; bk.classList.toggle('bk-one',!two);
    if(p!==null){ if(was!==two) c=at(p); render(); }
  }
  function show(v){ const p=pageOf(c); r=v; picks.forEach(b=>b.setAttribute('aria-pressed',b.dataset.r===v)); two=false; c=0; fit(); c=at(Math.min(p,N()-1)); render(); }
  picks.forEach(b=>b.addEventListener('click',()=>{ if(!busy&&!turn) show(b.dataset.r); }));
  prev.addEventListener('click',back); next.addEventListener('click',fwd);
  jump.addEventListener('change',()=>go(at(+jump.value)));
  // 拖著翻：手指或滑鼠左右拉，紙跟著走；放開時超過一點點就翻過去，不然放回來。放大（兩指縮放）看的時候不翻頁
  let d=null, dragged=false;
  const zoomed=()=>window.visualViewport&&visualViewport.scale>1.05;
  if(window.visualViewport) visualViewport.addEventListener('resize',()=>{ stage.style.touchAction=zoomed()?'auto':''; });
  stage.addEventListener('pointerdown',e=>{ dragged=false; if(e.button||!e.isPrimary||busy||turn||zoomed()) { d=null; return; } d={x:e.clientX,y:e.clientY,id:e.pointerId,time:e.timeStamp}; });
  stage.addEventListener('pointermove',e=>{
    if(!d||e.pointerId!==d.id) return; const dx=e.clientX-d.x;
    if(!turn){ if(Math.abs(dx)<8||Math.abs(dx)<Math.abs(e.clientY-d.y)) return; const to=c+(dx<0?1:-1); dragged=true; if(to<0||to>last()){ d=null; return; } begin(to); try{ stage.setPointerCapture(d.id); }catch(x){} }
    angle(Math.max(0,Math.min(1,-dx*turn.dir/(book.clientWidth*(two?.8:.9)))));
  });
  const drop=e=>{ if(!d||e.pointerId!==d.id) return; const o=d; d=null; if(turn&&!busy) settle(e.type==='pointerup'&&(turn.t>.25||(turn.t>.06&&e.timeStamp-o.time<260))?1:0); };
  stage.addEventListener('pointerup',drop); stage.addEventListener('pointercancel',drop);
  stage.addEventListener('click',e=>{
    if(dragged||zoomed()){ dragged=false; return; }
    const g=e.target.closest('.bk-go'); if(g){ go(at(+g.dataset.p)); return; }
    const b=stage.getBoundingClientRect(); if((e.clientX-b.left)/b.width<(two?.5:.3)&&c>0) back(); else fwd();
  });
  bk.addEventListener('keydown',e=>{ if(e.target===jump) return; if(e.key==='ArrowRight'){ fwd(); e.preventDefault(); } if(e.key==='ArrowLeft'){ back(); e.preventDefault(); } });
  // 全螢幕：iPhone 的 Safari 不支援真的全螢幕，就把書鋪滿整個畫面。橫式在 Android 順便轉成橫的
  function full(on){ bk.classList.toggle('full',on); document.documentElement.classList.toggle('bk-lock',on); fs.textContent=on?'離開':'全螢幕'; fs.setAttribute('aria-label',on?'離開全螢幕':'全螢幕'); fit();
    const o=screen.orientation; if(!on&&o&&o.unlock) try{ o.unlock(); }catch(e){} }
  const lock=()=>{ const o=screen.orientation; fit(); if(r==='16x9'&&o&&o.lock) o.lock('landscape').catch(()=>{}); };
  fs.addEventListener('click',()=>{ const on=!bk.classList.contains('full');
    full(on); if(on&&bk.requestFullscreen) bk.requestFullscreen().then(lock,()=>{}); if(!on&&document.fullscreenElement) document.exitFullscreen().catch(()=>{}); });
  document.addEventListener('fullscreenchange',()=>{ if(!document.fullscreenElement&&bk.classList.contains('full')) full(false); else fit(); });
  document.addEventListener('keydown',e=>{ if(e.key==='Escape'&&bk.classList.contains('full')) full(false); });
  let rt; addEventListener('resize',()=>{ clearTimeout(rt); rt=setTimeout(fit,120); });
  bk.classList.add('on'); stage.hidden=false; $('.bk-ctl').hidden=false; $('.bk-pick').hidden=false; $('.bk-tip').hidden=false; show(r);
})();
"""


def flip_book(folder, name, alts):
    """翻頁書的 HTML（使用教學）。圖和 toc.json 由 工具/publish_guide.py 放進 website/<folder>/<比例>/。"""
    sets = {r: v for r, v in deck_sets(folder).items() if v}
    order = [r for r in ("4x5", "16x9") if r in sets]
    alt = lambda r, i: alts[i] if len(alts) == len(sets[r]) else f"{name} 第 {i + 1} 頁"   # 換了投影片忘了改文字時，不讓每日更新停下來
    strips = ""
    for r in order:
        f = OUT.parent / folder / r / "toc.json"
        toc = html.escape(f.read_text(encoding="utf-8")) if f.exists() else ""
        strips += (f'<div class="bk-strip" data-r="{r}" data-a="{0.8 if r == "4x5" else 16 / 9:.5f}" data-toc="{toc}">'
                   + "".join(f'<img src="{folder}/{r}/{x.name}" alt="{html.escape(alt(r, i))}" loading="lazy">' for i, x in enumerate(sets[r])) + "</div>")
    picks = "".join(f'<button type="button" data-r="{r}" aria-pressed="false">{BOOK_NAMES[r]}</button>' for r in order)
    opts = "".join(f'<option value="{i}">{i + 1}　{html.escape(re.split("：", alt(order[0], i))[0])}</option>' for i in range(len(sets[order[0]])))
    return f"""<div class="bk">
    <div class="bk-pick" role="group" aria-label="選擇版本" hidden>{picks}</div>
    {strips}
    <div class="bk-stage" tabindex="0" role="group" aria-label="{name}翻頁書，用左右方向鍵翻頁" hidden><div class="bk-book">
      <div class="bk-pg bk-l"><img alt=""><span class="bk-under"></span></div><div class="bk-pg bk-r"><img alt=""><span class="bk-under"></span></div>
      <div class="bk-leaf" aria-hidden="true" hidden><div class="bk-face bk-f"><img alt=""><i></i></div><div class="bk-face bk-b"><img alt=""><i></i></div></div>
    </div></div>
    <div class="bk-ctl" hidden><button type="button" class="prev" aria-label="上一頁">‹</button><span class="pos" aria-live="polite"></span><button type="button" class="next" aria-label="下一頁">›</button><select aria-label="跳到哪一頁">{opts}</select><button type="button" class="fs">全螢幕</button></div>
    <p class="bk-tip" hidden>點左右兩邊或用手拖著翻，目錄裡的項目可以直接點。</p>
  </div>
  {deck_downloads(folder, name, BOOK_NAMES)}"""


def deck_pair(folder, name, alts=None, eager=2):
    """兩顆切換按鈕＋兩組投影片的 HTML。alts＝{比例: 每張的替代文字}，張數要和圖一樣，不一樣就停下來（換了投影片忘了改文字）。"""
    sets = deck_sets(folder)
    for r, v in sets.items():
        if v and alts and len(alts[r]) != len(v):
            raise SystemExit(f"{folder}/{r} 有 {len(v)} 張，替代文字有 {len(alts[r])} 句，要一樣（改 scripts/logbook_data.py 的 DECK_ALTS）")
    picks = "".join(f'<button type="button" data-r="{r}" aria-pressed="false">{DECK_LABEL[r][0]} · {len(v)} {DECK_LABEL[r][1]}</button>'
                    for r, v in sets.items() if v)
    alt = lambda r, i: alts[r][i - 1] if alts else f"{name} {DECK_LABEL[r][0]} 第 {i} {DECK_LABEL[r][1]}"
    decks = "".join(
        f'<div class="deck" data-r="{r}"><div class="strip" tabindex="0" aria-label="{name} {DECK_LABEL[r][0]}，左右滑動">'
        + "".join(f'<img src="{folder}/{r}/{f.name}" alt="{html.escape(alt(r, i))}" loading="{"eager" if i <= eager else "lazy"}">'
                  for i, f in enumerate(v, 1))
        + '</div><div class="ctl"><button type="button" class="prev" aria-label="上一張">‹</button>'
          f'<span class="pos" aria-live="polite">1 / {len(v)}</span>'
          '<button type="button" class="next" aria-label="下一張">›</button><button type="button" class="fs">全螢幕</button></div></div>'
        for r, v in sets.items() if v)
    dls = deck_downloads(folder, name, {r: v[0] for r, v in DECK_LABEL.items()})
    return f'<div class="pick" role="group" aria-label="選擇版本">{picks}</div>\n  {dls}\n  {decks}'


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
  {flip_book("guide", "使用教學", GUIDE_ALTS)}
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

LB_CSS = """.log{font-family:Consolas,"Cascadia Mono",monospace;font-size:12px;letter-spacing:.08em;color:#8f8d87}
.lb-head h1{margin-top:6px}
.lb-stack{list-style:none;padding:0;margin:16px 0 0;display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.lb-stack a{display:flex;flex-direction:column;gap:4px;padding:14px 16px;border:1px solid #3a3d44;border-radius:12px;text-decoration:none;color:#ecebe6;height:100%}
.lb-stack a:hover{border-color:#d97757}
.lb-stack b{font-size:17px}
.lb-stack span:last-child{font-size:13px;line-height:1.6;color:#a7a59e}
.quick{margin:14px 0 0;font-size:14px}
.quick a{display:inline-flex;align-items:center;min-height:44px}
section h2 .log{margin-right:6px}
.sub{font-size:14px;color:#a7a59e;margin:0 0 4px}
.mx-list{list-style:none;padding:0;margin:10px 0 0;display:grid;grid-template-columns:repeat(auto-fill,minmax(300px,1fr));gap:10px;align-items:start}
.mx-card{border:1px solid #2c2f36;border-radius:12px;background:#181a1f}
.mx-card:hover{border-color:#d97757}
.mx-card:target{border-color:#d97757;box-shadow:0 0 0 1px #d97757}
.mx-card summary{list-style:none;cursor:pointer;padding:12px 44px 12px 16px;position:relative;min-height:44px;border-radius:12px}
.mx-card summary::-webkit-details-marker{display:none}
/* 每張卡的主題小圖示（2026-12-07 Robert：「每張卡片旁邊都有對應的圖標，會比較美觀與好閱讀嗎」→ 嘗試看看）：
   和「依主題看」按鈕同一組圖，但只用淡灰、不用重點色（重點色留給選中的按鈕），大小和編號那行字差不多 */
.mx-ico{display:inline-flex;vertical-align:-3px;margin-right:7px;color:#a7a59e}
.mx-ico svg{width:16px;height:16px;stroke-width:2.4}
.mx-card summary::after{content:"+";position:absolute;right:16px;top:10px;font-size:22px;line-height:1.2;color:#a7a59e}
.mx-card[open] summary::after{content:"−"}
.mx-card summary:focus-visible{outline:2px solid #d97757;outline-offset:2px}
.mx-card h3{margin:4px 0 0;font-size:16px;line-height:1.45;font-weight:600;min-height:2.9em}
.mx-body{padding:0 16px 16px}
.mx-dl{margin:0;display:flex;flex-direction:column;gap:10px}
.mx-dl dt{font-size:12px;color:#8f8d87;margin-bottom:2px}
.mx-dl dd{margin:0;font-size:14px;line-height:1.75;color:#c9c7c0}
.mx-mine dt{color:#d97757}
.mx-quote{margin:12px 0 0;padding:10px 12px;border-left:3px solid #d97757;background:#1f2126;border-radius:0 8px 8px 0}
.mx-quote p{margin:0;font-size:14px;color:#ecebe6}
.mx-quote footer{margin-top:2px}
.mx-go{display:inline-flex;align-items:center;min-height:44px;margin-top:4px;font-size:14px}
.lb-ground{list-style:none;padding:0;margin:10px 0 0;display:grid;grid-template-columns:repeat(auto-fill,minmax(220px,1fr));gap:14px 20px}
.lb-ground li{border-top:1px solid #2c2f36;padding-top:10px}
.lb-ground h3{font-size:15px;margin:4px 0 4px}
.lb-ground p{font-size:13px;line-height:1.7;margin:0}
.lb-topics{position:sticky;top:56px;z-index:5;display:flex;flex-wrap:wrap;align-items:stretch;gap:8px;margin:18px 0 0;padding:10px 0;background:#14161a}
.lb-topics .log{flex-basis:100%;margin:0 0 2px}
/* 主題按鈕（2026-12-07 Robert：「參考 LSA 的做法，用向量圖重新繪製，深淺色切換，增加一些美觀」）：
   照 LSA 文章總覽的航線按鈕：線條跟著文字顏色、每個圖示只點一個重點色，深淺色自動換 */
.lb-topics button{display:inline-flex;align-items:center;gap:8px;min-height:44px;padding:6px 12px 6px 8px;border-radius:10px;border:1px solid #3a3d44;
  background:transparent;color:#ecebe6;font:inherit;font-size:14px;cursor:pointer;text-align:left;white-space:nowrap;transition:border-color .15s,background .15s}
.lb-topics button svg{width:26px;height:26px;flex:none;color:#c9c7c0}
.lb-topics button .n{min-width:22px;padding:1px 6px;border-radius:9px;background:#262930;color:#a7a59e;font-size:12px;text-align:center;font-variant-numeric:tabular-nums}
.lb-topics button:hover{background:#1f2126;border-color:#d97757}
.lb-topics button:hover b{color:#d97757}
.lb-topics button[aria-pressed=true]{border-color:#d97757;background:#1f2126;box-shadow:inset 0 0 0 1px #d97757}
.lb-topics button[aria-pressed=true] svg{color:#ecebe6}
.lb-topics button[aria-pressed=true] .n{background:#d97757;color:#14161a}
.lb-topics button b{font-weight:600}
.lb-topics button:focus-visible{outline:2px solid #d97757;outline-offset:2px}
@media (max-width:640px){.lb-topics{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none;margin-left:-4px;padding-left:4px;padding-right:4px}
  .lb-topics::-webkit-scrollbar{display:none}.lb-topics .log{display:none}.lb-topics button{flex:none}}
@media (max-width:640px){.lb-stack{grid-template-columns:1fr}}
"""

# 維修日誌「依主題看」（2026-12-06，Robert：「卡片越來越多，是不是也可以分類一下」）：點一個主題只留那類卡片，三個初衷裡沒有卡片的整段先藏起來
LB_TOPIC_JS = r"""
(function(){
  const nav=document.querySelector(".lb-topics"); if(!nav) return; nav.hidden=false;
  const pick=t=>{
    nav.querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.t===t)));
    document.querySelectorAll(".mx-list").forEach(ul=>{
      let n=0; ul.querySelectorAll(":scope>li").forEach(li=>{ const on=!t||li.dataset.t===t; li.hidden=!on; if(on) n++; });
      ul.closest("section").hidden=!n;
    });
  };
  nav.addEventListener("click",e=>{ const b=e.target.closest("button"); if(b) pick(b.dataset.t); });
  addEventListener("hashchange",()=>{ const c=document.getElementById(decodeURIComponent(location.hash.slice(1))); if(c&&c.closest("li[hidden]")){ pick(""); openTo(c); } });
})();
"""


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
        counts = "、".join(f"{DECK_LABEL[r][0]} · {len(v)} {DECK_LABEL[r][1]}" for r, v in sets.items() if v)
        quick = f'<p class="quick">字太多了嗎？<a href="#deck">看機長和座艙長的投影片版（{counts}）↓</a></p>'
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
  <h2 id="deck">投影片版</h2>
  <p class="sub">同一份維修日誌做成簡報：子琦廣播帶路，雙宇引用 Robert 改裝當天說的話。</p>
  {deck_pair("logbook", "維修日誌", {"16x9": LBD.DECK_ALTS, "4x5": LBD.DECK_ALTS45}, eager=0)}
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
{topics}
{sections}
<section aria-labelledby="ground">
  <h2 id="ground"><span class="log">GROUND CREW</span>看不見的地勤</h2>
  <p class="sub">讀者看不到這些，但每天準時更新，都靠它們。</p>
  <ul class="lb-ground">{ground}</ul>
</section>
{deck}
</div>"""
    page = doc_shell("維修日誌 · market_weather", body, w, built, nav_links, GUIDE_CSS + LB_CSS, GUIDE_JS + OPEN_HASH_JS + LB_TOPIC_JS)
    (OUT.parent / "logbook.html").write_text(themed(page, "logbook.html"), encoding="utf-8", newline="\n")


# 網址帶 #某個 <details> 的 id 時打開它（首頁 #i-<代號>、維修日誌 #mx-…）：「去看看」一點就落在那個功能上，不用自己找、自己點開
OPEN_HASH_JS = r"""
/* 網址帶 #代號 時打開那一塊；外面的組收起來也一起打開（2026-11-26：指標分組可以收合） */
function openTo(t){ for(let p=t;p;p=p.parentElement) if(p.tagName==='DETAILS') p.open=true; requestAnimationFrame(()=>t.scrollIntoView()); }
(function(){
  const closed=t=>{ for(let p=t;p;p=p.parentElement) if(p.tagName==='DETAILS'&&!p.open) return true; return false; };
  const open=()=>{ const id=decodeURIComponent(location.hash.slice(1)), t=id&&document.getElementById(id);
    if(t&&closed(t)) openTo(t); };
  open(); addEventListener('hashchange',open);
})();
"""

# ---------- 首頁：磚塊總覽＋分組收合（2026-11-26，Robert 11/24 選 A＋C）----------
GROUP_OPEN = {"list": True, "us": True, "wind": False, "other": False}   # 第一次來時哪幾組展開（之後記在瀏覽器）
GROUP_JS = r"""
/* 指標分組收合：記住每一組上次是開還是關（localStorage「mw_groups」，只存在這台裝置的瀏覽器） */
(function(){
  let st={}; try{ st=JSON.parse(localStorage.getItem('mw_groups'))||{}; }catch(e){}
  document.querySelectorAll('details.grp').forEach(d=>{
    if(typeof st[d.id]==='boolean') d.open=st[d.id];
    d.addEventListener('toggle',()=>{ st[d.id]=d.open; try{ localStorage.setItem('mw_groups',JSON.stringify(st)); }catch(e){} });
  });
  /* 點磚塊或組名：打開那一組、那一行，捲過去 */
  document.querySelectorAll('.overview a[href^="#"]').forEach(a=>a.addEventListener('click',e=>{
    const id=a.getAttribute('href').slice(1), t=document.getElementById(id); if(!t) return;
    e.preventDefault(); history.replaceState(null,'','#'+id); openTo(t);
  }));
})();
"""


def tint(hex_color, alpha):
    """'#ef6a5f', 0.3 → color-mix(…30%…)：磚塊底色（深淺主題都疊在底色上）。
    2026-11-27 從 rgba 改成 color-mix：色碼會被 themed() 換成 --c-up／--c-down，漲跌顏色切換時才會跟著換。"""
    return f"color-mix(in srgb,{hex_color} {alpha * 100:.0f}%,transparent)"


def tile(code, name, kind, s, stale):
    """一塊磚：名稱、今天漲跌、最新數字。漲跌類（price）顏色深淺＝漲跌幅（4% 以上最深）；點數類不上紅綠。"""
    chg, _ = fmt_change(code, kind, s)
    if kind == "price" and len(s) >= 2:
        c = day_pct(code, s)
        bg = tint(UP if c > 0 else DN, 0.10 + 0.45 * min(abs(c) / 4, 1)) if c else "#1f2126"
    else:
        bg = "#1f2126"
    st = f'<small class="stale">停在 {md(s[-1][0])}</small>' if stale else ""
    return (f'<a class="tile" href="#i-{code}" style="background:{bg}"><span class="tn">{name}{flags(code)}</span>'
            f'<b class="tc">{chg}</b><span class="tv">{fmt_value(code, s[-1][1])}</span>{st}</a>')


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
}
THEME_CSS = (":root{color-scheme:dark;" + "".join(f"--c-{n}:{d};" for d, (n, _) in PALETTE.items()) + "}"
             ':root[data-theme="light"]{color-scheme:light;' + "".join(f"--c-{n}:{l};" for _, (n, l) in PALETTE.items()) + "}"
             # 列印／存成 PDF（2026-11-30，每天寄信的附件）：一律用淺色印在白紙上，磚塊底色照印；按鈕類不印
             '@media print{:root,:root[data-theme="light"]{color-scheme:light;' + "".join(f"--c-{n}:{l};" for _, (n, l) in PALETTE.items()) + "}"
             "*{-webkit-print-color-adjust:exact;print-color-adjust:exact}"
             ".to-top,.xp,.theme-toggle,.updn,.scroll-line,.scroll-plane{display:none!important}}"
             ".theme-toggle{font:inherit;font-size:13px;color:var(--c-muted);background:transparent;border:1px solid var(--c-rule3);"
             "border-radius:6px;padding:0 10px;min-height:32px;margin-left:8px;cursor:pointer;white-space:nowrap;flex:none}"
             # 漲跌顏色切換（2026-11-27 Robert）：CSS 本身是紅漲綠跌（台灣），data-updn="us" 時綠漲紅跌（美國）；
             # 2026-12-01 起頁首腳本預設加上 data-updn="us"（見 THEME_HEAD），選「台股」才紅漲綠跌；晴雨日曆配色不變
             ':root[data-updn="us"]{--c-up:#3fb27f;--c-down:#ef6a5f}'
             ':root[data-theme="light"][data-updn="us"]{--c-up:#18794e;--c-down:#c5302a}'
             ".theme-toggle:hover{color:var(--c-accent);border-color:var(--c-accent)}"
             # 回到頂端（2026-11-27 Robert：長的頁面手機、電腦都要有，看得到但不打擾）：右下角小圓鈕，捲超過約 1.5 個螢幕才出現
             ".to-top{position:fixed;right:16px;bottom:calc(16px + env(safe-area-inset-bottom,0px));z-index:40;width:44px;height:44px;border-radius:50%;"
             "border:1px solid var(--c-rule3);background:color-mix(in srgb,var(--c-surface) 88%,transparent);color:var(--c-muted);cursor:pointer;"
             "display:flex;align-items:center;justify-content:center;opacity:0;visibility:hidden;transform:translateY(8px);"
             "transition:opacity .2s,transform .2s,visibility .2s;box-shadow:0 2px 10px rgba(0,0,0,.25)}"
             ".to-top.show{opacity:.85;visibility:visible;transform:none}"
             ".to-top:hover{opacity:1;color:var(--c-accent);border-color:var(--c-accent)}"
             ".to-top:focus-visible{opacity:1;outline:2px solid var(--c-accent);outline-offset:2px}"
             ".to-top svg{width:18px;height:18px}"
             "@media (min-width:900px){.to-top{right:24px;bottom:24px}}"
             "@media (prefers-reduced-motion:reduce){.to-top{transition:none}}"
             "body:has(:fullscreen) .to-top{display:none}"
             # 捲動位置小飛機（2026-11-29 Robert：照 LSA 頂端小飛機）：頁首底線上一條橘色進度線，飛機停在最前端；
             # 剛打開在最左邊，捲到底抵達最右邊。只是裝飾：不能點、報讀軟體跳過，也不擋到下面的東西
             # 2026-11-29 Robert：「從左邊到右邊會有點被切掉」→ 兩端各留 6px，飛機不貼螢幕邊；z-index 讓飛機疊在段落選單上面（選單淡入後原本蓋住下半身）
             ".scroll-line{position:absolute;left:0;bottom:-1px;height:2px;width:calc(15px + var(--sp,0) * (100% - 30px));background:var(--c-accent);z-index:3;"
             "pointer-events:none}"   # 線的長度＝到飛機中間為止，捲到底也不會穿過機頭
             ".scroll-plane{position:absolute;bottom:-9px;left:calc(6px + var(--sp,0) * (100% - 30px));width:18px;height:18px;z-index:3;"
             "color:var(--c-ink);pointer-events:none}"
             ':root[data-theme="light"] .scroll-plane{filter:drop-shadow(0 1px 1.5px rgba(0,0,0,.35))}'
             # 段落下拉選單（2026-11-29 Robert：「希望還能夠有下拉選單可以快速定位，參考 LSA 專案做法」）：
             # 疊在頁首下緣，捲過第一個段落才淡入；「目前段落 ▾」點開列出全部，右邊「3 / 9」。頁首已經有一排導覽，所以只做下拉、不做一排式
             ".toc-bar{position:absolute;top:100%;left:0;right:0;background:var(--c-bg);border-bottom:1px solid var(--c-rule);"
             "opacity:0;visibility:hidden;transform:translateY(-4px);transition:opacity .2s,transform .2s,visibility 0s linear .2s}"
             ".toc-bar.show{opacity:1;visibility:visible;transform:none;transition:opacity .2s,transform .2s}"
             ".toc-bar .tw{max-width:1180px;margin:0 auto;padding:2px 1rem;display:flex;align-items:center;justify-content:space-between;gap:12px}"
             ".toc-menu{position:relative;min-width:0;flex:1 1 auto}"
             ".toc-toggle{font:inherit;font-size:14px;color:var(--c-muted);background:none;border:0;cursor:pointer;display:flex;align-items:center;"
             "max-width:100%;min-height:36px;padding:0 6px 0 0;text-align:left}"
             ".toc-toggle:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px;border-radius:3px}"
             ".toc-here{white-space:nowrap;overflow:hidden;text-overflow:ellipsis;color:var(--c-ink)}"
             ".toc-toggle:hover .toc-here{color:var(--c-accent)}"
             ".toc-caret{color:var(--c-accent);margin-left:6px}"
             ".toc-count{flex:none;white-space:nowrap;color:var(--c-muted);font-size:12px}"
             ".toc-list{position:absolute;top:100%;left:0;z-index:25;min-width:14rem;max-width:min(22rem,calc(100vw - 32px));max-height:60vh;overflow-y:auto;"
             "margin:4px 0 0;padding:6px 0;list-style:none;background:var(--c-surface);border:1px solid var(--c-rule);border-left:3px solid var(--c-accent);"
             "border-radius:4px;box-shadow:0 10px 28px rgba(0,0,0,.4);font-size:15px}"
             ".toc-list[hidden]{display:none}"
             ".toc-list a{display:flex;align-items:center;min-height:40px;padding:0 16px;color:var(--c-ink);text-decoration:none}"
             ".toc-list a:hover,.toc-list a:focus-visible{color:var(--c-accent);background:var(--c-bg)}"
             ".toc-list a[aria-current]{color:var(--c-accent);font-weight:700}"
             ".toc-list .n{color:var(--c-muted);font-size:12px;margin-right:10px;font-variant-numeric:tabular-nums}"
             ':root[data-theme="light"] .toc-list{box-shadow:0 10px 24px rgba(0,0,0,.12)}'
             "main h2[id],aside h2[id],details.grp[id]{scroll-margin-top:var(--toc-offset,0px)}"
             # 存圖（2026-11-27）：走勢圖右下角，平常淡淡的，滑過或點開才明顯
             ".xp{display:block;text-align:right;margin:4px 0 0;font-size:12px}"
             ".ask{margin:6px 0 0}.ask summary{list-style:none;display:inline-flex;align-items:center;gap:6px;min-height:32px;padding:0 12px 0 4px;border-radius:16px;border:1px solid var(--c-rule3);color:var(--c-ink);font-size:13px;cursor:pointer}"
             ".ask summary::-webkit-details-marker{display:none}.ask summary:hover,.ask[open] summary{border-color:var(--c-accent);color:var(--c-accent)}"
             ".ask summary:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px}.ask summary img{width:24px;height:24px;border-radius:50%}"
             ".ask-row{display:flex;gap:10px;align-items:flex-start;margin:10px 0 0}.ask-row img{width:36px;height:36px;border-radius:50%;flex:none;object-fit:cover}"
             ".ask-row p{margin:0;background:var(--c-surface);border:1px solid var(--c-rule3);border-radius:4px 12px 12px 12px;padding:8px 12px;line-height:1.7;font-size:14px;color:var(--c-ink)}"
             ".ask-row b{display:block;font-size:12px;color:var(--c-muted);font-weight:600;margin-bottom:2px}.ask-note{margin:6px 0 0 46px;font-size:12px;color:var(--c-muted)}"
             ".xp summary{list-style:none;display:inline-flex;align-items:center;gap:4px;min-height:30px;padding:0 10px;border-radius:15px;"
             "border:1px solid transparent;color:var(--c-muted);opacity:.6;cursor:pointer;user-select:none}"
             ".xp summary::-webkit-details-marker{display:none}.xp summary svg{width:14px;height:14px}"
             ".xp summary:hover,.xp[open] summary{opacity:1;color:var(--c-accent);border-color:var(--c-rule3)}"
             ".xp summary:focus-visible{opacity:1;outline:2px solid var(--c-accent);outline-offset:2px}"
             ".xp-menu{display:flex;flex-wrap:wrap;justify-content:flex-end;gap:6px;margin-top:4px}"
             ".xp-menu button{font:inherit;min-height:32px;padding:0 12px;border-radius:16px;border:1px solid var(--c-rule3);background:transparent;color:var(--c-ink);cursor:pointer}"
             ".xp-menu button:hover{border-color:var(--c-accent);color:var(--c-accent)}"
             ".xp-menu button:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px}"
             ".xp-menu button[hidden]{display:none}"
             ".xp-msg{display:block;margin-top:4px;color:var(--c-muted)}.xp-msg:empty{display:none}"
             "#xp-print{display:none}"
             "@media print{html.print1 body>*:not(#xp-print){display:none!important}"
             "html.print1 #xp-print{display:block}html.print1 #xp-print img{display:block;width:auto;height:auto;max-width:100%;max-height:96vh;margin:0 auto;break-inside:avoid}"
             "html.print1,html.print1 body{background:#fff!important;margin:0}}"
             ".dls{margin:10px 0 4px;font-size:14px;color:var(--c-muted)}"
             ".dls a{display:inline-flex;align-items:center;min-height:34px;padding:0 12px;margin:4px 6px 4px 0;border:1px solid var(--c-rule3);"
             "border-radius:6px;color:var(--c-ink);text-decoration:none}.dls a:hover{border-color:var(--c-accent);color:var(--c-accent)}"
             ".dls a:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px}"
             # 漲跌顏色兩段式（台股｜美股）：選中的那段橘底；色點用變數，切換時自己變色
             ".updn{display:flex;align-items:center;gap:0;margin-left:8px;flex:none;font-size:13px}"
             ".updn button{font:inherit;display:flex;align-items:center;gap:6px;color:var(--c-muted);background:transparent;"
             "border:1px solid var(--c-rule3);padding:0 10px;min-height:32px;cursor:pointer;white-space:nowrap}"
             ".updn button:first-child{border-radius:6px 0 0 6px}.updn button:nth-child(2){border-radius:0 6px 6px 0;border-left:0}"
             ".updn button[aria-pressed=true]{background:var(--c-accent);border-color:var(--c-accent);color:var(--c-bg);font-weight:700}"
             ".updn button:hover{color:var(--c-accent)}.updn button[aria-pressed=true]:hover{color:var(--c-bg)}"
             ".updn button:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px}"
             ".updn .flag{width:20px;height:14px;border-radius:2px;flex:none}"
             # 指標名稱旁的小國旗（2026-12-01）：小小的、不搶名稱；兩面（匯率）之間留一點縫
             ".mfs{display:inline-flex;gap:2px;margin-left:5px;vertical-align:-1px;line-height:0}.mf{display:inline-flex}"
             # 磚塊：國旗固定在右下角，名稱長的磚塊不會被擠成兩行、高度一致
             ".tile{position:relative}.tile .mfs{position:absolute;right:10px;bottom:10px;margin:0}"
             # 列表：名稱和國旗同一行，副標在下面
             ".name .nm{display:block}"
             ".mf svg{width:14px;height:10px;border-radius:1.5px;box-shadow:0 0 0 .5px rgba(0,0,0,.25)}"
             # 旁邊只放兩個三角形：▲ 是漲的顏色、▼ 是跌的顏色（2026-11-27 Robert：不要字和圓點，三角形方向＋顏色就夠）
             ".updn-key{margin-left:10px;white-space:nowrap;font-size:14px;letter-spacing:2px}"
             ".updn-key .k-up{color:var(--c-up)}.updn-key .k-dn{color:var(--c-down)}"
             "@media (max-width:900px){.updn-key{display:none}}"
             # 手機：只留國旗（字縮成 0 但還在，螢幕報讀和 title 照樣讀得到），才塞得進第一行
             "@media (max-width:480px){.updn{order:2;margin-left:6px}.updn button{min-height:30px;padding:0 8px;gap:0;font-size:0}}"
             ".theme-toggle:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px}"
             "@media (max-width:480px){.theme-toggle{order:2;margin-left:auto;min-height:30px}.site-header nav{order:3}}"
             # 分享網站（2026-12-04）：和「切換淺色」同一種外框；手機只留圖示
             ".share-site{font:inherit;font-size:13px;display:inline-flex;align-items:center;gap:5px;color:var(--c-muted);background:transparent;"
             "border:1px solid var(--c-rule3);border-radius:6px;padding:0 10px;min-height:32px;margin-left:8px;cursor:pointer;white-space:nowrap;flex:none}"
             ".share-site svg{width:15px;height:15px}"
             ".share-site:hover{color:var(--c-accent);border-color:var(--c-accent)}"
             ".share-site:focus-visible{outline:2px solid var(--c-accent);outline-offset:2px}"
             ".share-msg{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);z-index:50;max-width:calc(100vw - 32px);padding:10px 16px;"
             "border-radius:8px;background:var(--c-ink);color:var(--c-bg);font-size:14px;box-shadow:0 6px 20px rgba(0,0,0,.3)}"
             ".share-msg[hidden]{display:none}"
             "@media print{.share-site,.share-msg{display:none!important}}"
             "@media (max-width:480px){.share-site{order:2;min-height:30px;padding:0 8px;margin-left:6px}.share-site span{display:none}}")
THEME_HEAD = ("<script>/* 畫面出現前套用上次選的主題和漲跌顏色，避免閃一下 */try{if(localStorage.getItem('theme')==='light')"
              "document.documentElement.setAttribute('data-theme','light');"
              # 2026-12-01 Robert：預設改成綠漲紅跌（美股）——「紅色代表危險」比較直觀；只有選過「台股」的人才是紅漲綠跌。
              # 記憶換新名字 updn2：舊的 updn 裡可能存著以前點過的 tw，不換的話這些人看不到新預設
              "if(localStorage.getItem('updn2')!=='tw')document.documentElement.setAttribute('data-updn','us');}catch(e){"
              "document.documentElement.setAttribute('data-updn','us');}</script>")
THEME_JS = """<script>
(function(){
  const root=document.documentElement, b=document.querySelector('.theme-toggle'); if(!b) return;
  const paint=()=>{ const dark=root.getAttribute('data-theme')!=='light'; b.textContent=dark?'切換淺色':'切換深色'; b.setAttribute('aria-pressed',String(!dark)); };
  b.addEventListener('click',()=>{ const next=root.getAttribute('data-theme')==='light'?'dark':'light'; root.setAttribute('data-theme',next);
    try{ localStorage.setItem('theme',next); }catch(e){} paint(); });
  paint();
  // 回到頂端：捲超過約 1.5 個螢幕才出現（2026-11-27）
  const top=document.querySelector('.to-top');
  if(top){ const tick=()=>top.classList.toggle('show', scrollY > innerHeight*1.5);
    addEventListener('scroll',tick,{passive:true}); tick();
    top.addEventListener('click',()=>{ scrollTo({top:0,behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'auto':'smooth'}); }); }
  // 捲動位置小飛機（2026-11-29）：0＝最上面、1＝最下面；展開、收合讓頁面變長變短時也重算
  const hd=document.querySelector('.site-header');
  if(hd && hd.querySelector('.scroll-plane')){
    const upd=()=>{ const max=document.documentElement.scrollHeight-innerHeight;   // 只算一個數字，每次捲動直接算就好
      hd.style.setProperty('--sp', max>0 ? Math.min(1,Math.max(0,scrollY/max)).toFixed(4) : '0'); };
    addEventListener('scroll',upd,{passive:true}); addEventListener('resize',upd);
    if(window.ResizeObserver) new ResizeObserver(upd).observe(document.body);
    upd(); }
  // 段落下拉選單（2026-11-29，照 LSA 的位置條）：頁首、頁尾以外的 h2 當段落，少於 3 段的頁面不放
  const heads=[...document.querySelectorAll('h2')].filter(h=>!h.closest('header,footer,[hidden]')&&h.textContent.trim());
  if(hd && heads.length>=3){
    heads.forEach((h,i)=>{ if(!h.id) h.id='sec-'+(i+1); });
    // 段落名：拿掉組標題旁的「4 個」小字；維修日誌「初衷 01」和標題中間補一個空格
    const label=h=>[...h.childNodes].filter(n=>!(n.nodeType===1&&n.tagName==='SMALL')).map(n=>n.textContent.trim()).filter(Boolean).join(' ');
    const bar=document.createElement('div'); bar.className='toc-bar'; bar.setAttribute('aria-label','這一頁的段落');
    bar.innerHTML='<div class="tw"><div class="toc-menu"><button type="button" class="toc-toggle" aria-expanded="false" title="跳到其他段落">'
      +'<span class="toc-here"></span><span class="toc-caret" aria-hidden="true">▾</span></button><ol class="toc-list" hidden></ol></div>'
      +'<span class="toc-count"></span></div>';
    hd.appendChild(bar);
    const btn=bar.querySelector('.toc-toggle'), list=bar.querySelector('.toc-list'), here=bar.querySelector('.toc-here'), count=bar.querySelector('.toc-count');
    heads.forEach((h,i)=>{ const li=document.createElement('li'), a=document.createElement('a'), n=document.createElement('span');
      a.href='#'+h.id; n.className='n'; n.textContent=(i<9?'0':'')+(i+1); a.append(n,label(h)); li.append(a); list.append(li); });
    const links=[...list.querySelectorAll('a')];
    const set=open=>{ list.hidden=!open; btn.setAttribute('aria-expanded',String(open)); };
    btn.addEventListener('click',e=>{ e.stopPropagation(); set(list.hidden); });
    document.addEventListener('click',e=>{ if(!bar.contains(e.target)) set(false); });
    bar.addEventListener('keydown',e=>{ if(e.key==='Escape'&&!list.hidden){ set(false); btn.focus(); } });
    // 點清單：收起的組先打開再過去（首頁的 openTo 會處理；其他頁就是一般錨點）
    list.addEventListener('click',e=>{ const a=e.target.closest('a'); if(!a) return; set(false);
      const t=document.getElementById(a.hash.slice(1)); if(!t) return; e.preventDefault();
      for(let p=t.parentElement;p;p=p.parentElement) if(p.tagName==='DETAILS') p.open=true;
      history.replaceState(null,'',a.hash); t.scrollIntoView(); setTimeout(upd2,60); });
    const upd2=()=>{ const hb=hd.getBoundingClientRect().bottom;   // 選單疊在頁首外面（top:100%），頁首的底不含選單
      document.documentElement.style.setProperty('--toc-offset',Math.round(bar.offsetHeight+8)+'px');
      const show=heads[0].getBoundingClientRect().top<hb+4; bar.classList.toggle('show',show); if(!show) set(false);
      // 已經捲過判斷線的標題裡，挑最靠近判斷線的那個（電腦版左右兩欄並排，照頁面順序挑會挑錯欄）
      let cur=-1, best=-Infinity; const line=hb+bar.offsetHeight+48;
      heads.forEach((h,i)=>{ const t=h.getBoundingClientRect().top; if(t<line && t>best){ best=t; cur=i; } });
      const max=document.documentElement.scrollHeight-innerHeight; if(max>0&&scrollY>=max-2) cur=heads.length-1;   // 捲到底：最後一段太短也算到
      here.textContent=cur<0?'開頭':label(heads[cur]); count.textContent=Math.max(cur+1,0)+' / '+heads.length;
      links.forEach((a,i)=>{ if(i===cur) a.setAttribute('aria-current','location'); else a.removeAttribute('aria-current'); }); };
    addEventListener('scroll',upd2,{passive:true}); addEventListener('resize',upd2); addEventListener('hashchange',()=>setTimeout(upd2,60));
    upd2(); }
  // 漲跌顏色：台股（紅漲綠跌）｜美股（綠漲紅跌）兩段式，旁邊用色點標出現在的對應（2026-11-27 Robert 改成國旗兩段式）
  const g=document.querySelector('.updn'); if(!g) return;
  const paintU=()=>{ const us=root.getAttribute('data-updn')==='us';
    g.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String((b.dataset.v==='us')===us)));
  };
  g.querySelectorAll('button').forEach(b=>b.addEventListener('click',()=>{ const us=b.dataset.v==='us';
    if(us) root.setAttribute('data-updn','us'); else root.removeAttribute('data-updn');
    try{ localStorage.setItem('updn2',us?'us':'tw'); }catch(e){} paintU(); }));
  paintU();
})();
</script>"""


# 分頁小圖示：深底白色雨雲（2026-11-27 Robert）。本機預覽台用橘底，兩個分頁一眼分得出來。
# 寫成 data URI，色碼用 %23 而不是 #，才不會被上面的 PALETTE 換成 CSS 變數
FAVICON = ('<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=\'http://www.w3.org/2000/svg\' viewBox=\'0 0 72 72\'%3E'
           '%3Crect width=\'72\' height=\'72\' rx=\'16\' fill=\'%2322262e\'/%3E'
           '%3Cg fill=\'none\' stroke=\'%23fff\' stroke-width=\'6\' stroke-linecap=\'round\' stroke-linejoin=\'round\'%3E'
           '%3Cpath d=\'M20 40h32a10 10 0 0 0 0-20 14 14 0 0 0-26-4 10 10 0 0 0-6 24z\'/%3E'
           '%3Cline x1=\'26\' y1=\'50\' x2=\'22\' y2=\'60\' stroke=\'%236b9bf0\'/%3E%3Cline x1=\'38\' y1=\'50\' x2=\'34\' y2=\'60\' stroke=\'%236b9bf0\'/%3E'
           '%3Cline x1=\'50\' y1=\'50\' x2=\'46\' y2=\'60\' stroke=\'%236b9bf0\'/%3E%3C/g%3E%3C/svg%3E">')


# 分享網站（2026-12-04 Robert：「直接快速分享給其他應用程式或 LINE」）：手機叫出系統分享選單（iPhone、Android 各自的樣子），
# 電腦不支援的就複製網址。分享出去的是線上網址，不是本機檔案
SHARE_BTN = ('<button type="button" class="share-site" title="分享這一頁" aria-label="分享這一頁">'
             '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
             '<path d="M12 15V3"/><path d="M7 8l5-5 5 5"/><path d="M5 12v7a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-7"/></svg><span>分享</span></button>')
SHARE_JS = """<script>
(function(){
  const b=document.querySelector('.share-site'), msg=document.querySelector('.share-msg'); if(!b) return;
  const say=t=>{ msg.textContent=t; msg.hidden=false; clearTimeout(say.t); say.t=setTimeout(()=>{ msg.hidden=true; },3500); };
  b.addEventListener('click',()=>{
    const f=location.pathname.split('/').pop(), url='https://robert3h.github.io/market_weather/'+(f==='index.html'?'':f);
    const d=document.querySelector('meta[property="og:description"]'), title=document.title;
    if(navigator.share){ navigator.share({title, text: d ? d.content : title, url}).catch(()=>{}); return; }
    (navigator.clipboard?navigator.clipboard.writeText(url):Promise.reject()).then(()=>say('已複製網址，可以貼到 LINE'),()=>say(url));
  });
})();
</script>"""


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
    page = re.sub(r'(<nav aria-label="(?:網站導覽|跳到這一頁的區塊)">.*?</nav>)', r'\1\n    <button type="button" class="theme-toggle" aria-pressed="false">切換淺色</button><div class="updn" role="group" aria-label="漲跌顏色"><button type="button" data-v="tw" aria-pressed="true" title="紅漲綠跌（台灣習慣）"><svg class="flag" viewBox="0 0 30 20" aria-hidden="true"><rect width="30" height="20" fill="#e8112d"/><rect width="15" height="10" fill="#0a2a8c"/><polygon points="7.50,1.40 8.06,2.92 9.30,1.88 9.02,3.48 10.62,3.20 9.58,4.44 11.10,5.00 9.58,5.56 10.62,6.80 9.02,6.52 9.30,8.12 8.06,7.08 7.50,8.60 6.94,7.08 5.70,8.12 5.98,6.52 4.38,6.80 5.42,5.56 3.90,5.00 5.42,4.44 4.38,3.20 5.98,3.48 5.70,1.88 6.94,2.92" fill="#fff"/><circle cx="7.5" cy="5" r="2.05" fill="#0a2a8c"/><circle cx="7.5" cy="5" r="1.75" fill="#fff"/></svg>台股</button><button type="button" data-v="us" aria-pressed="false" title="綠漲紅跌（美國習慣）"><svg class="flag" viewBox="0 0 30 20" aria-hidden="true"><rect width="30" height="20" fill="#fff"/><rect y="0.000" width="30" height="1.538" fill="#b31942"/><rect y="3.077" width="30" height="1.538" fill="#b31942"/><rect y="6.154" width="30" height="1.538" fill="#b31942"/><rect y="9.231" width="30" height="1.538" fill="#b31942"/><rect y="12.308" width="30" height="1.538" fill="#b31942"/><rect y="15.385" width="30" height="1.538" fill="#b31942"/><rect y="18.462" width="30" height="1.538" fill="#b31942"/><rect width="12" height="10.769" fill="#0a3161"/><circle cx="1.4" cy="1.30" r=".45" fill="#fff"/><circle cx="3.8" cy="1.30" r=".45" fill="#fff"/><circle cx="6.2" cy="1.30" r=".45" fill="#fff"/><circle cx="8.6" cy="1.30" r=".45" fill="#fff"/><circle cx="11.0" cy="1.30" r=".45" fill="#fff"/><circle cx="2.6" cy="3.05" r=".45" fill="#fff"/><circle cx="5.0" cy="3.05" r=".45" fill="#fff"/><circle cx="7.4" cy="3.05" r=".45" fill="#fff"/><circle cx="9.8" cy="3.05" r=".45" fill="#fff"/><circle cx="1.4" cy="4.80" r=".45" fill="#fff"/><circle cx="3.8" cy="4.80" r=".45" fill="#fff"/><circle cx="6.2" cy="4.80" r=".45" fill="#fff"/><circle cx="8.6" cy="4.80" r=".45" fill="#fff"/><circle cx="11.0" cy="4.80" r=".45" fill="#fff"/><circle cx="2.6" cy="6.55" r=".45" fill="#fff"/><circle cx="5.0" cy="6.55" r=".45" fill="#fff"/><circle cx="7.4" cy="6.55" r=".45" fill="#fff"/><circle cx="9.8" cy="6.55" r=".45" fill="#fff"/><circle cx="1.4" cy="8.30" r=".45" fill="#fff"/><circle cx="3.8" cy="8.30" r=".45" fill="#fff"/><circle cx="6.2" cy="8.30" r=".45" fill="#fff"/><circle cx="8.6" cy="8.30" r=".45" fill="#fff"/><circle cx="11.0" cy="8.30" r=".45" fill="#fff"/><circle cx="2.6" cy="10.05" r=".45" fill="#fff"/><circle cx="5.0" cy="10.05" r=".45" fill="#fff"/><circle cx="7.4" cy="10.05" r=".45" fill="#fff"/><circle cx="9.8" cy="10.05" r=".45" fill="#fff"/></svg>美股</button><span class="updn-key" title="上漲、下跌現在的顏色"><b class="k-up">▲</b><b class="k-dn">▼</b></span></div>', page, count=1, flags=re.S)
    # 頁首底線上的進度線＋小飛機（機頭朝右；Material Icons 的 flight 轉 90 度）
    page = re.sub(r'(<header class="site-header">.*?)(</header>)',
                  r'\1  <span class="scroll-line" aria-hidden="true"></span>'
                  r'<svg class="scroll-plane" viewBox="0 0 24 24" aria-hidden="true"><path transform="rotate(90 12 12)" fill="currentColor" '
                  r'd="M21 16v-2l-8-5V3.5c0-.83-.67-1.5-1.5-1.5S10 2.67 10 3.5V9l-8 5v2l8-2.5V19l-2 1.5V22l3.5-1 3.5 1v-1.5L13 19v-5.5l8 2.5z"/></svg>\n\2',
                  page, count=1, flags=re.S)
    to_top = ('<button type="button" class="to-top" aria-label="回到頂端" title="回到頂端">'
              '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
              '<path d="M12 19V5"/><path d="M5 12l7-7 7 7"/></svg></button>')
    page = re.sub(r'(<div class="updn" .*?</span></div>)', lambda m: m.group(1) + SHARE_BTN, page, count=1, flags=re.S)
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

    # 指標列表
    groups_html, tiles_html = [], []
    newest = {"台股": tw_last, "美股": us_last, "風向": us_last, "台股籌碼": tw_last, "其他資產": us_last}
    for group in ("台股", "美股", "風向", "台股籌碼", "其他資產"):
        rows_html, group_tiles, stats_in = [], [], []
        gid = GROUP_IDS[group]
        for code, name, sub, g, kind in ROWS:
            if g != group:
                continue
            s = series_map[code]
            if not s:
                rows_html.append(f'<div class="row nodata"><span class="name"><span class="nm">{name}{flags(code)}</span><small>{sub}</small></span><span class="stale">抓不到資料</span></div>')
                group_tiles.append(f'<span class="tile nodata"><span class="tn">{name}{flags(code)}</span><span class="stale">抓不到資料</span></span>')
                continue
            chg, color = fmt_change(code, kind, s)
            sv = [v for _, v in s[-SPARK_DAYS:]]
            if kind == "flow":   # 買賣超：小走勢圖畫累計，每天的數字跳來跳去看不出方向
                sv = [sum(sv[:k + 1]) for k in range(len(sv))]
            spark = spark_points(sv)
            stale = ""
            if s[-1][0] < newest[group]:
                stale = f'<small class="stale">資料停在 {md(s[-1][0])}</small>'
            group_tiles.append(tile(code, name, kind, s, bool(stale)))
            if code != "txn":   # 夜盤跟著加權指數，不重複算進組的漲跌統計
                stats_in.append((kind, s))
            rows_html.append(f"""<details id="i-{code}">
  <summary class="row">
    <span class="name"><span class="nm">{name}{flags(code)}</span><small>{sub}</small>{stale}</span>
    <span class="value">{fmt_value(code, s[-1][1])}</span>
    <span class="chg" style="color:{color}">{chg}</span>
    <svg class="spark" viewBox="0 0 84 28" preserveAspectRatio="none" aria-hidden="true"><polyline points="{spark}" stroke="{color}" stroke-width="1.4" fill="none" vector-effect="non-scaling-stroke" stroke-linejoin="round"/></svg>
  </summary>
  {chart_block(code, kind)}
  {facts_block(code, kind, s)}
</details>""")
            write_series(code, s, SERIES_EXTRA.get(code))
            if PE_FOR.get(code) and load(PE_FOR[code]):   # 本益比也寫一份，點「本益比」時才載入
                pe_code = PE_FOR[code]
                extra = {"monthly": 1} if pe_code == "spx_pe" else {}   # 每月資料
                est = first_estimate(pe_code)
                if est:   # 記下從哪天起是估計值，圖上才能標「估計」
                    extra["est"] = (dt.date.fromisoformat(est) - EPOCH).days
                write_series(pe_code, load(pe_code), extra)
        # 每一組可以收合（id：台股＝#list、美股＝#us…，維修日誌的「去看看」連到這裡）；標題列顯示幾個、幾漲幾跌、平均
        n = sum(1 for r in ROWS if r[3] == group)
        groups_html.append(
            f'<details class="grp" id="{gid}"{" open" if GROUP_OPEN.get(gid) else ""}>'
            f'<summary class="ghead"><h2>{group}<small>{n} 個</small></h2><span class="gstat">{group_stats(stats_in)}</span></summary>'
            f'{"".join(rows_html)}</details>')
        tiles_html.append(f'<h3><a href="#{gid}">{group}</a></h3><div class="tiles">{"".join(group_tiles)}</div>')
    ndc = load_ndc()
    groups_html.insert(0, f'<section class="group" id="compare"><h2>比較</h2>{compare_block(bool(ndc))}</section>')
    if ndc:   # 國發會景氣燈號（每月）
        write_ndc_series(ndc)
        groups_html.append(f'<section class="group" id="ndc"><h2>景氣（每月）</h2>{ndc_row(ndc)}</section>')
        last = next((r for r in reversed(ndc) if r[1] is not None), None)
        if last:   # 磚塊最後加一塊景氣燈號（底色＝燈號顏色）
            lc = dict((nm, col) for nm, col, _ in NDC_LIGHTS).get(last[2], "#5a5d64")
            tiles_html.append(f'<h3><a href="#ndc">景氣（每月）</a></h3><div class="tiles">'
                              f'<a class="tile" href="#ndc" style="background:{tint(lc, 0.35)}"><span class="tn">景氣燈號{flags("ndc")}</span>'
                              f'<b class="tc">{last[2]}燈 {last[1]} 分</b><span class="tv">{int(last[0][5:7])} 月</span></a></div>')
    n_all = sum(1 for code, *_ in ROWS if series_map[code])
    overview = (f'<section class="overview" id="overview"><div class="ovhead"><h2>全部 {n_all} 個指標</h2>'
                f'<span>顏色深淺＝今天漲跌幅大小 · 點一下看走勢</span></div>{"".join(tiles_html)}</section>')
    groups_html.insert(0, overview)

    nav = [("today", "今天"), ("overview", "指標"), ("compare", "比較")] + ([("ndc", "景氣")] if ndc else [])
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

    page = f"""<!doctype html>
<html lang="zh-Hant-TW">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{w} · market_weather {md(today['date'])}</title>
<style>
*{{box-sizing:border-box}}
html{{scroll-padding-top:64px}}
@media (max-width:480px){{html{{scroll-padding-top:92px}}}}
body{{margin:0;background:#14161a;color:#ecebe6;font-family:"Noto Sans TC","Microsoft JhengHei","PingFang TC",system-ui,sans-serif;-webkit-text-size-adjust:100%}}
.wrap{{max-width:1180px;margin:0 auto;padding:1.5rem 1rem 3rem;display:flex;flex-direction:column;gap:24px}}
.site-header{{position:sticky;top:0;z-index:20;background:#14161a;border-bottom:1px solid #262930}}
.hwrap{{max-width:1180px;margin:0 auto;padding:8px 1rem;display:flex;align-items:center;gap:4px 16px}}
.brand{{display:inline-flex;align-items:center;gap:8px;min-height:40px;color:#ecebe6;text-decoration:none;font-size:15px;font-weight:600;letter-spacing:.04em}}
.brand .icon{{width:22px;height:22px;flex:none;color:{WEATHER[w]['color']}}}
.brand:hover{{color:#d97757}}
.brand:focus-visible,.site-header nav a:focus-visible{{outline:2px solid #d97757;outline-offset:2px;border-radius:4px}}
.site-header nav{{margin-left:auto;display:flex;gap:2px}}
.site-header nav a{{display:inline-flex;align-items:center;min-height:40px;padding:0 10px;color:#a7a59e;text-decoration:none;font-size:14px;white-space:nowrap}}
.site-header nav a:hover{{color:#d97757;text-decoration:underline;text-underline-offset:4px}}
.sr{{position:absolute;width:1px;height:1px;overflow:hidden;clip:rect(0 0 0 0);white-space:nowrap}}
.site-footer{{border-top:1px solid #262930}}
.site-footer .foot{{max-width:1180px;margin:0 auto;padding:20px 1rem 40px;display:flex;flex-direction:column;gap:6px}}
.site-footer p{{margin:0}}
.cols{{display:flex;flex-wrap:wrap;gap:40px;align-items:flex-start}}
aside{{flex:1 1 300px;max-width:400px;display:flex;flex-direction:column;gap:22px;min-width:0}}
main{{flex:999 1 520px;min-width:0;display:flex;flex-direction:column;gap:22px}}
.hero{{display:flex;align-items:center;gap:16px;color:{WEATHER[w]['color']}}}
.hero .icon{{width:76px;height:76px;flex:none}}
.hero .word{{font-size:76px;font-weight:700;line-height:1}}
.why{{margin:0;font-size:16px;line-height:1.6;color:#c9c7c0}}
.dates{{margin:4px 0 0;font-size:13px;color:#8f8d87}}
.disclaim{{margin:0 0 10px;font-size:14px;color:#c9c7c0}}.disclaim b{{color:#e0a95a}}
.notice{{border:1px solid #e0a95a;border-radius:8px;padding:12px 16px;font-size:14px;line-height:1.75;color:#c9c7c0}}
.notice b{{display:block;font-size:16px;color:#e0a95a}}.notice p{{margin:4px 0 0}}
.night{{margin:8px 0 0;font-size:14px;color:#c9c7c0}}.night span{{color:#8f8d87;font-size:12px}}
.block{{border-top:1px solid #262930;padding-top:14px;display:flex;flex-direction:column;gap:6px}}
.block p{{margin:0;font-size:15px;line-height:1.6}}
h2{{margin:0;font-size:13px;font-weight:600;color:#a7a59e;letter-spacing:.06em}}
.calhead{{display:flex;justify-content:space-between;align-items:baseline;font-size:12px;color:#8f8d87}}
.cal{{display:grid;grid-template-columns:52px repeat(5,minmax(0,1fr));gap:4px;margin-top:4px;max-width:440px}}
.calwd{{font-size:12px;color:#8f8d87;text-align:center}}
.cell-off{{border:1px dashed #262930;border-radius:4px}}
.calside small{{font-size:12px;color:#8f8d87;flex:1;text-align:left;align-self:center}}.calside .tu{{display:flex;flex-direction:column;justify-content:space-around}}
.cell{{aspect-ratio:5/4;border-radius:4px;border:0;padding:0;cursor:pointer;min-width:24px;background:none;display:flex;flex-direction:column;gap:2px}}
.ch{{flex:1;display:grid;place-items:center;border-radius:3px;min-height:0}}
.ci{{width:60%;max-width:26px;height:auto;stroke-width:7}}
.calside{{display:flex;gap:4px;font-size:12px;color:#8f8d87;text-align:center}}
.cell:hover,.cell:focus-visible{{outline:2px solid #d97757;outline-offset:1px}}
.calhead span{{text-align:right;line-height:1.5}}
.calwrap{{position:relative}}
.caltip{{position:absolute;z-index:5;left:0;right:0;background:#1c1f24;color:#ecebe6;border:1px solid #3a3d44;border-radius:8px;padding:8px 10px;font-size:12px;line-height:1.6;white-space:pre-line;box-shadow:0 6px 18px rgba(0,0,0,.35)}}
.calnote{{margin:6px 0 0;font-size:12px;color:#8f8d87}}
.cell.today{{outline:2px solid #ecebe6;outline-offset:1px}}
.group h2{{margin-bottom:6px}}
details{{border-top:1px solid #262930}}
summary{{list-style:none;cursor:pointer}}
summary::-webkit-details-marker{{display:none}}
.row{{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1.1fr) minmax(0,.9fr) minmax(0,1.2fr);align-items:center;gap:12px;min-height:52px;padding:4px 6px;border-radius:4px}}
summary.row:hover{{background:#1c1f24}}
summary.row:focus-visible{{outline:2px solid #d97757;outline-offset:-2px}}
details[open]>summary.row{{background:#1c1f24}}
.overview{{display:flex;flex-direction:column;gap:6px}}
.ovhead{{display:flex;justify-content:space-between;align-items:baseline;gap:8px;flex-wrap:wrap}}
.ovhead span{{font-size:12px;color:#8f8d87}}
.overview h3{{margin:8px 0 0;font-size:12px;font-weight:600}}
.overview h3 a{{display:inline-flex;align-items:center;min-height:28px;color:#a7a59e;text-decoration:none;letter-spacing:.06em}}
.overview h3 a::after{{content:"›";margin-left:6px;color:#5a5d64}}
.overview h3 a:hover{{color:#d97757}}
.overview a:focus-visible{{outline:2px solid #d97757;outline-offset:2px}}
.tiles{{display:grid;grid-template-columns:repeat(auto-fill,minmax(104px,1fr));gap:6px}}
.tile{{display:flex;flex-direction:column;gap:2px;min-height:76px;padding:8px 10px;border-radius:6px;color:#ecebe6;text-decoration:none;font-variant-numeric:tabular-nums;border:1px solid transparent}}
a.tile:hover{{border-color:#ecebe6}}
.tile .tn{{font-size:12px;line-height:1.4}}
.tile .tc{{font-size:16px;font-weight:700;white-space:nowrap}}
.tile .tv{{font-size:12px;color:#c9c7c0}}
.tile small{{font-size:12px}}
.tile.nodata{{background:#1f2126}}
details.grp{{border-top:1px solid #3a3d44}}
.ghead{{display:flex;align-items:center;justify-content:space-between;gap:8px;min-height:48px;padding:4px 6px;border-radius:4px}}
.ghead:hover{{background:#1c1f24}}
.ghead:focus-visible{{outline:2px solid #d97757;outline-offset:-2px}}
.ghead h2{{margin:0;font-size:15px;color:#ecebe6;letter-spacing:.04em;display:flex;align-items:baseline;gap:8px}}
.ghead h2::before{{content:"▸";display:inline-block;width:12px;color:#8f8d87;font-size:12px;transition:transform .15s}}
details.grp[open]>.ghead h2::before{{transform:rotate(90deg)}}
.ghead h2 small{{font-size:12px;font-weight:400;color:#8f8d87}}
.gstat{{font-size:13px;color:#a7a59e;white-space:nowrap;font-variant-numeric:tabular-nums}}
.gstat .avg{{margin-left:8px}}
.name{{display:flex;flex-direction:column;font-size:15px}}
.name small{{font-size:12px;color:#8f8d87}}
.name small.stale,.stale{{color:#e0a95a}}
.value{{font-size:17px;font-weight:600;text-align:right;font-variant-numeric:tabular-nums}}
.chg{{font-size:14px;text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}}
.spark{{width:100%;height:30px}}
.chart{{margin:8px 6px 16px}}
.ranges{{display:flex;flex-wrap:wrap;gap:4px}}
.modes{{display:inline-flex;margin-bottom:8px;border:1px solid #3a3d44;border-radius:8px;overflow:hidden}}
.modes button{{font:inherit;font-size:13px;min-height:34px;padding:0 16px;border:0;background:transparent;color:#c9c7c0;cursor:pointer}}
.modes button+button{{border-left:1px solid #3a3d44}}
.modes button:hover{{color:#ecebe6;background:#1c1f24}}
.modes button:focus-visible{{outline:2px solid #d97757;outline-offset:-2px}}
.modes button[aria-pressed=true]{{background:#d97757;color:#14161a;font-weight:600}}
.flowsel{{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:8px}}
.flowsel button{{font:inherit;font-size:13px;min-height:34px;padding:0 12px;border:1px solid #3a3d44;border-radius:8px;background:transparent;color:#8f8d87;cursor:pointer;display:inline-flex;align-items:center;gap:6px}}
.flowsel button i{{width:10px;height:10px;border-radius:50%;opacity:.35}}
.flowsel button:hover{{color:#ecebe6}}
.flowsel button:focus-visible{{outline:2px solid #d97757;outline-offset:1px}}
.flowsel button[aria-pressed=true]{{color:#ecebe6;border-color:#8f8d87}}
.flowsel button[aria-pressed=true] i{{opacity:1}}
.ranges button{{font:inherit;font-size:13px;min-height:32px;min-width:44px;padding:0 8px;border-radius:16px;border:1px solid #3a3d44;background:transparent;color:#c9c7c0;cursor:pointer}}
.ranges button:hover{{border-color:#8f8d87;color:#ecebe6}}
.ranges button:focus-visible{{outline:2px solid #d97757;outline-offset:1px}}
.ranges button[aria-pressed=true]{{background:#ecebe6;border-color:#ecebe6;color:#14161a;font-weight:600}}
.readout{{margin:10px 0 4px;font-size:14px;min-height:1.6em;font-variant-numeric:tabular-nums;color:#c9c7c0}}
.readout b{{font-weight:600}}
.nw{{white-space:nowrap}}
.evline{{margin:4px 0 0;font-size:13px;line-height:1.6;min-height:1.6em;color:#8f8d87}}
.evline.on{{color:#ecebe6}}
.evline a{{color:#d97757;display:inline-flex;align-items:center;min-height:32px}}
.legend{{margin:6px 0 0;font-size:12px;color:#8f8d87;display:flex;gap:14px;flex-wrap:wrap}}
.legend[hidden]{{display:none}}
.legend i.sw{{width:10px;height:10px;border:0;border-radius:2px;vertical-align:-1px}}
.chg .sub{{display:block;font-size:12px;color:#8f8d87}}
.ndc{{margin:8px 6px 16px}}
.ddbtn{{font:inherit;font-size:inherit;background:none;border:0;padding:4px 0;min-height:32px;color:#d97757;cursor:pointer;text-decoration:underline dotted;text-underline-offset:4px;white-space:nowrap}}
.ddbtn:hover{{color:#eb9474}}
.ddbtn[aria-pressed=true]{{font-weight:700;text-decoration-style:solid}}
.ddbtn:focus-visible{{outline:2px solid #d97757;outline-offset:2px}}
tr.inside td{{white-space:normal;font-size:12px;line-height:1.6;color:#8f8d87;padding-top:0}}
.facts{{margin:0 6px 20px;display:flex;flex-direction:column;gap:16px}}
.fact h3{{margin:0 0 6px;font-size:13px;font-weight:600;color:#a7a59e}}
.fact p{{margin:0;font-size:14px;line-height:1.7;color:#c9c7c0}}
.fact b{{font-weight:600}}
.range{{display:grid;grid-template-columns:1fr 1fr;row-gap:6px;font-size:14px;font-variant-numeric:tabular-nums}}
.range .bar{{grid-column:1/3;position:relative;height:6px;border-radius:3px;background:#2c2f36;margin:6px 0}}
.range .bar i{{position:absolute;top:-5px;width:4px;height:16px;margin-left:-2px;border-radius:2px;background:#ecebe6}}
.range small{{display:block;font-size:12px;color:#8f8d87}}
.range .hi{{text-align:right}}
.tbl{{overflow-x:auto;margin-top:8px}}
.tbl table{{border-collapse:collapse;width:100%;font-size:13px;font-variant-numeric:tabular-nums;white-space:nowrap}}
.tbl th{{font-weight:600;color:#8f8d87;text-align:right;padding:6px 8px;border-bottom:1px solid #262930}}
.tbl th:first-child,.tbl td:first-child{{text-align:left;padding-left:0}}
.tbl td{{padding:7px 8px;border-bottom:1px solid #1f2227;color:#c9c7c0}}
.tbl td.num{{text-align:right}}
.tbl tr.now td{{color:#ecebe6;font-weight:600}}
.cmp{{border-top:1px solid #262930;padding:10px 6px 8px}}
.cmp .hint{{margin:0 0 8px;font-size:13px;color:#a7a59e}}
.cmp .open{{font:inherit;font-size:14px;min-height:40px;padding:0 16px;border-radius:8px;border:1px solid #d97757;background:transparent;color:#ecebe6;cursor:pointer}}
.cmp .open span{{margin-left:6px;color:#d97757}}
.cmp .open:hover{{background:#1c1f24}}
.cmp .open:focus-visible{{outline:2px solid #d97757;outline-offset:1px}}
.cmp .open[aria-expanded=true]{{border-color:#3a3d44;color:#a7a59e;margin-bottom:10px}}
.cmp .body[hidden]{{display:none}}
.row.one{{grid-template-columns:1fr}}
.picked{{display:flex;flex-wrap:wrap;align-items:center;gap:8px;margin-bottom:10px}}
.plist{{display:contents}}
.pchip{{display:inline-flex;align-items:center;min-height:36px;padding-left:12px;border-radius:18px;border:1px solid #5a5d64;background:#1c1f24;color:#ecebe6;font-size:14px}}
.pchip::before,.opt .on::before{{content:"";flex:none;width:10px;height:10px;border-radius:50%;margin-right:7px;background:var(--c,transparent)}}
.pchip button{{font:inherit;font-size:18px;line-height:1;width:36px;min-height:34px;padding:0;border:0;border-radius:17px;background:transparent;color:#a7a59e;cursor:pointer}}
.pchip button:hover{{color:#d97757}}
.picked .add{{font:inherit;font-size:14px;min-height:36px;padding:0 14px;border-radius:18px;border:1px dashed #d97757;background:transparent;color:#d97757;cursor:pointer}}
.picked .add:hover,.picked .add[aria-expanded=true]{{border-style:solid;background:#1c1f24}}
.cnt{{font-size:13px;color:#a7a59e;font-variant-numeric:tabular-nums}}
.presets{{display:flex;flex-wrap:wrap;align-items:center;gap:6px;margin-bottom:12px;font-size:13px;color:#8f8d87}}
.presets span{{margin-right:2px}}
.presets button,.ptabs button{{font:inherit;font-size:13px;min-height:34px;padding:0 12px;border-radius:8px;border:1px solid #3a3d44;background:transparent;color:#a7a59e;cursor:pointer;white-space:nowrap}}
.presets button:hover,.ptabs button:hover{{border-color:#8f8d87;color:#ecebe6}}
.presets button[aria-pressed=true]{{border-color:#d97757;color:#d97757}}
.picker{{border:1px solid #3a3d44;border-radius:12px;background:#181a1f;padding:12px;margin-bottom:14px}}
.picker[hidden],.pick-bg,.opt[hidden]{{display:none}}
.ptop{{display:flex;gap:8px;margin-bottom:10px}}
.ptop input{{flex:1;min-width:0;font:inherit;font-size:16px;min-height:40px;padding:0 12px;border-radius:8px;border:1px solid #5a5d64;background:#14161a;color:#ecebe6}}
.ptop input::placeholder{{color:#8f8d87}}
.ptop .done{{white-space:nowrap;font-variant-numeric:tabular-nums;font:inherit;font-size:14px;min-height:40px;padding:0 16px;border-radius:8px;border:1px solid #3a3d44;background:transparent;color:#ecebe6;cursor:pointer}}
.ptop .done:hover{{border-color:#d97757;color:#d97757}}
.ptabs{{display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px}}
.ptabs button[aria-pressed=true]{{background:#ecebe6;border-color:#ecebe6;color:#14161a;font-weight:600}}
.pmsg{{margin:8px 4px;font-size:14px;color:#a7a59e}}
.opts{{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:6px}}
.opt{{font:inherit;text-align:left;min-height:52px;padding:6px 12px;border-radius:8px;border:1px solid #2c2f36;background:transparent;color:#ecebe6;cursor:pointer}}
.opt .on{{display:flex;align-items:center;font-size:14px}}
.opt .on::before{{box-shadow:inset 0 0 0 1px #8f8d87}}
.opt small{{display:block;margin-left:17px;font-size:12px;color:#8f8d87;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}}
.opt:hover{{border-color:#8f8d87}}
.opt[aria-pressed=true]{{border-color:#a7a59e;background:#1f2126}}
.opt[aria-pressed=true] .on::before{{box-shadow:none}}
.opt:disabled{{opacity:.45;cursor:not-allowed}}
.pchip button:focus-visible,.picked .add:focus-visible,.presets button:focus-visible,.picker button:focus-visible,.picker input:focus-visible{{outline:2px solid #d97757;outline-offset:1px}}
@media (max-width:640px){{
  .pick-bg:not([hidden]){{display:block;position:fixed;inset:0;z-index:60;background:rgba(0,0,0,.55)}}
  .picker{{position:fixed;left:0;right:0;bottom:0;z-index:61;height:min(78vh,620px);margin:0;border-width:1px 0 0;border-radius:16px 16px 0 0;padding:14px 14px max(14px,env(safe-area-inset-bottom));display:flex;flex-direction:column}}
  .opts{{grid-template-columns:repeat(2,minmax(0,1fr));align-content:start;flex:1;min-height:0;overflow-y:auto;overscroll-behavior:contain}}
  .opt .on{{flex-wrap:wrap}}
  .ptabs{{flex-wrap:nowrap}}.ptabs button{{flex:1;padding:0;min-height:44px}}
  .ptop input,.ptop .done{{min-height:44px}}
  .pchip{{min-height:44px;border-radius:22px}}.pchip button{{width:44px;min-height:42px}}
  .picked .add{{min-height:44px;border-radius:22px}}
  .pchip{{font-size:13px}}
  .presets{{flex-wrap:nowrap;overflow-x:auto;scrollbar-width:none}}.presets::-webkit-scrollbar{{display:none}}.presets>*{{flex:none}}
  .presets button{{min-height:40px;padding:0 10px}}
  html.pick-lock{{overflow:hidden}}
}}
@media print{{.picked .add,.cnt,.presets,.picker,.pick-bg{{display:none!important}}}}
.note{{margin:8px 0 0;font-size:12px;line-height:1.6;color:#8f8d87}}
.legend i{{display:inline-block;width:18px;border-top:2px dashed;vertical-align:middle;margin-right:5px}}
.plot svg{{display:block;width:100%;height:220px;touch-action:pan-y;cursor:crosshair}}
.plot text{{font-size:11px;fill:#8f8d87;font-variant-numeric:tabular-nums}}
.foot{{font-size:12px;color:#8f8d87;line-height:1.7}}
.foot details{{border:0}}
.foot summary{{display:inline-block;min-height:24px;color:#a7a59e;text-decoration:underline;text-underline-offset:3px}}
.foot summary:hover{{color:#ecebe6}}
.foot summary:focus-visible{{outline:2px solid #d97757}}
.foot a{{display:inline-block;min-height:24px;color:#a7a59e;text-underline-offset:3px}}
.foot a:hover{{color:#ecebe6}}
.foot a:focus-visible{{outline:2px solid #d97757}}
.warn{{color:#e0a95a;font-size:13px;margin:0}}
@media (max-width:480px){{
  .row{{grid-template-columns:minmax(0,1.4fr) minmax(0,1fr) minmax(0,.9fr);min-height:56px}}
  .spark{{display:none}}
  .ranges{{display:grid;grid-template-columns:repeat(9,minmax(0,1fr));gap:3px}}
  .ranges.r6{{grid-template-columns:repeat(6,minmax(0,1fr))}}
  .ranges button{{min-width:0;padding:0;font-size:12px;min-height:34px}}
  .hero .word{{font-size:64px}}
  .hero .icon{{width:64px;height:64px}}
  .hwrap{{padding:4px 12px 0;gap:0;flex-wrap:wrap}}
  .tbl table{{font-size:12px}}
  .tbl th,.tbl td{{padding:6px 4px}}
  .brand{{font-size:14px;gap:6px;min-height:36px}}
  .site-header nav{{margin-left:0;width:100%;justify-content:space-between}}
  .site-header nav a{{padding:0 4px}}
}}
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
      {"".join(groups_html)}
    </main>
  </div>
</div>
<!-- 來自 LSA-711 的傳訊（2026-12-01）：子琦推薦一篇 Robert 的文章、雙宇說一句原文，和行情無關。
     小卡的程式和文章清單都在 LSA 網站（js/lsa-recs.js、avionics/recs.json），這裡只放位置；讀不到就不顯示。 -->
<div class="lsa-recs" data-tool="market_weather"></div>
<script src="https://robert3h.github.io/lsa711/js/lsa-recs.js" defer></script>
<footer class="site-footer">
  <div class="foot">
    <p>點任一行展開走勢，可切換 5 天到最長；手指或滑鼠移到圖上看當天數字；滑鼠按住拖曳、手指左右滑，量一段期間的漲跌。小走勢圖是近 3 個月。資料來源：{SOURCES_TEXT}。</p>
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
{GROUP_JS}
{OPEN_HASH_JS}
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
