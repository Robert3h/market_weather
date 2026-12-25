"""資料來源警報（2026-12-25）：同一個來源連續好幾天抓不到，就讓 GitHub Actions 亮紅燈，GitHub 會寄信通知。

為什麼要有：抓資料只要有一個指標成功，Actions 就顯示成功；標普本益比的來源 2026-11-24 起斷了一個月，沒有人收到通知。
怎麼算：讀 data/fetch_log.csv 裡 GitHub Actions 的紀錄。最後一次成功之後，有幾「天」都失敗；
        第 2 天通知一次，之後每 5 天提醒一次（第 5、10、15 天…），同一天只有第一次會通知，不會每次更新都寄信。
網站照常更新，這支只負責通知。
執行：python -I scripts/check_sources.py               → 要通知時回 1，並寫出哪個來源、從哪天開始、資料停在哪天
      python -I scripts/check_sources.py --need-save   → 這次的紀錄要不要存（有來源失敗，或剛恢復）；要存回 0，不用回 1
只用 Python 內建功能。
"""
import csv
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOG = "data/fetch_log.csv"
FIRST, EVERY = 2, 5   # 第幾天開始通知、之後每幾天提醒


def streaks(lines, where="GitHub Actions"):
    """{代號: 最後一次成功之後的失敗紀錄（舊→新）}；正常的來源不在裡面。"""
    by = defaultdict(list)
    for r in csv.reader(lines):   # 欄位：時間, 哪裡跑, 代號, 來源, OK/FAIL, 資料最後一天, 筆數, 備註
        if len(r) > 4 and r[1] == where:
            if r[4] == "FAIL":
                by[r[2]].append(r)
            else:   # 主要來源失敗、備案成功時，同一次會先記 FAIL 再記 OK，算成功
                by.pop(r[2], None)
    return dict(by)


def last_date(code):
    f = ROOT / "data" / f"{code}.csv"
    if not f.exists():
        return "（沒有資料檔）"
    with f.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.reader(fh))
    return rows[-1][0] if len(rows) > 1 else "（空的）"


def alerts(lines):
    out = []
    for code, rows in streaks(lines).items():
        days = sorted({r[0][:10] for r in rows})
        first_today = sum(r[0][:10] == days[-1] for r in rows) == 1
        n = len(days)
        if first_today and n >= FIRST and (n == FIRST or n % EVERY == 0):
            out.append(f"{code}（{rows[-1][3]}）：{days[0]} 起連續 {n} 天抓不到，資料停在 {last_date(code)}。原因：{rows[-1][7][:120]}")
    return out


def main():
    now = (ROOT / LOG).read_text(encoding="utf-8").splitlines()
    if "--need-save" in sys.argv:
        old = subprocess.run(["git", "show", f"HEAD:{LOG}"], cwd=ROOT, capture_output=True).stdout.decode("utf-8").splitlines()
        return 0 if streaks(now) or streaks(old) else 1
    down = streaks(now)
    print("現在抓不到的來源：" + ("、".join(down) or "沒有"))
    todo = alerts(now)
    for t in todo:
        print(f"::error title=資料來源抓不到::{t}")   # GitHub Actions 會把這行顯示在執行結果最上面
    return 1 if todo else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
