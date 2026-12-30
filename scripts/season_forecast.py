"""四季預測（2026-12-26 Robert）：1 個月、3 個月、半年後，台灣和美國可能在哪一季的機率。

做法 v1（回測比過二十幾種組合，這種最準）：
  1. 系集預報，和氣象局同一個道理：從今天的位置和今天的震盪大小出發，用這個市場自己過去的漲跌抽籤，
     模擬 20,000 條走勢，套四季規則（seasons.py 的 step），數每一季有幾條
  2. 統計修正：過去在同一季說錯多少，修一半（season_model.json）
3 個月內有用；半年只比歷史平均準一點；一年沒用，所以不做。看不到突然的大跌。只寫機率和過去的準度，不寫買賣訊號。

執行：python -I scripts/season_forecast.py
  → 有新的收盤就記一筆到 data/season_forecast.csv，到期的對答案。GitHub 每次更新時，在建站前自動跑（約 5 秒）
  → 記下來就不回頭改（只有「最新那天的收盤價後來更正」或「最新那天沒記齊」會重算那一天）。網頁顯示的是最後一份三期都齊的
要換做法：改 VERSION，在 season_model.json 換成新的回測成績；舊紀錄留著，才比得出新做法有沒有比較準。
回測和換做法的門檻：進度與下一步紀錄/四季預測_回測與做法_20261226.md。只用 Python 內建功能。
"""
import csv
import json
import math
import os
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import seasons as SE    # noqa: E402

LOG = ROOT / "data" / "season_forecast.csv"
MODEL = json.loads((ROOT / "scripts" / "season_model.json").read_text(encoding="utf-8"))
MARKETS = ("taiex", "spx")
DAYS = (20, 60, 120)        # 幾個交易日後：約 1 個月、3 個月、半年
VERSION = "v1"
PATHS = 20000
SHOCK, KEEP = 0.08, 0.90    # 明天的震盪＝今天的大漲大跌佔 8%、原本的延續 90%、剩下 2% 慢慢回到平常。教科書常用值，沒有為了成績調過
HALF_FIX = 5                # 統計修正時先墊的次數：過去次數少的，修得少一點
NOW = ["spring", "summer", "autumn", "winter"]                     # 正式的機率（%）
RAW = ["raw_" + k for k in NOW]                                    # 沒修正前的機率，留著以後比較修正有沒有用
FIELDS = ["date", "market", "close", "season", "days", *NOW, *RAW, "version", "due", "result"]


def closes(code):
    with (ROOT / "data" / f"{code}.csv").open(encoding="utf-8", newline="") as f:
        return [(r["date"], float(r["close"])) for r in csv.DictReader(f) if r["close"]]


def swings(ps):
    """過去每天的漲跌，換算成「當時震盪大小的幾倍」，連同平均漲幅、明天的震盪、平常的震盪。每一天都只用前一天為止的資料來換算"""
    out, mean, m2, v, usual = [], 0.0, 0.0, 1e-4, 1.5e-4
    for i, (a, b) in enumerate(zip(ps, ps[1:]), 1):
        d = math.log(b / a) - mean
        out.append(d / math.sqrt(v))
        mean += d / i
        m2 += d * (math.log(b / a) - mean)
        usual = m2 / i if i > 60 else 1.5e-4
        v = (1 - SHOCK - KEEP) * usual + SHOCK * d * d + KEEP * v
    return out[SE.YEAR + 9:], mean, v, usual                       # 前一年多還在暖身，不拿來抽


def simulate(ps, seed, paths=PATHS, days=DAYS):
    """從最後一天出發，模擬很多條走勢 → {幾個交易日後: [春, 夏, 秋, 冬 各佔幾 %]}。seed 固定，同一天重跑數字一樣"""
    rnd = random.Random(seed)
    season0, hi0, lo0 = SE.track(ps)[-1]
    pool, mean, v0, usual = swings(ps)
    back, end, last = (1 - SHOCK - KEEP) * usual, max(days), ps[-1]
    past = [max(ps[len(ps) - 1 - SE.YEAR + j:]) for j in range(end + 1)]      # 第 j 天要比的一年高點裡，屬於真實歷史的那一段
    count = {d: [0] * 4 for d in days}
    for _ in range(paths):
        x, v, top, season, hi, lo = 0.0, v0, 0.0, season0, hi0, lo0
        for j, z in enumerate(rnd.choices(pool, k=end), 1):
            e = math.sqrt(v) * z
            v = back + SHOCK * e * e + KEEP * v
            x += mean + e
            p = last * math.exp(x)
            season, hi, lo = SE.step(p, season, hi, lo, p >= top and p >= past[j])
            if p > top:
                top = p
            if j in count:
                count[j][season] += 1
    return {d: [c / paths * 100 for c in count[d]] for d in days}


def correct(p, season, days):
    """統計修正：過去考試時，在同一季「模型說的」和「實際發生的」差多少，修一半"""
    t = MODEL["table"][str(days)]
    w = [x * (real + HALF_FIX) / (said + HALF_FIX) for x, real, said in zip(p, t["real"][season], t["said"][season])]
    return [(x + y / sum(w) * 100) / 2 for x, y in zip(p, w)]


def fives(p):
    """寫給人看的：5% 一格、加起來剛好 100。模型的設定換一換就會差幾個百分點，寫到個位數是假精準"""
    q = [x / 5 for x in p]
    r = [int(x) for x in q]
    for k in sorted(range(4), key=lambda k: r[k] - q[k])[:20 - sum(r)]:
        r[k] += 1
    return [x * 5 for x in r]


def read_log(path=LOG):
    if not path.exists():
        return []
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def write_log(rows, path=LOG):
    """先寫到旁邊的暫存檔，讀回來一樣才換掉原本的：寫到一半斷掉，舊紀錄還在（2026-12-30）"""
    tmp = path.with_name(path.name + ".tmp")
    try:
        with tmp.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, FIELDS, lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        if read_log(tmp) != [{k: str(r[k]) for k in FIELDS} for r in rows]:
            raise OSError("四季預測紀錄寫出來和原本不一樣，沒有存")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def usable(r):
    """這一筆讀得懂嗎：期別對、四個機率都是數字"""
    try:
        return int(r["days"]) in DAYS and all(math.isfinite(float(r[k])) for k in NOW)
    except (KeyError, TypeError, ValueError):
        return False


def complete(day_rows):
    """同一個市場、同一天的紀錄齊不齊：三期各剛好一筆、同一個做法（2026-12-30，墨羽審查）"""
    return all(map(usable, day_rows)) and sorted(int(r["days"]) for r in day_rows) == list(DAYS) and len({r["version"] for r in day_rows}) == 1


def update(rows, series, paths=PATHS):
    """series＝{代號: [(日期, 收盤)]}。有新的收盤就記一筆，到期的對答案 → 新的紀錄"""
    for code, s in series.items():
        if len(s) <= SE.YEAR * 2:
            continue
        day, close = s[-1]
        states = SE.walk(s)[0]
        logged = [r for r in rows if r["market"] == code]
        newest = max((r["date"] for r in logged), default="")
        revised = day == newest and any(abs(float(r["close"]) / close - 1) > 0.0005 for r in logged if r["date"] == day)
        short = day == newest and not complete([r for r in logged if r["date"] == day])     # 沒記齊：同一天、同一個收盤，重算出來一樣
        if day > newest or revised or short:
            rows = [r for r in rows if not (r["market"] == code and r["date"] == day)]
            raw = simulate([p for _, p in s], f"{code}{day}", paths)
            for d in DAYS:
                now = correct(raw[d], states[-1], d)
                rows.append({"date": day, "market": code, "close": close, "season": SE.NAMES[states[-1]], "days": d,
                             **{k: f"{x:.1f}" for k, x in zip(NOW + RAW, now + raw[d])}, "version": VERSION, "due": "", "result": ""})
        at = {d: i for i, (d, _) in enumerate(s)}
        for r in rows:
            if r["market"] == code and not r["result"] and r["date"] in at:
                j = at[r["date"]] + int(r["days"])
                if j < len(s):
                    r["due"], r["result"] = s[j][0], SE.NAMES[states[j]]
    return rows


def latest(rows, code):
    """最後一份三期都齊的 → {"date": 哪天的收盤, 20: [春, 夏, 秋, 冬 %], 60: …, 120: …}；沒有就是 None。不會混用不同天的"""
    by_day = {}
    for r in rows:
        if r["market"] == code:
            by_day.setdefault(r["date"], []).append(r)
    for day in sorted(by_day, reverse=True):
        if complete(by_day[day]):
            return {"date": day, **{int(r["days"]): [float(r[k]) for k in NOW] for r in by_day[day]}}
    return None


def score(rows, code):
    """到期的對答案 → {"since": 從哪天開始記, 20: (對過幾次, 機率最高的那一季猜中幾次), …}"""
    mine = [r for r in rows if r["market"] == code and usable(r)]
    out = {"since": min((r["date"] for r in mine), default="")}
    for d in DAYS:
        done = [r for r in mine if int(r["days"]) == d and r["result"]]
        out[d] = (len(done), sum(max(range(4), key=lambda k: float(r[NOW[k]])) == SE.NAMES.index(r["result"]) for r in done))
    return out


def main():
    before = read_log()
    rows = update([dict(r) for r in before], {code: closes(code) for code in MARKETS})
    if [{k: str(r[k]) for k in FIELDS} for r in rows] != before:
        write_log(rows)
    missing = []
    for code in MARKETS:
        f, done = latest(rows, code), score(rows, code)
        if not f:
            missing.append(code)
            print(f"{code}：沒有三期都齊的預測")
            continue
        print(f"{code}（{f['date']} 收盤）" + "；".join(f"{d} 天後 " + "、".join(f"{n}{x}%" for n, x in zip(SE.NAMES, fives(f[d])) if x) for d in DAYS)
              + "｜對過答案 " + "、".join(f"{d} 天 {done[d][0]} 次中 {done[d][1]} 次" for d in DAYS))
    print(f"紀錄共 {len(rows)} 筆" + ("" if len(rows) == len(before) else f"（這次新增 {len(rows) - len(before)} 筆）"))
    return 1 if missing else 0      # 1：GitHub 亮紅燈通知，網站照常更新


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
