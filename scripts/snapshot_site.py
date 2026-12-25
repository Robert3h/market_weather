"""把網站存一份歷史版本，放進本機 Website_History/YYYYMM網站歷史版本.zip 裡的 <日期>_<代號>/
（index.html＋backtest.html＋當時的 series/ 資料；解壓縮後用 Chrome 打開就是當時的畫面和數字），
並在 scripts/site_versions.json 加一筆（網站「使用教學」顯示目前版本用）。

2026-12-05 起：歷史版本不再放在網站上（原本的 website/History/ 已下架），同一個月的版本都加進同一個壓縮檔。
Website_History/ 寫在 .git/info/exclude，只在本機，不會公開。

只用 Python 內建功能。用法：
    網站「改版」推上線前跑一次（只是每天資料更新不用）：
        python -I scripts/snapshot_site.py --name compare --title "比較：勾選指標放在一起看"
    從 git 補舊版本（2026-11-22 前網頁資料夾叫 docs；2026-12-25 起網頁不進 Git，之後的版本不能這樣補）：
        python -I scripts/snapshot_site.py --git 82619c7 --path docs --date 2026-11-22 --name compare --title "…"
"""
import argparse
import datetime as dt
import html
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "website"
ZIPDIR = ROOT / "Website_History"
MANIFEST = Path(__file__).resolve().parent / "site_versions.json"   # 版本清單：[{folder, date, title, note}]，依建立順序
TPE = dt.timezone(dt.timedelta(hours=8))
LIVE = "https://robert3h.github.io/market_weather/"

BANNER = ('<div style="background:#2a2410;color:#e0a95a;font:13px/1.6 \'Noto Sans TC\',\'Microsoft JhengHei\',sans-serif;'
          'padding:8px 12px;text-align:center">歷史版本：{date}「{title}」，畫面和數字都是當時的樣子 · '
          '<a href="' + LIVE + '" style="color:#ecebe6">回到最新版</a></div>')


def git_bytes(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, check=True).stdout


def read_current():
    files = {p.name: p.read_bytes() for p in sorted((SITE / "series").glob("*.js"))}
    return (SITE / "index.html").read_text(encoding="utf-8"), files


def read_git(commit, path):
    page = git_bytes("show", f"{commit}:{path}/index.html").decode("utf-8")
    names = git_bytes("ls-tree", "--name-only", f"{commit}:{path}/series").decode("utf-8").split() \
        if git_bytes("ls-tree", commit, f"{path}/series") else []
    return page, {n: git_bytes("show", f"{commit}:{path}/series/{n}") for n in names}


def load_manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8")) if MANIFEST.exists() else []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True, help="英文小寫代號，例：compare")
    ap.add_argument("--title", required=True, help="這一版的中文說明（顯示在目錄）")
    ap.add_argument("--note", default="", help="補充說明（可省略）")
    ap.add_argument("--date", default=dt.datetime.now(TPE).date().isoformat())
    ap.add_argument("--git", help="從這個 commit 取網頁（補舊版本用）")
    ap.add_argument("--path", default="website", help="--git 時，那個 commit 裡網頁資料夾的名稱")
    args = ap.parse_args()

    folder = f"{args.date.replace('-', '')}_{args.name}"
    zp = ZIPDIR / f"{folder[:6]}網站歷史版本.zip"
    ZIPDIR.mkdir(exist_ok=True)
    if zp.exists() and any(n.startswith(folder + "/") for n in zipfile.ZipFile(zp).namelist()):
        raise SystemExit(f"{zp.name} 裡已經有 {folder}/，換一個 --name")
    page, series = read_git(args.git, args.path) if args.git else read_current()
    banner = BANNER.format(date=args.date, title=html.escape(args.title))
    def add_banner(text):
        # <body> 可能帶屬性（2026-11-23 起首頁是 <body id="top">），找第一個 <body…> 標籤後面插入
        m = re.search(r"<body[^>]*>", text)
        if not m:
            raise SystemExit("網頁裡找不到 <body>，無法加上「歷史版本」標示")
        return text[:m.end()] + "\n" + banner + text[m.end():]

    files = {"index.html": add_banner(page).encode("utf-8")}
    extra = SITE / "backtest.html"   # 2026-11-23 起多一頁「回測」：存目前版本時一起存，舊版裡的連結才點得到
    if not args.git and extra.exists():
        files["backtest.html"] = add_banner(extra.read_text(encoding="utf-8")).encode("utf-8")
    for name, data in series.items():
        files[f"series/{name}"] = data
    with zipfile.ZipFile(zp, "a", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
        for name, data in files.items():
            z.writestr(f"{folder}/{name}", data)
    with zipfile.ZipFile(zp) as z:   # 放完逐檔核對
        bad = [n for n, data in files.items() if z.read(f"{folder}/{n}") != data]
    if bad:
        raise SystemExit(f"核對失敗：{bad}")
    versions = [v for v in load_manifest() if v["folder"] != folder]
    versions.append({"folder": folder, "date": args.date, "title": args.title, "note": args.note})
    MANIFEST.write_text(json.dumps(versions, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    size = sum(len(d) for d in files.values()) / 1024
    print(f"已存 Website_History/{zp.name} 裡的 {folder}/（{len(series)} 個資料檔，{size:,.0f} KB，已核對）；清單共 {len(versions)} 個版本")

if __name__ == "__main__":
    main()
