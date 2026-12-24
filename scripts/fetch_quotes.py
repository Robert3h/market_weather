"""抓 9 個公開行情指標的每日收盤價，存成 data/<代號>.csv。

只用 Python 內建功能（不安裝任何套件）。執行方式：
    python -I scripts/fetch_quotes.py
--where 是「在哪裡跑的」：本機（預設）或 GitHub Actions，會記進 data/fetch_log.csv。不記實際地點。

每個 CSV 欄位：date,close,source
抓不到的指標不會覆蓋舊檔，只在 fetch_log 記一筆 FAIL。

歷史資料：CSV 不存在或加 --full 時，從 Yahoo 抓「全部歷史」（每天一筆）；平常只抓近 2 年。
台股兩個指標：較早的歷史用 Yahoo 補，近 13 個月以證交所官方數字為準（同一天會覆蓋 Yahoo）。
另外抓國發會景氣燈號（每月）→ data/ndc_signal.csv（month,score,light,leading,coincident），每次整份覆蓋。
聯準會升降息（政策事件，2026-11-23）→ data/events_fed.csv（date,effective,market,text,url），每次整份重寫，已查過的聲明稿網址沿用。
台指期夜盤（2026-11-27）→ data/txn.csv（date,close,source,change），期交所歷史行情下載，2017-05 起。
台灣央行理監事會（政策事件，2026-11-24）→ data/events_cbc.csv（date,kind,market,text,url），kind＝升息／降息／維持／空白（判斷不出來）；
平常只看央行列表第 1 頁，已讀過的新聞稿不再讀。
"""
import argparse
import csv
import datetime as dt
import io
import json
import random
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
UA = {"User-Agent": "Mozilla/5.0 (market_weather personal dashboard)"}
TWSE_MONTHS = 13   # 證交所一次給一個月；抓全部歷史時抓近 13 個月
TWSE_MONTHS_DAILY = 2   # 平常每天只抓近 2 個月（請求少，比較不會被擋）
TPE = dt.timezone(dt.timedelta(hours=8))   # 一律用台灣時間（GitHub Actions 的機器是 UTC）
TWSE_PAUSE = 3     # 證交所請求太快會被暫時封鎖，每次間隔 3 秒

FULL_THRESHOLD = 1000   # CSV 少於這麼多天，就自動抓全部歷史

# 台股指標的歷史補資料來源（Yahoo 代號）
BACKFILL = {"taiex": "^TWII", "2330": "2330.TW", "0050": "0050.TW"}
# 0050（2026-12-24 和證交所比對）：Yahoo 2014 年以前的價格沒有照 2025 年 6 月的 1 拆 4 調整 → 除以 4；
# 2009 年的價格常常一天跳 10% 以上（當時漲跌幅限制 7%），不可信 → 從 2010 年開始（證交所網站也只查得到 2010 年起）
SPLIT_FIX = {"0050": ("2010-01-01", "2014-01-01", 4)}   # 代號 → (從哪天開始收, 這天以前要除, 除以多少)

# 2026-12-24 逐日和證交所比對後的更正（每次存檔都套用，GitHub 上的舊資料也會跟著修好）
# 假交易日：颱風休市，證交所沒有這一天，Yahoo 卻重複前一天的收盤價
GHOST_DAYS = {"taiex": ("2001-09-18", "2014-07-23", "2016-07-08"),
              "2330": ("2001-09-18", "2014-07-23", "2016-07-08"),
              "0050": ("2025-06-11", "2025-06-12", "2025-06-13", "2025-06-16", "2025-06-17")}   # 分割前暫停交易
# 漏掉的交易日：Yahoo 沒給，用證交所 STOCK_DAY 的收盤價補
MISSING_DAYS = {"2330": {"2025-08-01": ("1140.0", "TWSE STOCK_DAY")}}

# 代號 → (顯示名稱, 來源函式名稱, 來源參數)
INDICATORS = {
    "taiex":  ("台股加權指數", "twse_index", None),
    "2330":   ("台積電 2330", "twse_stock", "2330"),
    "0050":   ("元大台灣50 ETF 0050", "twse_stock", "0050"),   # 2026-12-24 加（Robert）
    "tsm":    ("台積電 ADR (TSM)", "yahoo", "TSM"),
    "otc":    ("櫃買指數", "tpex_index", None),            # 2026-11-24 加
    "spx":    ("標普 500", "yahoo", "^GSPC"),
    "dji":    ("道瓊工業指數", "yahoo", "^DJI"),           # 2026-11-24 加
    "ixic":   ("那斯達克綜合指數", "yahoo", "^IXIC"),      # 2026-11-24 加（QQQ 是那斯達克 100）
    "qqq":    ("QQQ", "yahoo", "QQQ"),
    "smh":    ("SMH 半導體 ETF", "yahoo", "SMH"),
    "sox":    ("費城半導體指數 (SOX)", "yahoo", "^SOX"),   # 2026-11-23 加：觀察名單
    "nvda":   ("輝達 NVDA", "yahoo", "NVDA"),              # 2026-11-23 加：觀察名單
    "tsla":   ("特斯拉 TSLA", "yahoo", "TSLA"),            # 2026-11-29 加：Robert 喜歡的公司
    "spcx":   ("SpaceX SPCX", "yahoo", "SPCX"),            # 2026-11-29 加：2026-06-12 在那斯達克上市
    "brkb":   ("波克夏 B 股 BRK.B", "yahoo", "BRK-B"),     # 2026-12-24 加：Yahoo 的代號是 BRK-B（1996-05 起）；A 股一股太貴，看 B 股
    "vix":    ("VIX 恐慌指數", "yahoo", "^VIX"),
    "vix3m":  ("VIX3M（3 個月）", "yahoo", "^VIX3M"),         # 2026-12-01 加：和 VIX 相除＝期限結構（網頁只顯示比值）
    "us10y":  ("美國 10 年期公債殖利率", "yahoo", "^TNX"),
    "tw10y":  ("台灣 10 年期公債殖利率", "tpex_bond10y", None),   # 2026-11-24 加
    "usdtwd": ("美元兌台幣", "yahoo", "TWD=X"),
    "hyg":    ("高收益公司債 ETF HYG", "yahoo", "HYG"),    # 2026-12-24 加：信用風險的替代指標（2007-04 起）
    "gold":   ("黃金（紐約期貨，美元／盎司）", "yahoo", "GC=F"),   # 2026-11-22 加：只看走勢，和其他資產比較
    "btc":    ("比特幣（美元）", "yahoo", "BTC-USD"),           # 週末也有交易
}

# 本益比（證交所 BWIBBU，每日、2005-09 起）：代號 → (顯示名稱, 股票代號)。存 data/<代號>.csv，欄位 date,close,source（close＝本益比）
PE_SERIES = {
    "2330_pe": ("台積電本益比", "2330"),
}
PE_START = "200509"   # 證交所本益比資料從 94 年 9 月開始

# 美股個股本益比（2026-12-11 Robert：「追蹤指標盡量加本益比跟河流圖」）：
# 每股盈餘用美國證管會（SEC EDGAR）官方財報的稀釋 EPS，近四季加總；每天本益比＝當天收盤 ÷ 當天已公布的近四季 EPS。
# 代號 → (顯示名稱, 股價代號, Yahoo 代號（查股票分割）, SEC CIK)
SEC_PE = {
    "nvda_pe": ("輝達本益比", "nvda", "NVDA", "0001045810"),
    "tsla_pe": ("特斯拉本益比", "tsla", "TSLA", "0001318605"),
}
SEC_URL = "https://data.sec.gov/api/xbrl/companyconcept/CIK{}/us-gaap/EarningsPerShareDiluted.json"
ADR_RATIO = 5   # 台積電 ADR：1 股 ADR＝5 股台積電普通股


def get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def roc_to_date(s):
    """民國日期 '115/11/02' → '2026-11-02'"""
    y, m, d = s.strip().split("/")
    return f"{int(y) + 1911:04d}-{int(m):02d}-{int(d):02d}"


def num(s):
    return float(s.replace(",", ""))


def twse_date(s):
    """證交所日期，新舊格式都吃：'115/11/02'、'115年11月20日'、'099年01月29日' → '2026-11-20'"""
    y, m, d = re.findall(r"\d+", s)[:3]
    return f"{int(y) + 1911:04d}-{int(m):02d}-{int(d):02d}"


def months_since(ym):
    """從 ym（'200509'）到這個月共幾個月"""
    today = dt.datetime.now(TPE).date()
    return (today.year - int(ym[:4])) * 12 + today.month - int(ym[4:]) + 1


def fetch_twse_pe(code, months):
    """證交所『個股日本益比、殖利率及股價淨值比』：每日本益比。欄位順序新舊不同，用欄位名稱找。
    本益比是 '-' 或 0（例如虧損）的日子跳過。"""
    rows, skipped = {}, []
    pause = TWSE_PAUSE + (2 if months > TWSE_MONTHS else 0)   # 補長歷史時放慢一點
    for i, ym in enumerate(m for m in month_starts(months) if m[:6] >= PE_START):
        if i:
            time.sleep(pause)
        js = None
        for wait in (0, 15, 60):   # 證交所偶爾回傳空白或網頁（請求太密）→ 等一下再試，最多 3 次
            time.sleep(wait)
            try:
                js = json.loads(get(f"https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU?date={ym}&stockNo={code}&response=json"))
                break
            except (ValueError, OSError):
                js = None
        if js is None:
            skipped.append(ym[:6])
            continue
        if js.get("stat") != "OK":
            continue
        idx = js["fields"].index("本益比")
        for r in js["data"]:
            try:
                v = num(r[idx])
            except ValueError:
                continue
            if v > 0:
                rows[twse_date(r[0])] = v
    if skipped:
        print(f"     ⚠ 這些月份重試 3 次仍抓不到，先跳過（下次 --full 會再補）：{', '.join(skipped)}")
    return rows, "TWSE BWIBBU"


def month_starts(n):
    today = dt.datetime.now(TPE).date()
    y, m = today.year, today.month
    out = []
    for _ in range(n):
        out.append(f"{y:04d}{m:02d}01")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def fetch_twse_index(_, months=TWSE_MONTHS):
    """證交所『市場成交資訊』：每日加權指數收盤。"""
    rows = {}
    for i, ym in enumerate(month_starts(months)):
        if i:
            time.sleep(TWSE_PAUSE)
        js = json.loads(get(f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ym}&response=json"))
        if js.get("stat") != "OK":
            continue
        idx = js["fields"].index("發行量加權股價指數")
        for r in js["data"]:
            rows[roc_to_date(r[0])] = num(r[idx])
    return rows, "TWSE FMTQIK"


# ---------- 台股籌碼（2026-12-04 Robert：「會被擋的東西，慢慢從比較近期開始抓，不急」） ----------
# 新指標第一次只抓近期；之後每次執行除了近期，再往更早補 CHIP_BACK_MONTHS 個月（一天一問的補 CHIP_BACK_DAYS 天），直到 floor。
# 每天跑好幾次，大約一兩週補完，證交所也不會因為一次抓太多而封鎖。
CHIP_BACK_MONTHS = 12
CHIP_BACK_MONTHS_OF = {"us_spread": 120}   # 財政部一年一個檔、同一年只問一次：每次往前補 10 年（約 10 次請求）
CHIP_PAUSE = (3, 5)   # 台股籌碼每次請求之間等幾秒（隨機）
# 2026-12-17：往前補歷史的時間上限。12/15 補歷史那次網路慢，「抓行情」超過 30 分鐘被取消、整次沒存。
# 每個指標往前補最多 BACKFILL_MINUTES_EACH 分鐘、整次執行往前補到 BACKFILL_MINUTES_TOTAL 分鐘就不再補；
# 停下來的地方下次從 CSV 最早那天接著補，不會留缺口。近期資料不受限制，照抓。
BACKFILL_MINUTES_EACH = 6
BACKFILL_MINUTES_TOTAL = 18
RUN_START = time.time()


def fetch_twse_turnover_month(ym):
    """證交所『市場成交資訊』（和加權指數同一張表）：上市股票每日成交金額，換成億元。"""
    js = json.loads(get(f"https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date={ym}01&response=json"))
    if js.get("stat") != "OK":
        return {}
    k = js["fields"].index("成交金額")
    return {roc_to_date(r[0]): round(num(r[k]) / 1e8, 2) for r in js["data"]}


def prev_months(ym, n, floor):
    """ym（例 '202611'）之前的 n 個月，由近到遠，不早於 floor。"""
    y, m, out = int(ym[:4]), int(ym[4:]), []
    for _ in range(n):
        y, m = (y - 1, 12) if m == 1 else (y, m - 1)
        if f"{y:04d}{m:02d}" < floor:
            break
        out.append(f"{y:04d}{m:02d}")
    return out


def first_date(code):
    path = DATA_DIR / f"{code}.csv"
    if not path.exists():
        return None
    with path.open(encoding="utf-8") as f:
        r = next(csv.DictReader(f), None)
    return r["date"] if r else None


def prev_weekdays(day, n, floor):
    """day（date）之前的 n 個週一～五，由近到遠，不早於 floor（'YYYY-MM' 那個月的 1 號）。國定假日照樣問，回傳空的就跳過。"""
    stop, out, d = dt.date(int(floor[:4]), int(floor[5:]), 1), [], day
    while len(out) < n:
        d -= dt.timedelta(days=1)
        if d < stop:
            break
        if d.weekday() < 5:
            out.append(d)
    return out


def run_backfill(fetch_unit, recent, older):
    """依序抓 recent（近期，由舊到新）再抓 older（往前補，由近到遠）。每個單位失敗等 10 秒重試一次；
    往前補的單位還是失敗就停在那裡（下次從 CSV 最早的日子接著補，不會留缺口）。回傳 (資料, 補到哪一個單位, 錯誤)。"""
    rows, done, errors, last_recent = {}, None, [], None
    each_end = time.time() + BACKFILL_MINUTES_EACH * 60
    total_end = RUN_START + BACKFILL_MINUTES_TOTAL * 60
    cached = getattr(fetch_unit, "cached", lambda _: False)
    for i, u in enumerate(recent + older):
        if u in older and not cached(u) and time.time() > min(each_end, total_end):   # 時間到了：這次補到這裡就好（已經問過的不花時間，照存）
            break
        if i and not cached(u):   # 2026-12-04 Robert：間隔 3～5 秒隨機（平均 4 秒，比固定 3 秒更客氣；不偽裝成真人、不改程式的身分標示）
            time.sleep(random.uniform(*CHIP_PAUSE))
        for attempt in (1, 2):   # 偶爾網路查詢失敗、對方回應太慢（2026-12-04 GitHub 上遇過）
            try:
                got = fetch_unit(u)
                break
            except Exception as e:
                if attempt == 2:
                    errors.append(f"{u}：{e!r}"[:120])
                else:
                    time.sleep(10)
        else:
            if u in older:
                break
            continue
        prev = got.pop("_prev", None)   # 融資：今天這一筆裡的「前日餘額」才是前一個交易日的最終數字，拿來更正
        if u in recent:
            if prev is not None and last_recent:
                rows[last_recent] = prev
            if got:
                last_recent = max(got)
        rows.update(got)
        if u in older:
            done = u
    if errors and not rows:
        raise ValueError("；".join(errors))
    return rows, done, errors


def fetch_taifex_pc_month(ym):
    """期交所『臺指選擇權 Put/Call Ratio』：每日「買賣權未平倉量比率 %」（賣權未平倉 ÷ 買權未平倉）。
    下載檔一次最多約一個月，結束日不能超過今天。"""
    y, m = int(ym[:4]), int(ym[4:])
    end = min(dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1), dt.datetime.now(TPE).date())
    text = get(f"https://www.taifex.com.tw/cht/3/pcRatioDown?queryStartDate={y}/{m:02d}/01"
               f"&queryEndDate={end:%Y/%m/%d}").decode("utf-8", "replace")
    rows = {}
    for line in text.splitlines():
        p = line.split(",")
        if len(p) >= 7 and len(p[0]) == 10 and p[0][4] == "/" and p[0][:4].isdigit():
            rows[p[0].replace("/", "-")] = float(p[6])
    return rows


def fetch_twse_margin_day(d):
    """證交所『信用交易統計』：某一天整個上市市場的融資金額餘額，換成億元（原始單位仟元）。一次只能問一天。
    回傳 {日期: 今日餘額, "_prev": 前日餘額}；證交所說「前日餘額」才是最終數字，run_backfill 拿它更正前一天。"""
    js = json.loads(get(f"https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN?date={d:%Y%m%d}&selectType=MS&response=json"))
    if js.get("stat") != "OK" or not js.get("tables") or not js["tables"][0].get("data"):
        return {}   # 休市
    t = js["tables"][0]
    for r in t["data"]:
        if r[0].startswith("融資金額"):
            f = t["fields"]
            return {d.isoformat(): round(num(r[f.index("今日餘額")]) / 1e5, 2),
                    "_prev": round(num(r[f.index("前日餘額")]) / 1e5, 2)}
    return {}


INST_CACHE = {}   # 三大法人：同一天一次請求就有外資、投信、自營商三個數字，三個代號共用，不重複問證交所


def fetch_twse_inst_day(d):
    """證交所『三大法人買賣金額統計表』：某一天上市市場外資、投信、自營商的買賣差額（買超為正），換成億元。2004-04-07 起，一次一天。
    外資＝「外資及陸資(不含外資自營商)」（2004 年舊表叫「外資」）；自營商＝自行買賣＋避險（舊表只有一列「自營商」）；
    「外資自營商」已算在自營商裡，不另外加（證交所合計也這樣算）。"""
    if d not in INST_CACHE:
        js = json.loads(get(f"https://www.twse.com.tw/rwd/zh/fund/BFI82U?type=day&dayDate={d:%Y%m%d}&response=json"))
        got = {}
        if js.get("stat") == "OK" and js.get("data"):
            k = js["fields"].index("買賣差額")
            f = t = s = 0.0
            for r in js["data"]:
                name, v = r[0], num(r[k])
                if name.startswith("外資自營商"):
                    continue
                if name.startswith("外資"):
                    f += v
                elif name.startswith("投信"):
                    t += v
                elif name.startswith("自營商"):
                    s += v
            got = {"foreign": round(f / 1e8, 2), "trust": round(t / 1e8, 2), "dealer": round(s / 1e8, 2)}
        INST_CACHE[d] = got   # 休市＝空的
    return INST_CACHE[d]


def inst_fetcher(key):
    fn = lambda d: ({d.isoformat(): fetch_twse_inst_day(d)[key]} if fetch_twse_inst_day(d) else {})
    fn.cached = lambda d: d in INST_CACHE   # 已經問過的日子不用再等 3～5 秒
    return fn


def fetch_taifex_fut_month(ym):
    """期交所『三大法人－區分各期貨契約』臺股期貨（TXF）：外資及陸資「多空未平倉口數淨額」（正＝淨多單、負＝淨空單）。
    下載檔一次一個月，只提供最近約 3 年（2026-12 實測 2024-01 起，更早回「日期時間錯誤」）；
    這個月的結束日超過最新資料日也會回錯誤網頁 → 結束日往前退一天再試（最多 7 次）。2026-12-06 加。"""
    y, m = int(ym[:4]), int(ym[4:])
    start = dt.date(y, m, 1)
    end = min(dt.date(y + (m == 12), m % 12 + 1, 1) - dt.timedelta(days=1), dt.datetime.now(TPE).date())
    for _ in range(7 if end.month == dt.datetime.now(TPE).month and end.year == dt.datetime.now(TPE).year else 1):
        if end < start:
            return {}
        raw = get(f"https://www.taifex.com.tw/cht/3/futContractsDateDown?queryStartDate={start:%Y/%m/%d}"
                  f"&queryEndDate={end:%Y/%m/%d}&commodityId=TXF")
        text = raw.decode("cp950", "replace")
        if not text.lstrip().startswith("<"):
            break
        end -= dt.timedelta(days=1)
    else:
        return {}
    rows = {}
    for line in text.splitlines():
        p = line.split(",")
        if len(p) >= 14 and p[2].strip() == "外資及陸資" and p[0][:4].isdigit():
            rows[p[0].replace("/", "-")] = int(num(p[13]))
    return rows


TREAS_CACHE = {}
def fetch_treasury_spread_month(ym):
    """美國財政部『Daily Treasury Par Yield Curve Rates』：10 年減 2 年殖利率（個百分點；小於 0＝倒掛）。
    官方 CSV 一次一整年（1990 起），同一年只抓一次，其他月份從快取拿。2026-12-06 加（FRED 本機連不上，改用財政部原始來源）。"""
    y = ym[:4]
    if y not in TREAS_CACHE:
        text = get("https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/"
                   f"{y}/all?type=daily_treasury_yield_curve&field_tdr_date_value={y}&page&_format=csv").decode("utf-8", "replace")
        got = {}
        for r in csv.DictReader(io.StringIO(text)):
            try:
                mm, dd, yy = r["Date"].split("/")
                got[f"{yy}-{mm}-{dd}"] = round(float(r["10 Yr"]) - float(r["2 Yr"]), 2)
            except (KeyError, ValueError):
                pass
        TREAS_CACHE[y] = got
    return {d: v for d, v in TREAS_CACHE[y].items() if d[:7] == f"{y}-{ym[4:]}"}
fetch_treasury_spread_month.cached = lambda ym: ym[:4] in TREAS_CACHE


CHIP_BACK_DAYS = 60   # 一天一問的來源，每次往前補幾個週一～五（60 次 × 3 秒 ≈ 3 分鐘）

# 代號 → (顯示名稱, 一次抓一個月 month／一天 day, 抓取函式, 最早補到哪個月 YYYY-MM, 來源說明)
CHIPS = {
    "turnover": ("台股成交金額（億元）", "month", fetch_twse_turnover_month, "2000-01", "TWSE FMTQIK"),
    # 2026-12-04 Robert：「台灣的上櫃通常也會一起看交易量」→ 網站把上市＋上櫃加成合計、可以堆疊看
    "turnover_otc": ("上櫃成交金額（億元）", "month", lambda ym: fetch_tpex_turnover_month(ym), "2000-01", "TPEx tradingIndex"),
    "pcr": ("台指選擇權 P/C 比（未平倉 %）", "month", fetch_taifex_pc_month, "2002-01", "TAIFEX pcRatio"),   # 2026-12-04 加
    "margin": ("融資餘額（億元）", "day", fetch_twse_margin_day, "2001-01", "TWSE MI_MARGN"),   # 2026-12-04 加
    # 2026-12-04 Robert：「融資餘額也可以像交易量，預設上市＋上櫃，但又可以選擇單獨上市／上櫃」
    "margin_otc": ("上櫃融資餘額（億元）", "day", lambda d: fetch_tpex_margin_day(d), "2007-01", "TPEx margin balance"),
    # 2026-12-05 Robert：「外資累計買賣超」，三大法人都存（同一次請求就有，之後要加不用從 2004 年重補）
    "inst_foreign": ("外資買賣超（億元）", "day", inst_fetcher("foreign"), "2004-04", "TWSE BFI82U"),
    "inst_trust": ("投信買賣超（億元）", "day", inst_fetcher("trust"), "2004-04", "TWSE BFI82U"),
    "inst_dealer": ("自營商買賣超（億元）", "day", inst_fetcher("dealer"), "2004-04", "TWSE BFI82U"),
    # 2026-12-06 Robert：照建議加「外資台指期未平倉」「美債利差」
    "txf_foreign": ("外資台指期未平倉淨口數（口）", "month", fetch_taifex_fut_month, "2024-01", "TAIFEX futContractsDate"),
    "us_spread": ("美債 10 年減 2 年利差（個百分點）", "month", fetch_treasury_spread_month, "1990-01", "US Treasury yield curve"),
}


INST_CODES = ("inst_foreign", "inst_trust", "inst_dealer")


def fetch_chip(code, mode, fetch_unit, floor, backfill=True):
    first = first_date(code)
    if code in INST_CODES and first:
        # 三個法人從同一天往前補，才能共用同一次請求（2026-12-24 修：12/17 加時間上限後，外資先用完時間，
        # 投信、自營商起點不同、用不到快取，從此卡在 2022-10）。落後的那個補到哪，就從哪裡接著補。
        first = max(filter(None, map(first_date, INST_CODES)))
    if mode == "month":
        recent = [m[:6] for m in month_starts(TWSE_MONTHS_DAILY)]
        start = first[:4] + first[5:7] if first else recent[0]
        older = prev_months(start, CHIP_BACK_MONTHS_OF.get(code, CHIP_BACK_MONTHS), floor.replace("-", "")) if backfill else []
    else:
        today = dt.datetime.now(TPE).date()
        recent = [today - dt.timedelta(days=k) for k in range(9, -1, -1) if (today - dt.timedelta(days=k)).weekday() < 5]
        start = dt.date.fromisoformat(first) if first else recent[0]
        older = prev_weekdays(start, CHIP_BACK_DAYS, floor) if backfill else []
    rows, done, errors = run_backfill(fetch_unit, recent, older)
    back = None if done is None else (f"{done[:4]}-{done[4:]}" if mode == "month" else done.isoformat())
    return rows, back, errors


def fetch_twse_stock(code, months=TWSE_MONTHS):
    """證交所『個股日成交資訊』：每日收盤價。"""
    rows = {}
    for i, ym in enumerate(month_starts(months)):
        if i:
            time.sleep(TWSE_PAUSE)
        js = json.loads(get(f"https://www.twse.com.tw/rwd/zh/afterTrading/STOCK_DAY?date={ym}&stockNo={code}&response=json"))
        if js.get("stat") != "OK":
            continue
        idx = js["fields"].index("收盤價")
        for r in js["data"]:
            try:
                rows[roc_to_date(r[0])] = num(r[idx])
            except ValueError:   # 停牌等情況收盤價是 '--'
                pass
    return rows, "TWSE STOCK_DAY"


# 櫃買中心（2026-11-24 加）：櫃買指數「月查詢」一次一個月，有開高低收，1999 年下半年起；
# 公債殖利率曲線：每天一個 .xls（2005-11 起），取「10年(Year)」那一列＝10 年期指標公債等殖成交量加權平均殖利率。
TPEX = "https://www.tpex.org.tw"
TPEX_INDEX_START = "199906"
TPEX_BOND_START = "200511"
TPEX_PAUSE = 0.5   # 櫃買中心請求間隔（秒）


def tpex_get(path):
    """櫃買中心偶爾直接斷線（2026-11-25 補歷史時遇到）：等 10 秒重試，最多 3 次。"""
    for attempt in range(3):
        try:
            return get(TPEX + path, timeout=60)
        except Exception:
            if attempt == 2:
                raise
            time.sleep(10)


def tpex_json(path):
    j = json.loads(tpex_get(path))
    if "tables" not in j:
        raise ValueError(f"櫃買中心回應：{j.get('stat', j)}")
    return j["tables"][0].get("data", [])


def fetch_tpex_turnover_month(ym):
    """櫃買中心『日成交量值指數』：上櫃股票每日成交金額（等價、零股、盤後定價），仟元換成億元。1999-06 起，一次一個月。"""
    rows = {}
    for r in tpex_json(f"/www/zh-tw/afterTrading/tradingIndex?date={ym[:4]}/{ym[4:6]}/01&response=json"):
        rows[roc_to_date(r[0])] = round(num(r[2]) / 1e5, 2)
    return rows


def fetch_tpex_margin_day(d):
    """櫃買中心『上櫃股票融資融券餘額』：一次一天、925 檔個股明細，表尾 summary 的「融資金(仟元)」那一列是整個上櫃市場的
    融資金額，換成億元。2007-01-02 起才有這一列。回傳格式和 fetch_twse_margin_day 一樣（「前資餘額」更正前一天）。"""
    j = json.loads(tpex_get(f"/www/zh-tw/margin/balance?date={d:%Y/%m/%d}&response=json"))
    t = (j.get("tables") or [{}])[0]
    for r in t.get("summary", []):
        if len(r) > 6 and "融資金" in r[1]:
            return {d.isoformat(): round(num(r[6]) / 1e5, 2), "_prev": round(num(r[2]) / 1e5, 2)}   # 6＝資餘額、2＝前資餘額
    return {}   # 休市（或 2007 年以前）


def fetch_tpex_index(_, months):
    """櫃買指數收盤 {date: close}。months＝往回抓幾個月（含這個月）。"""
    rows = {}
    for ym in month_starts(months):
        for r in tpex_json(f"/www/zh-tw/indexInfo/inx?date={ym[:4]}/{ym[4:6]}/01&response=json"):
            rows[r[0].replace("/", "-")] = num(r[4])
        time.sleep(TPEX_PAUSE)
    return rows, "TPEx 櫃買指數"


def fetch_tpex_bond10y(_, months):
    """台灣 10 年期公債殖利率（%）{date: yield}。已經在 CSV 裡的日子不重抓（每天一個檔，歷史很多）。"""
    sys.path.insert(0, str(Path(__file__).resolve().parent))   # python -I 不會把程式所在資料夾放進搜尋路徑
    from xls_reader import read_sheets
    have = set()
    f = DATA_DIR / "tw10y.csv"
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            have = {r["date"] for r in csv.DictReader(fh)}
    rows, n = {}, 0
    for ym in month_starts(months):
        try:
            files = tpex_json(f"/www/zh-tw/bond/govDaily2?date={ym[:4]}/{ym[4:6]}/01&fileCode=Curve&response=json")
        except ValueError:
            continue   # 那個月沒有資料
        time.sleep(TPEX_PAUSE)
        for roc, xls, _ods in files:
            date = roc_to_date(roc)
            if date in have:
                continue
            try:
                raw = tpex_get(xls)
            except Exception:
                save_csv("tw10y", rows, "TPEx 公債殖利率曲線")   # 重試都失敗：先把讀到的存起來，下次接著抓
                raise
            cells = read_sheets(raw)[0]
            time.sleep(TPEX_PAUSE)
            for (r, c), v in cells.items():
                if isinstance(v, str) and v.startswith("10年"):
                    y = cells.get((r, c + 1))
                    if isinstance(y, float) and 0 < y < 20:
                        rows[date] = round(y, 4)
                    break
            n += 1
            if n % 100 == 0:   # 補歷史要 2 小時：每 100 個檔先存一次，中途停掉下次會從這裡接著跑
                save_csv("tw10y", rows, "TPEx 公債殖利率曲線")
                print(f"     台債 10 年：已讀 {n} 個檔，到 {date}（已存檔）", flush=True)
    return rows, "TPEx 公債殖利率曲線"


# 台指期夜盤（期交所「盤後交易」，2026-11-27 加）：期交所歷史行情下載（POST，Big5 CSV，一次最多一個月，2017-05-15 起有夜盤）。
# 期交所把夜盤記在「隔天」：標成 D 日的盤後＝D-1 15:00 到 D 05:00，也就是 D 日台股開盤前那一場。
# 每天取「近月」合約（到期月份 6 碼裡最小的；週合約 202611W4 這種不算）。漲跌＝期交所官方「漲跌價」（和前一天日盤結算價比）。
TAIFEX_DOWN = "https://www.taifex.com.tw/cht/3/futDataDown"
TAIFEX_NIGHT_START = "201705"


def fetch_taifex_night(months):
    """{date: (夜盤收盤, 官方漲跌點數)}，months＝往回抓幾個月。"""
    import calendar
    out = {}
    today = dt.datetime.now(TPE).date()
    for ym in month_starts(months):
        y, m = int(ym[:4]), int(ym[4:6])
        end = min(dt.date(y, m, calendar.monthrange(y, m)[1]), today)
        body = urllib.parse.urlencode({"down_type": "1", "commodity_id": "TX",
                                       "queryStartDate": f"{y}/{m:02d}/01", "queryEndDate": end.strftime("%Y/%m/%d")}).encode()
        for attempt in range(3):
            try:
                req = urllib.request.Request(TAIFEX_DOWN, data=body, headers=UA)
                with urllib.request.urlopen(req, timeout=90) as r:
                    text = r.read().decode("cp950", "replace")
                break
            except Exception:
                if attempt == 2:
                    raise
                time.sleep(10)
        if not text.startswith("交易日期"):
            raise ValueError(f"期交所 {ym} 回應不是 CSV（可能查詢區間太長或格式改了）")
        best = {}   # date → (到期月份, 收盤, 漲跌)
        for r in csv.reader(text.splitlines()[1:]):
            if len(r) < 18 or r[17].strip() != "盤後" or r[1].strip() != "TX":
                continue
            mon = r[2].strip()
            if not (len(mon) == 6 and mon.isdigit()) or r[6].strip() in ("", "-"):
                continue
            d = r[0].strip().replace("/", "-")
            if d not in best or mon < best[d][0]:
                best[d] = (mon, num(r[6]), num(r[7]) if r[7].strip() not in ("", "-") else 0.0)
        out.update({d: (c, ch) for d, (_, c, ch) in best.items()})
        time.sleep(1)
    return out


def save_taifex_night(rows):
    """data/txn.csv：date,close,source,change（change＝官方漲跌點數，網站用它算「比前一天結算」的漲跌幅）。"""
    f = DATA_DIR / "txn.csv"
    old = {}
    if f.exists():
        with f.open(encoding="utf-8") as fh:
            old = {r["date"]: (float(r["close"]), float(r["change"])) for r in csv.DictReader(fh)}
    old.update(rows)
    with f.open("w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, lineterminator=chr(10))
        w.writerow(["date", "close", "source", "change"])
        for d in sorted(old):
            c, ch = old[d]
            w.writerow([d, f"{c:g}", "TAIFEX 台指期夜盤（近月）", f"{ch:g}"])
    return len(old)


def fetch_yahoo(symbol, full=False):
    """Yahoo Finance chart API（非正式服務，格式可能改）。
    full=True 抓全部歷史。注意：range=max 會被 Yahoo 自動改成每月一筆，所以要用 period1／period2。"""
    q = "period1=0&period2=9999999999" if full else "range=2y"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.request.quote(symbol)}?{q}&interval=1d"
    res = json.loads(get(url, timeout=90))["chart"]["result"][0]
    meta = res["meta"]
    offset = meta.get("gmtoffset", 0)
    closes = res["indicators"]["quote"][0]["close"]
    rows = {}
    for ts, c in zip(res["timestamp"], closes):
        if c is None:
            continue
        d = dt.datetime.fromtimestamp(ts + offset, dt.timezone.utc).date().isoformat()
        rows[d] = round(c, 4)
    # Yahoo 有時候最後一天的日線收盤是空的（2026-11-23 QQQ、NVDA 收盤後幾小時仍是 None），
    # 但 meta 的 regularMarketPrice 已經是收盤價：確定那天已收盤（regularMarketTime ≥ 收盤時間）才補上。
    period = meta.get("currentTradingPeriod", {}).get("regular", {})
    ts_list = res.get("timestamp") or []
    if ts_list and closes and closes[-1] is None and period:
        last_d = dt.datetime.fromtimestamp(ts_list[-1] + offset, dt.timezone.utc).date().isoformat()
        mt, px = meta.get("regularMarketTime", 0), meta.get("regularMarketPrice")
        mt_d = dt.datetime.fromtimestamp(mt + offset, dt.timezone.utc).date().isoformat() if mt else ""
        if px and mt_d == last_d and mt >= period.get("end", 0) and last_d not in rows:
            rows[last_d] = round(px, 4)
    # 盤中還沒收盤的那一根不要（不能把盤中價當收盤）
    if period and time.time() < period.get("end", 0) and rows:
        today_local = dt.datetime.fromtimestamp(period["start"] + offset, dt.timezone.utc).date().isoformat()
        rows.pop(today_local, None)
    return rows, f"Yahoo {symbol}"


def fetch_yahoo_tw(code, full=False):
    """台股的 Yahoo 資料（補早期歷史、證交所連不上時的備案）：修正分割、去掉 Yahoo 混進來的休市日。
    休市日用加權指數（證交所）有沒有那一天判斷；比加權指數最新一天還新的日子照收。"""
    rows, source = fetch_yahoo(BACKFILL[code], full=full)
    if code in SPLIT_FIX:
        start, before, k = SPLIT_FIX[code]
        rows = {d: round(c / k, 4) if d < before else c for d, c in rows.items() if d >= start}
    if code != "taiex":
        days = {d for d, _ in read_series("taiex")}
        if days:
            rows = {d: c for d, c in rows.items() if d in days or d > max(days) or d < min(days)}
    return rows, source


SOURCES = {"twse_index": fetch_twse_index, "twse_stock": fetch_twse_stock, "yahoo": fetch_yahoo,
           "tpex_index": fetch_tpex_index, "tpex_bond10y": fetch_tpex_bond10y}
TPEX_FULL = {"tpex_index": TPEX_INDEX_START, "tpex_bond10y": TPEX_BOND_START}   # 櫃買中心：全部歷史從這個月開始


# 國發會「景氣指標及燈號」（政府資料開放平台 dataset 6099，每月一筆、1984 年起有燈號）。
# 國發會自己的網站 index.ndc.gov.tw 擋程式（403），所以用開放平台的 ZIP。下載網址每次從平台查，查不到用這個。
NDC_DATASET = "https://data.gov.tw/api/v2/rest/dataset/6099"
NDC_ZIP_FALLBACK = ("https://ws.ndc.gov.tw/Download.ashx?u=LzAwMS9hZG1pbmlzdHJhdG9yLzEwL3JlbGZpbGUvNTc4MS82MzkyL2VhMjM1YmQ5LWQwNTItNGE2OS1hYmZjLWQ1Yzc4NWQzZDBlMi56aXA%3d"
                    "&n=5pmv5rCj5oyH5qiZ5Y%2bK54eI6JmfLnppcA%3d%3d&icon=.zip")
NDC_FILE = "景氣指標與燈號.csv"
NDC_LIGHTS = {"藍", "黃藍", "綠", "黃紅", "紅"}


def fetch_ndc():
    """回傳 [(月份 'YYYY-MM', 分數或 '', 燈號或 '', 領先指標不含趨勢, 同時指標不含趨勢)]。
    國發會每月會回頭修正舊資料，所以每次整份覆蓋。"""
    import io, zipfile
    url = NDC_ZIP_FALLBACK
    try:
        for d in json.loads(get(NDC_DATASET))["result"].get("distribution", []):
            if d.get("resourceDownloadUrl", "").lower().endswith("zip") or d.get("resourceFormat") == "ZIP":
                url = d["resourceDownloadUrl"]
                break
    except Exception:
        pass
    z = zipfile.ZipFile(io.BytesIO(get(url, timeout=90)))
    name = next(n for n in z.namelist() if n.split("/")[-1] == NDC_FILE)   # 不能用 endswith：會抓到 schema-景氣指標與燈號.csv
    out = []
    for r in csv.DictReader(io.StringIO(z.read(name).decode("utf-8-sig"))):
        ym = r["Date"].strip()
        if not re.fullmatch(r"\d{6}", ym):
            continue
        score, light = r["景氣對策信號綜合分數"].strip(), r["景氣對策信號"].strip()
        if not score.isdigit() or light not in NDC_LIGHTS:
            score, light = "", ""
        lead, coin = r["領先指標不含趨勢指數"].strip(), r["同時指標不含趨勢指數"].strip()
        out.append((f"{ym[:4]}-{ym[4:]}", score, light,
                    f"{float(lead):.2f}" if lead else "", f"{float(coin):.2f}" if coin else ""))
    if not any(s for _, s, *_ in out):
        raise ValueError("ZIP 裡找不到燈號資料")
    return out


def save_ndc(rows):
    with (DATA_DIR / "ndc_signal.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["month", "score", "light", "leading", "coincident"])
        w.writerows(rows)


# 標普 500 本益比（2026-12-24 Robert：改自動抓；multpl.com 從 11/24 起連不上，它的盈餘本來就來自 Shiller 教授的資料）
# Shiller（耶魯大學）的 ie_data.xls：1871 年起每月股價平均、過去 12 個月盈餘。檔案網址帶版本號，每次從官網首頁找；
# 版本沒變就不重新下載（檔案 1.6 MB），用上次存的 data/spx_shiller.csv。
SHILLER_HOME = "https://shillerdata.com/"
SHILLER_CSV = "spx_shiller.csv"   # date,price,eps,ver
SHILLER_STALE_DAYS = 240          # 最新一筆盈餘超過這麼多天沒更新，就不再往後估（寧可顯示停在哪天）


def read_shiller():
    """上次存的 Shiller 資料 → ([(月份第一天, 股價, 盈餘)], 版本)"""
    path = DATA_DIR / SHILLER_CSV
    if not path.exists():
        return [], ""
    with path.open(encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    return [(r["date"], float(r["price"]), float(r["eps"])) for r in rows], rows[-1]["ver"] if rows else ""


def fetch_shiller():
    """官網有新版就下載、存檔；回傳同 read_shiller() 的資料。只收有盈餘的月份。"""
    page = get(SHILLER_HOME).decode("utf-8", "replace")
    m = re.search(r"//img1\.wsimg\.com/[\w./%-]+/ie_data\.xls(?:\?ver=(\d+))?", page)
    if not m:
        raise ValueError("shillerdata.com 首頁找不到 ie_data.xls，網頁可能改了")
    rows, ver = read_shiller()
    new_ver = m.group(1) or ""
    if rows and new_ver and new_ver == ver:
        return rows
    sys.path.insert(0, str(Path(__file__).resolve().parent))   # python -I 不會把程式所在資料夾放進搜尋路徑
    from xls_reader import read_sheets
    out = []
    for sh in read_sheets(get("https:" + m.group(0), timeout=90)):
        if [sh.get((7, c)) for c in range(4)] != ["Date", "P", "D", "E"]:
            continue
        for r in range(8, max(k[0] for k in sh) + 1):
            d, p, e = sh.get((r, 0)), sh.get((r, 1)), sh.get((r, 3))
            if all(isinstance(x, (int, float)) for x in (d, p, e)) and p > 0 and e > 0:
                out.append((f"{int(d):04d}-{round((d - int(d)) * 100):02d}-01", p, e))   # 2026.1＝10 月
    if len(out) < 1800 or [r[0] for r in out] != sorted({r[0] for r in out}):
        raise ValueError(f"Shiller 表格只讀到 {len(out)} 個月，格式可能改了")
    with (DATA_DIR / SHILLER_CSV).open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "price", "eps", "ver"])
        for d, p, e in out:
            w.writerow([d, f"{p:.2f}", f"{e:.4f}", new_ver])
    return out


def build_spx_pe(rows):
    """本益比＝當月平均股價 ÷ 過去 12 個月盈餘。盈餘還沒公布的月份，先用最近一次的盈餘除我們自己抓的標普 500 收盤
    （過去的月份用月平均、這個月用最新收盤），來源標「估計」。回傳 [(日期, 本益比, 是否估計)]。"""
    out = [(d, p / e, False) for d, p, e in rows]
    last_d, _, eps = rows[-1]
    spx = read_series("spx")
    if (dt.date.fromisoformat(spx[-1][0]) - dt.date.fromisoformat(last_d)).days > SHILLER_STALE_DAYS:
        return out
    months = {}
    for d, c in spx:
        if d[:7] > last_d[:7]:
            months.setdefault(d[:7], []).append((d, c))
    for ym in sorted(months):
        if ym == spx[-1][0][:7]:
            out.append((spx[-1][0], spx[-1][1] / eps, True))
        else:
            out.append((f"{ym}-01", sum(c for _, c in months[ym]) / len(months[ym]) / eps, True))
    return out


def read_series(code):
    """data/<代號>.csv → [(日期, 數字)]，舊到新。"""
    path = DATA_DIR / f"{code}.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [(r["date"], float(r["close"])) for r in csv.DictReader(f) if r["close"]]


def write_series(code, rows, source):
    """整份重寫（本益比會隨財報修正，不能只 append）。"""
    with (DATA_DIR / f"{code}.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "close", "source"])
        for d, v in rows:
            w.writerow([d, f"{v:.2f}", source])


def asof(series):
    """回傳函式 at(日期, 最多往前幾天) → 那天或之前最近一天的數字（太久沒有就 None）。series 舊到新。"""
    import bisect
    ds = [d for d, _ in series]

    def at(d, max_days=10):
        i = bisect.bisect_right(ds, d) - 1
        if i < 0:
            return None
        if (dt.date.fromisoformat(d) - dt.date.fromisoformat(ds[i])).days > max_days:
            return None
        return series[i][1]
    return at


def fetch_splits(symbol):
    """Yahoo 的股票分割紀錄 → [(日期, 倍數)]。Yahoo 的收盤價已經照分割調整過，EPS 也要跟著調。"""
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1=0&period2=9999999999&interval=1mo&events=split"
    res = json.loads(get(url, timeout=60))["chart"]["result"][0]
    out = []
    for s in (res.get("events") or {}).get("splits", {}).values():
        d = dt.datetime.fromtimestamp(s["date"], dt.timezone.utc).date().isoformat()
        out.append((d, s["numerator"] / s["denominator"]))
    return sorted(out)


def sec_ttm_eps(cik, splits):
    """SEC 財報的稀釋 EPS → [(公布日, 近四季 EPS)]，公布日舊到新。
    每一季取「第一次公布」那份（後來的財報會重述舊數字，但當時大家看到的是第一次那份）；
    數字照「公布之後」發生的股票分割除回去，和 Yahoo 調整過的股價同一個基準。
    第四季財報只有全年數字：第四季＝全年 − 前三季。"""
    facts = json.loads(get(SEC_URL.format(cik), timeout=60))["units"]["USD/shares"]
    first = {}   # (start, end) → 第一次公布的那筆
    for x in facts:
        if "start" not in x:
            continue
        k = (x["start"], x["end"])
        if k not in first or x["filed"] < first[k]["filed"]:
            first[k] = x

    def adj(x):
        f = 1.0
        for d, r in splits:
            if d > x["filed"]:
                f *= r
        return x["val"] / f

    days = lambda a, b: (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days
    q = {}   # 季末 → (EPS, 公布日)
    for (s, e), x in first.items():
        if 80 <= days(s, e) <= 100:
            q[e] = (adj(x), x["filed"])
    for (s, e), x in first.items():   # 第四季
        if 350 <= days(s, e) <= 380 and e not in q:
            inside = [k for k in q if s < k < e]
            if len(inside) == 3:
                q[e] = (adj(x) - sum(q[k][0] for k in inside), x["filed"])
    ends = sorted(q)
    out = []
    for i in range(3, len(ends)):
        four = ends[i - 3:i + 1]
        if all(80 <= days(a, b) <= 100 for a, b in zip(four, four[1:])):
            out.append((max(q[k][1] for k in four), sum(q[k][0] for k in four)))
    return sorted(out)


def build_sec_pe(code, price_code, symbol, cik):
    """每天本益比＝收盤 ÷ 當天已公布的近四季 EPS；EPS ≤ 0（虧損）那段不算（和證交所一樣留空）。"""
    ttm = sec_ttm_eps(cik, fetch_splits(symbol))
    eps_at = asof(ttm)
    rows = []
    for d, c in read_series(price_code):
        e = eps_at(d, max_days=200)   # 財報一季一次；超過 200 天沒新財報就不算
        if e and e > 0:
            rows.append((d, c / e))
    if not rows:
        raise ValueError("算不出本益比")
    write_series(code, rows, "SEC EDGAR 近四季稀釋 EPS")
    return rows


def build_tsm_pe():
    """台積電 ADR 本益比：用證交所的台積電本益比反推每股盈餘（新台幣）× 5 ÷ 美元兌台幣匯率 → 每股 ADR 盈餘（美元）。"""
    p2330, pe2330, fx = asof(read_series("2330")), asof(read_series("2330_pe")), asof(read_series("usdtwd"))
    rows = []
    for d, c in read_series("tsm"):
        p, pe, r = p2330(d), pe2330(d), fx(d)
        if p and pe and pe > 0 and r:
            rows.append((d, c / (p / pe * ADR_RATIO / r)))
    if not rows:
        raise ValueError("算不出本益比")
    write_series("tsm_pe", rows, "證交所台積電本益比換算")
    return rows


def save_spx_pe(rows):
    with (DATA_DIR / "spx_pe.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")   # 統一 LF，和其他 CSV 一樣
        w.writerow(["date", "close", "source"])
        for d, v, est in rows:
            w.writerow([d, f"{v:.2f}", "Shiller 估計" if est else "Shiller"])


# ---------- 政策事件：聯準會升降息（2026-11-23，點子清單第四節第 6 點的做法 ①） ----------
# 來源是聯準會自己的利率變動表（2003 年起），不是新聞：只有日期、幅度、目標區間這些客觀數字，中文用固定句型，不用翻譯。
# 表上的日期是「生效日」：2008 年起通常是宣布的隔天，更早是宣布當天。所以依序試前一天、當天，
#   哪天的聲明稿網址存在，就用那天當事件日（市場是在宣布那天反應）；都找不到就用生效日、連到利率表。
FED_TABLE = "https://www.federalreserve.gov/monetarypolicy/openmarket.htm"
FED_STATEMENT = "https://www.federalreserve.gov/newsevents/pressreleases/monetary{}{}.htm"
FED_OLD = "https://www.federalreserve.gov/boarddocs/press/monetary/{}/{}/default.htm"
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
          "September", "October", "November", "December"]


def url_ok(url):
    try:
        req = urllib.request.Request(url, headers=UA, method="HEAD")
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status == 200
    except Exception:
        return False


def fed_frac(x):
    """4.25 → '4-1/4'、0.25 → '1/4'、1.00 → '1'：聲明稿寫利率的方式"""
    w, r = divmod(round(float(x) * 8), 8)
    part = {0: "", 1: "1/8", 2: "1/4", 3: "3/8", 4: "1/2", 5: "5/8", 6: "3/4", 7: "7/8"}[r]
    return f"{w}-{part}" if w and part else (part or str(w))


def says_level(url, level):
    """聲明稿真的寫了這次的利率水準才算（同一天可能有別的貨幣政策新聞稿，只看網址存不存在會認錯）。"""
    try:
        text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", get(url, timeout=20).decode("utf-8", "replace")))
    except Exception:
        return False
    text = re.sub("[‐‑‒–]", "-", text)   # 有些聲明稿用不換行連字號（U+2011），看起來一樣、字元不同
    a, _, b = level.partition("-")
    need = f"{fed_frac(a)} to {fed_frac(b)} percent" if b else f"{fed_frac(a)} percent"
    return "federal funds rate" in text and need in text


def fed_text(inc, dec, level):
    """'25','0','5.25-5.50' → '聯準會升息 0.25 個百分點（1 碼），目標區間 5.25–5.50%'"""
    bp = dec if dec not in ("0", "...") else inc
    lo, _, hi = bp.partition("-")
    pp = lambda b: f"{int(b) / 100:g}"
    size = f"{pp(lo)}～{pp(hi)} 個百分點" if hi else f"{pp(lo)} 個百分點（{int(lo) // 25} 碼）"
    word = "降息" if dec not in ("0", "...") else "升息"
    a, _, b = level.partition("-")
    lv = f"目標區間 {a}–{b}%" if b else f"目標利率 {a}%"
    return f"聯準會{word} {size}，{lv}"


def fetch_fed_events():
    """回傳 [(事件日, 生效日, 說明, 網址)]，舊到新。"""
    page = get(FED_TABLE).decode("utf-8")
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page)).replace("&nbsp;", " ").replace("\xa0", " ")
    parts = re.split(r"(\d{4}) Date Increase Decrease Level \(%\)", text)
    old = {}
    f = DATA_DIR / "events_fed.csv"
    if f.exists():   # 已經查過的聲明稿網址沿用，不用每天重問聯準會網站
        with f.open(encoding="utf-8") as fh:
            old = {r["effective"]: (r["date"], r["url"]) for r in csv.DictReader(fh)}
    out = []
    for year, body in zip(parts[1::2], parts[2::2]):
        body = body.split("Back to year navigation")[0]
        for mon, day, inc, dec, level in re.findall(
                r"(" + "|".join(MONTHS) + r") (\d{1,2})\s*\*?\s+(\S+)\s+(\S+)\s+(\d[\d.]*(?:-[\d.]+)?)", body):
            eff = dt.date(int(year), MONTHS.index(mon) + 1, int(day))
            if eff.isoformat() in old:
                date, url = old[eff.isoformat()]
            else:
                date, url = eff.isoformat(), FED_TABLE
                for cand in (eff - dt.timedelta(days=1), eff):
                    ymd = cand.strftime("%Y%m%d")
                    urls = [FED_STATEMENT.format(ymd, x) for x in "ab"] + [FED_OLD.format(cand.year, ymd)]   # 2006 年以前在舊網址
                    hit = next((u for u in urls if says_level(u, level)), None)
                    if hit:
                        date, url = cand.isoformat(), hit
                        break
            out.append((date, eff.isoformat(), fed_text(inc, dec, level), url))
    if len(out) < 40:
        raise ValueError(f"聯準會利率表只解析出 {len(out)} 筆，格式可能改了")
    return sorted(out)


def save_fed_events(rows):
    with (DATA_DIR / "events_fed.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "effective", "market", "text", "url"])
        for d, eff, t, u in rows:
            w.writerow([d, eff, "全部", t, u])


# 台灣央行理監事會（政策事件，2026-11-24）：央行網站「理監事會議決議」列表 → 每則決議新聞稿 → 找重貼現率那一句。
# 只認「各調升／調降 X 個百分點 … 調整為／降為／提高至 Y%」和「維持」，判斷不出來的就略過（不硬猜）。
# 2001 年以前的新聞稿用中文數字（四．六二五％），先換成阿拉伯數字再找。
CBC_BASE = "https://www.cbc.gov.tw"
CBC_LIST = CBC_BASE + "/tw/lp-357-1-{}-20.html"
CBC_DIGITS = str.maketrans({**{c: str(i) for i, c in enumerate("〇一二三四五六七八九")},
                            **{c: str(i) for i, c in enumerate("０１２３４５６７８９")},
                            "○": "0", "．": ".", "‧": ".", "﹪": "%", "％": "%"})


def cbc_bp_text(pp):
    """0.125 → '0.125 個百分點（半碼）'；0.25 → '（1 碼）'"""
    q = round(float(pp) / 0.25, 3)
    size = "半碼" if q == 0.5 else f"{q:g} 碼"
    return f"{float(pp):g} 個百分點（{size}）"


def cbc_decision(url):
    """回傳 ('升息'／'降息'／'維持'／'', 中文說明)。"""
    t = get(url, timeout=60).decode("utf-8", "replace")
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).replace("&nbsp;", " ").translate(CBC_DIGITS)
    t = re.sub(r"(\d) +(?=[\d.%])|(?<=[\d.]) +(?=%)", r"\1", t)   # 「0.125 個」「2.00 ％」中間的空白
    for s in re.findall(r"[^。]*重貼現率[^。]*。", t):
        if "聯邦" in s or "FED" in s.upper():   # 講聯準會的句子不算
            continue
        m = re.search(r"(調升|調高|提高|調降|降低)[^。%]*?(\d+(?:\.\d+)?)\s*個?百分\s*點", s) or \
            re.search(r"(調升|調高|提高|調降|降低)重貼現率[^。]*?各(\d+(?:\.\d+)?)個?百分點", s)
        if m:
            new = re.search(r"(?:調整後分別為|調整為|降為|提高至|調降為)\s*(?:年息)?\s*(\d+(?:\.\d+)?)\s*%", s)
            if not new:
                continue
            word = "降息" if "降" in m.group(1) else "升息"
            return word, f"台灣央行{word} {cbc_bp_text(m.group(2))}，重貼現率 {float(new.group(1)):g}%"
        keep = re.search(r"維持[^。]*?年[息率]\s*(\d+(?:\.\d+)?)\s*%|維持[^。]*?年[息率][^。]*?為\s*(\d+(?:\.\d+)?)\s*%"
                         r"|年[息率]\s*(\d+(?:\.\d+)?)\s*%[^。]*?不變|維持[^。]*?分別為年[息率]\s*(\d+(?:\.\d+)?)\s*%", s)
        if keep and ("維持" in s or "不予調整" in s or "不變" in s):
            lv = next(g for g in keep.groups() if g)
            return "維持", f"台灣央行利率不變，重貼現率 {float(lv):g}%"
    return "", ""


def fetch_cbc_events(full=False):
    """回傳 [(日期, 結果, 說明, 網址)]，舊到新。平常只看列表第 1 頁，新的才去讀新聞稿；CSV 不存在或 full 時翻完全部。"""
    f = DATA_DIR / "events_cbc.csv"
    old = {}
    if f.exists() and not full:
        with f.open(encoding="utf-8") as fh:
            old = {r["url"]: (r["date"], r["kind"], r["text"]) for r in csv.DictReader(fh)}
    seen, items = set(), []
    for p in range(1, 60 if (full or not old) else 2):
        page = get(CBC_LIST.format(p), timeout=60).decode("utf-8", "replace")
        got = re.findall(r'<time>(\d{4}-\d{2}-\d{2})</time><a href="(/tw/cp-357-[^"]+)" title="([^"]+)"', page)
        new = [g for g in got if g[1] not in seen]
        if not new:   # 翻過最後一頁，網站會一直回最後一頁
            break
        for d, href, title in new:
            seen.add(href)
            if "決議" in title and "議事錄" not in title and "不動產" not in title and "審慎措施" not in title:
                items.append((d, CBC_BASE + href))
        time.sleep(0.3)
    out = dict(old)
    for d, url in items:
        if url in out:
            continue
        kind, text = cbc_decision(url)
        out[url] = (d, kind, text)
        time.sleep(0.3)
    rows = sorted((d, k, t, u) for u, (d, k, t) in out.items())
    if sum(1 for r in rows if r[1]) < 20 and (full or not old):
        raise ValueError(f"央行決議只解析出 {sum(1 for r in rows if r[1])} 筆，格式可能改了")
    return rows


def save_cbc_events(rows):
    with (DATA_DIR / "events_cbc.csv").open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["date", "kind", "market", "text", "url"])
        for d, k, t, u in rows:
            w.writerow([d, k, "台股", t, u])


def save_csv(code, rows, source):
    path = DATA_DIR / f"{code}.csv"
    old = {}
    if path.exists():   # 保留舊資料，新抓到的同一天覆蓋
        with path.open(encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                old[r["date"]] = (r["close"], r["source"])
    for d, c in rows.items():
        old[d] = (c, source)
    for d, v in MISSING_DAYS.get(code, {}).items():
        old.setdefault(d, v)
    for d in GHOST_DAYS.get(code, ()):
        old.pop(d, None)
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")   # 統一 LF：Linux（GitHub）和 Windows 寫出來一樣
        w.writerow(["date", "close", "source"])
        for d in sorted(old):
            w.writerow([d, *old[d]])
    return len(old)


def count_rows(code):
    path = DATA_DIR / f"{code}.csv"
    if not path.exists():
        return 0
    with path.open(encoding="utf-8") as f:
        return sum(1 for _ in f) - 1


def log(where, code, source, status, last_date, rows, note=""):
    path = DATA_DIR / "fetch_log.csv"
    new = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")   # 統一 LF：Linux（GitHub）和 Windows 寫出來一樣
        if new:
            w.writerow(["run_at", "where", "indicator", "source", "status", "last_date", "rows", "note"])
        where = where if where == "GitHub Actions" else "本機"   # 不記實際地點
        w.writerow([dt.datetime.now(TPE).strftime("%Y-%m-%d %H:%M:%S"), where, code, source, status, last_date, rows, note])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--where", default="本機", help="在哪裡跑：本機（預設）或 GitHub Actions")
    ap.add_argument("--only", nargs="*", help="只抓這幾個代號（測試用）")
    ap.add_argument("--full", action="store_true", help="重抓全部歷史（第一次會自動做）")
    ap.add_argument("--no-backfill", action="store_true", help="台股籌碼只抓近期、不往前補歷史（寄信前的更新用）")
    args = ap.parse_args()
    DATA_DIR.mkdir(exist_ok=True)

    ok = 0
    for code, (name, kind, param) in INDICATORS.items():
        if args.only and code not in args.only:
            continue
        full = args.full or count_rows(code) < FULL_THRESHOLD
        try:
            if full and code in BACKFILL:   # 台股：先用 Yahoo 補早期歷史，下面證交所再覆蓋近期
                hist, hsrc = fetch_yahoo_tw(code, full=True)
                save_csv(code, hist, hsrc)
                print(f"     {name:<18} 歷史補到 {min(hist)}（{hsrc}）")
            if kind == "yahoo":
                rows, source = fetch_yahoo(param, full=full)
            elif kind in TPEX_FULL:   # 櫃買中心：沒有備案來源，失敗就記 FAIL
                rows, source = SOURCES[kind](param, months_since(TPEX_FULL[kind]) if full else TWSE_MONTHS_DAILY)
                if not rows and kind == "tpex_bond10y" and not full:   # 沒有新檔也記一筆 OK，看得出有跑（2026-11-27）
                    total = count_rows(code)
                    with (DATA_DIR / f"{code}.csv").open(encoding="utf-8") as fh:
                        last = list(csv.DictReader(fh))[-1]["date"]
                    log(args.where, code, source, "OK", last, total, "沒有新的日子")
                    print(f"OK   {name:<18} 沒有新的日子，最新仍是 {last}")
                    ok += 1
                    continue
            else:
                try:
                    rows, source = SOURCES[kind](param, TWSE_MONTHS if full else TWSE_MONTHS_DAILY)
                except Exception as e:   # 證交所被擋（例如 GitHub 的美國機器）→ 改用 Yahoo 備案
                    print(f"     {name:<18} 證交所失敗（{e!r}"[:120] + "），改用 Yahoo 備案")
                    log(args.where, code, kind, "FAIL", "", 0, repr(e)[:200])
                    rows, source = fetch_yahoo_tw(code)
            if not rows:
                raise ValueError("回傳沒有資料")
            total = save_csv(code, rows, source)
            last = max(rows)
            log(args.where, code, source, "OK", last, total)
            print(f"OK   {name:<18} 最新 {last}  {rows[last]}  （共 {total} 天）")
            ok += 1
        except Exception as e:
            log(args.where, code, kind, "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {name:<18} {e!r}"[:200])

    for code, (name, stock) in PE_SERIES.items():
        if args.only and code not in args.only:
            continue
        full = args.full or count_rows(code) < FULL_THRESHOLD
        try:
            if full:
                print(f"     {name:<18} 補歷史（{PE_START[:4]} 年起每月一次、間隔 {TWSE_PAUSE} 秒，"
                      f"約 {months_since(PE_START) * (TWSE_PAUSE + 3) // 60} 分鐘）…")
            rows, source = fetch_twse_pe(stock, months_since(PE_START) if full else TWSE_MONTHS_DAILY)
            if not rows:
                raise ValueError("回傳沒有資料")
            total = save_csv(code, rows, source)
            last = max(rows)
            log(args.where, code, source, "OK", last, total)
            print(f"OK   {name:<18} 最新 {last}  {rows[last]}  （共 {total} 天）")
            ok += 1
        except Exception as e:
            log(args.where, code, "twse_pe", "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {name:<18} {e!r}"[:200])

    derived = [(c, n, lambda c=c, p=p, s=s, k=k: build_sec_pe(c, p, s, k), "SEC EDGAR") for c, (n, p, s, k) in SEC_PE.items()]
    derived.append(("tsm_pe", "台積電 ADR 本益比", build_tsm_pe, "證交所換算"))
    for code, name, make, source in derived:   # 美股個股本益比（2026-12-11）：用上面剛抓好的股價算
        if args.only and code not in args.only:
            continue
        try:
            rows = make()
            log(args.where, code, source, "OK", rows[-1][0], len(rows))
            print(f"OK   {name:<18} 最新 {rows[-1][0]}  {rows[-1][1]:.2f}  （共 {len(rows)} 天）")
            ok += 1
        except Exception as e:
            log(args.where, code, source, "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {name:<18} {e!r}"[:200])

    for code, (name, mode, fetch_unit, floor, source) in CHIPS.items():   # 台股籌碼：近期＋慢慢補歷史
        if args.only and code not in args.only:
            continue
        try:
            rows, back, errors = fetch_chip(code, mode, fetch_unit, floor, backfill=not args.no_backfill)
            if not rows:
                raise ValueError("回傳沒有資料")
            total = save_csv(code, rows, source)
            last = max(rows)
            first = first_date(code)
            note = (f"歷史補到 {back}" if back else "歷史已補完" if first and first[:7] <= floor
                    else "這次不補歷史" if args.no_backfill else f"這次沒有往前補（最早 {first}）")
            if errors:
                note += f"；有 {len(errors)} 次沒抓到：{errors[0]}"
            log(args.where, code, source, "OK", last, total, note)
            print(f"OK   {name:<18} 最新 {last}  {rows[last]}  （共 {total} 天，{note}）")
            ok += 1
        except Exception as e:
            log(args.where, code, source, "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {name:<18} {e!r}"[:200])

    if not args.only or "spx_pe" in args.only:   # 標普 500 本益比（Shiller 每月盈餘）
        try:
            note = ""
            try:
                base = fetch_shiller()
            except Exception as e:   # 官網暫時連不上：盈餘一個月才更新一次，先用上次存的
                base, _ = read_shiller()
                if not base:
                    raise
                note = f"；官網這次沒抓到，用上次存的盈餘：{e!r}"[:160]
            rows = build_spx_pe(base)
            save_spx_pe(rows)
            log(args.where, "spx_pe", "shillerdata.com", "OK", rows[-1][0], len(rows), f"盈餘到 {base[-1][0][:7]}{note}")
            print(f"OK   {'標普 500 本益比':<18} 最新 {rows[-1][0]}  {rows[-1][1]:.2f}  （共 {len(rows)} 個月，盈餘到 {base[-1][0][:7]}{note}）")
            ok += 1
        except Exception as e:
            log(args.where, "spx_pe", "shillerdata.com", "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {'標普 500 本益比':<18} {e!r}"[:200])

    if not args.only or "events_fed" in args.only:   # 政策事件：聯準會升降息
        try:
            rows = fetch_fed_events()
            save_fed_events(rows)
            linked = sum(1 for r in rows if r[3] != FED_TABLE)
            log(args.where, "events_fed", "federalreserve.gov", "OK", rows[-1][0], len(rows), f"{linked} 筆連到聲明稿")
            print(f"OK   {'聯準會升降息':<18} 最新 {rows[-1][0]}  {rows[-1][2]}  （共 {len(rows)} 次，{linked} 次連到聲明稿）")
            ok += 1
        except Exception as e:
            log(args.where, "events_fed", "federalreserve.gov", "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {'聯準會升降息':<18} {e!r}"[:200])

    if not args.only or "txn" in args.only:   # 台指期夜盤（期交所）
        try:
            full = args.full or count_rows("txn") < FULL_THRESHOLD
            rows = fetch_taifex_night(months_since(TAIFEX_NIGHT_START) if full else TWSE_MONTHS_DAILY)
            if not rows:
                raise ValueError("期交所沒有回傳夜盤資料")
            total = save_taifex_night(rows)
            last = max(rows)
            log(args.where, "txn", "TAIFEX futDataDown", "OK", last, total)
            print(f"OK   {'台指期夜盤':<18} 最新 {last}  {rows[last][0]:g}（{rows[last][1]:+g}）  （共 {total} 天）")
            ok += 1
        except Exception as e:
            log(args.where, "txn", "TAIFEX futDataDown", "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {'台指期夜盤':<18} {e!r}"[:200])

    if not args.only or "events_cbc" in args.only:   # 政策事件：台灣央行理監事會
        try:
            rows = fetch_cbc_events(full=args.full)
            save_cbc_events(rows)
            chg = [r for r in rows if r[1] in ("升息", "降息")]
            log(args.where, "events_cbc", "cbc.gov.tw", "OK", rows[-1][0], len(rows),
                f"升降息 {len(chg)} 次、維持 {sum(1 for r in rows if r[1] == '維持')} 次")
            print(f"OK   {'台灣央行理監事會':<18} 最新 {rows[-1][0]}  {rows[-1][2] or '（判斷不出結果）'}  （共 {len(rows)} 則，升降息 {len(chg)} 次）")
            ok += 1
        except Exception as e:
            log(args.where, "events_cbc", "cbc.gov.tw", "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {'台灣央行理監事會':<18} {e!r}"[:200])

    if not args.only or "ndc_signal" in args.only:   # 國發會景氣燈號（每月）
        try:
            rows = fetch_ndc()
            save_ndc(rows)
            last = [r for r in rows if r[1]][-1]
            log(args.where, "ndc_signal", "data.gov.tw 6099", "OK", last[0], len(rows))
            print(f"OK   {'國發會景氣燈號':<18} 最新 {last[0]}  {last[1]} 分 {last[2]}  （共 {len(rows)} 個月）")
            ok += 1
        except Exception as e:
            log(args.where, "ndc_signal", "data.gov.tw 6099", "FAIL", "", 0, repr(e)[:200])
            print(f"FAIL {'國發會景氣燈號':<18} {e!r}"[:200])
    print(f"\n完成：{ok} 個成功。紀錄在 data/fetch_log.csv")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
