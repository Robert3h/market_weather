"""四季（2026-12-26）：台灣、美國的股市現在在哪一季。大字講「今天」的天氣，這裡講「這幾個月」的季節。

規則台美一樣、只看每天收盤價，門檻是大家聽過的說法（跌 10%＝修正、跌 20%＝熊市）：
  夏→秋  從高點跌 10%            秋→冬  從高點跌 20%
  冬→春  從冬天的低點漲 20%       春、秋→夏  收盤創一年（240 個交易日）新高
  春→冬  從春天的高點又跌 20%，或跌破冬天的低點
這裡只管「現在在哪一季」；接下來的機率在 season_forecast.py。查證和試算（含試過但不用的兩種算法）：進度與下一步紀錄/四季_查證與試算_20261225.md
只用 Python 內建功能；由 build_site.py 呼叫。
"""
import statistics

NAMES = "春夏秋冬"
SPRING, SUMMER, AUTUMN, WINTER = range(4)
YEAR = 240          # 一年約 240 個交易日（和年線一樣）
FALL, BEAR, REBOUND = 0.10, 0.20, 0.20
MIN_HISTORY = 750   # 佐證項目至少要有約 3 年資料，才拿來和自己比


def step(p, season, hi, lo, new_high):
    """昨天的（季節、這一輪高點、冬天低點）＋今天的收盤 p → 今天的。new_high＝今天創一年新高。
    換季規則只寫在這裡：現在的季節（walk）和預測（season_forecast.py）用同一套"""
    if season == SUMMER:
        hi = max(hi, p)
        if p <= hi * (1 - BEAR):
            return WINTER, hi, p
        if p <= hi * (1 - FALL):
            return AUTUMN, hi, lo
    elif season == AUTUMN:
        if p <= hi * (1 - BEAR):
            return WINTER, hi, p
        if new_high:
            return SUMMER, p, lo
    elif season == WINTER:
        lo = min(lo, p)
        if p >= lo * (1 + REBOUND):
            return SPRING, p, lo
    else:
        hi = max(hi, p)
        if p < lo or p <= hi * (1 - BEAR):
            return WINTER, hi, min(lo, p)
        if new_high:
            return SUMMER, p, lo
    return season, hi, lo


def track(ps):
    """每天收盤後的（季節、這一輪高點、冬天低點）。前 240 天沒有一年高點可比，是 None。只用當天以前的資料"""
    if len(ps) <= YEAR:
        return [None] * len(ps)
    top = max(ps[:YEAR])
    out, now = [None] * YEAR, (SUMMER, top, top)
    for i in range(YEAR, len(ps)):
        now = step(ps[i], *now, ps[i] >= max(ps[i - YEAR:i]))
        out.append(now)
    return out


def doors(ps):
    """換季還差多少：最新一天收盤後，下一次收盤到哪個價位會換到哪一季 → [(季節, 價位)]。和 step 同一套門檻，不是預測"""
    season, hi, lo = track(ps)[-1]
    year = max(ps[-YEAR:])
    return {SUMMER: [(AUTUMN, hi * (1 - FALL))], AUTUMN: [(SUMMER, year), (WINTER, hi * (1 - BEAR))],
            WINTER: [(SPRING, lo * (1 + REBOUND))], SPRING: [(SUMMER, year), (WINTER, max(lo, hi * (1 - BEAR)))]}[season]


def walk(s):
    """s＝[(日期, 收盤)] → 每一天的季節（前 240 天是 None），和每次換季的原因 {第幾天: 原因}"""
    ps = [p for _, p in s]
    days, why, old = track(ps), {}, (SUMMER, 0, 0)
    for i, now in enumerate(days):
        if now is None:
            continue
        if now[0] != old[0]:
            why[i] = "" if (old[0], now[0]) != (SPRING, WINTER) else "跌破冬天的低點" if ps[i] < old[2] else "從春天的高點又跌 20%"
        old = now
    return [now and now[0] for now in days], why


def spells(states):
    """連在一起的同一季 → [(季節, 開始第幾天, 結束第幾天)]"""
    out = []
    for i, x in enumerate(states):
        if x is None:
            continue
        if out and out[-1][0] == x:
            out[-1][2] = i
        else:
            out.append([x, i, i])
    return out


def after_a_year(s, states, season=None, days=250):
    """某一季的每一天，往後約一年的平均漲跌（%）；season=None 是全部日子"""
    r = [s[i + days][1] / s[i][1] - 1 for i in range(len(s) - days) if states[i] is not None and season in (None, states[i])]
    return statistics.mean(r) * 100 if r else None


def ma_gap(s, n=YEAR):
    """每天收盤離年線多遠（%）"""
    ps, out, run = [p for _, p in s], [], 0.0
    for i, p in enumerate(ps):
        run += p - (ps[i - n] if i >= n else 0)
        if i >= n - 1:
            out.append((p / (run / n) - 1) * 100)
    return out


def shake(s, n=60):
    """近 60 天每天漲跌的標準差（%）：平常一天大約震多大"""
    r = [0.0] + [(s[i][1] / s[i - 1][1] - 1) * 100 for i in range(1, len(s))]
    return [statistics.pstdev(r[i - n + 1:i + 1]) for i in range(YEAR, len(s))]


def vs_year(s, k, n=YEAR):
    """近 k 天平均，比近一年平均多或少幾 %"""
    p = [v for _, v in s]
    return [(statistics.fmean(p[i - k + 1:i + 1]) / statistics.fmean(p[i - n + 1:i + 1]) - 1) * 100 for i in range(n, len(p))]


def lamp(values, colder_when_high=False, least=MIN_HISTORY):
    """最新一筆和自己到今天為止的歷史比：最高的 1/4＝偏熱、最低的 1/4＝偏冷。資料太短回傳 None。
    colder_when_high：數字越大越冷的（震盪、VIX）反過來看"""
    past, x = values[:-1], values[-1] if values else None
    if len(past) < least:
        return None
    rank = 100 * (sum(v < x for v in past) + sum(v <= x for v in past)) / 2 / len(past)
    if colder_when_high:
        rank = 100 - rank
    return "偏熱" if rank >= 75 else "偏冷" if rank <= 25 else "普通"
