"""產生網站的預覽圖 website/og.png（1200×630），分享到 LINE、Facebook 時顯示在網址下面的那張圖。

2026-12-04 Robert：「希望網站可以直接快速分享給其他應用程式或 LINE 讀者」。
讀 website/today.json（build_site.py 產生）→ 寫一張卡片網頁 → 無頭 Chrome 截圖。
GitHub Actions 每次更新網站時跑一次（要先裝中文字型 fonts-noto-cjk，不然中文變方框）。
執行：python -I scripts/make_og.py
"""
import html
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from build_site import ICONS, WEATHER  # noqa: E402

UP, DOWN = "#3fb27f", "#ef6a5f"   # 網站預設：綠漲紅跌（2026-12-01 Robert）


def chrome():
    for c in (os.environ.get("CHROME"), "google-chrome", "google-chrome-stable", "chromium",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if c and (shutil.which(c) or Path(c).exists()):
            return shutil.which(c) or c
    raise SystemExit("找不到 Chrome，無法產生預覽圖")


def md(d):
    y, m, dd = d.split("-")
    return f"{int(m)}/{int(dd)}"


def stat(name, val, txt):
    color = "#ecebe6" if val is None else UP if val > 0 else DOWN if val < 0 else "#ecebe6"
    arrow = "" if val is None else "▲ " if val > 0 else "▼ " if val < 0 else ""
    return f'<div class="st"><span>{name}</span><b style="color:{color}">{arrow}{txt}</b></div>'


def card(t):
    w = t["weather"]
    icon = ICONS[w].replace('class="icon"', f'class="icon" style="color:{WEATHER[w]["color"]}"')
    stats = (stat("台股加權指數", t["tw"], f"{abs(t['tw']):.2f}%")
             + stat("標普 500", t["spx"], f"{abs(t['spx']):.2f}%")
             + stat("VIX 恐慌指數", None, f"{t['vix']:.1f}"))
    return f"""<!doctype html><html lang="zh-Hant-TW"><head><meta charset="utf-8"><style>
*{{box-sizing:border-box;margin:0}}
html,body{{width:1200px;height:630px;overflow:hidden;background:#14161a;color:#ecebe6;
  font-family:"Noto Sans TC","Noto Sans CJK TC","Microsoft JhengHei","PingFang TC",sans-serif}}
.c{{position:absolute;inset:0;padding:56px 72px;display:flex;flex-direction:column}}
.top{{display:flex;align-items:baseline;gap:18px;font-size:30px;color:#a7a59e}}
.top b{{color:#ecebe6;font-size:38px;letter-spacing:.04em}}
.mid{{flex:1;display:flex;align-items:center;gap:40px}}
.icon{{width:210px;height:210px;flex:none}}
.word{{font-size:150px;font-weight:700;line-height:1}}
.word small{{display:block;font-size:30px;font-weight:400;color:#a7a59e;margin-top:14px;letter-spacing:.02em}}
.stats{{display:flex;gap:20px}}
.st{{flex:1;border:2px solid #2c3038;border-radius:16px;padding:18px 24px;display:flex;flex-direction:column;gap:6px}}
.st span{{font-size:24px;color:#a7a59e}}.st b{{font-size:44px;font-variant-numeric:tabular-nums}}
.foot{{margin-top:26px;font-size:22px;color:#8f8d87;display:flex;justify-content:space-between}}
</style></head><body><div class="c">
<div class="top"><b>股市晴雨表</b><span>台股 {md(t['tw_date'])}・美股 {md(t['us_date'])} 收盤</span></div>
<div class="mid">{icon}<div class="word">今天{html.escape(w)}<small>每天收盤後更新的台股、美股觀察小工具</small></div></div>
<div class="stats">{stats}</div>
<div class="foot"><span>robert3h.github.io/market_weather</span><span>只呈現數字和走勢，不是投資建議</span></div>
</div></body></html>"""


def main():
    t = json.loads((ROOT / "website" / "today.json").read_text(encoding="utf-8"))
    out = ROOT / "website" / "og.png"
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "og.html"
        page.write_text(card(t), encoding="utf-8")
        shot = Path(tmp) / "og.png"
        subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={Path(tmp) / 'prof'}",
                        "--hide-scrollbars", "--force-device-scale-factor=1", "--window-size=1200,630",
                        "--virtual-time-budget=3000", f"--screenshot={shot}", page.as_uri()],
                       check=True, capture_output=True, timeout=120)
        if not shot.exists():
            raise SystemExit("預覽圖沒有產生出來")
        shutil.copyfile(shot, out)
    print(f"已產生 {out.relative_to(ROOT)}：今天{t['weather']}（台股 {t['tw_date']}、美股 {t['us_date']}）")


if __name__ == "__main__":
    main()
