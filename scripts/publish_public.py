"""把「可以公開的部分」做成 public 分支的一個新 commit（只做 commit，不推）。

為什麼需要這支：本機 master 分支有完整歷史，裡面有規則檔、需求文件、進度紀錄等個人文件，
不能放上 GitHub。GitHub 上只放 public 分支，內容只有 PUBLIC_PATHS 列出來的東西。

用法（只用 Python 內建功能）：
    python -I scripts/publish_public.py -m "更新說明"
    → 列出這次會公開的變動，確認沒問題後，等 Robert 說「推」：
    git -c http.sslBackend=schannel push origin

第一次在某台電腦執行時，會自動設定好 origin 和「只准推 public」的保險（pre-push hook）。
"""
import argparse
import csv
import datetime as dt
import os
import subprocess
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parent.parent
REMOTE_URL = "https://github.com/Robert3h/market_weather.git"
PUBLIC_PATHS = ["README.md", ".gitignore", ".github", "scripts", "data", "website"]   # 只有這些會公開
# 行情資料由 GitHub Actions 每天更新，以 GitHub 上的為準。自動產生的網頁 2026-12-25 起不存進 Git（見 .gitignore），不用同步
SYNC_PATHS = ["data"]
LOCAL_FIRST = ["data/events_manual.csv"]   # 同步時例外：Robert 手填，以本機為準
SSL = ["-c", "http.sslBackend=schannel"] if os.name == "nt" else []

HOOK = """#!/bin/sh
# market_weather 保險：只准把 public 分支推到 GitHub（master 有個人文件）
while read local_ref local_sha remote_ref remote_sha; do
  if [ "$local_ref" != "refs/heads/public" ]; then
    echo "擋下：只能推 public 分支，$local_ref 含個人文件。請先跑 scripts/publish_public.py" >&2
    exit 1
  fi
done
exit 0
"""


def git(*args, env=None, check=True):
    r = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, encoding="utf-8", env=env)
    if check and r.returncode != 0:
        raise SystemExit(f"git {' '.join(args)} 失敗：\n{r.stderr}")
    return r.stdout.strip()


def setup():
    """設定 origin、預設只推 public→main、安裝 pre-push 保險。重複執行沒關係。"""
    if git("remote", check=False).split().count("origin") == 0:
        git("remote", "add", "origin", REMOTE_URL)
    git("config", "remote.origin.push", "refs/heads/public:refs/heads/main")
    hook = ROOT / ".git" / "hooks" / "pre-push"
    if not hook.exists() or hook.read_text(encoding="utf-8") != HOOK:
        hook.write_text(HOOK, encoding="utf-8", newline="\n")


def clean_fetch_log():
    """fetch_log.csv 的「在哪裡跑」只留「本機」和「GitHub Actions」，不記實際地點（2026-11-23）。
    GitHub 上的舊紀錄同步回來時也在這裡整理，公開出去的版本才不會又出現。"""
    f = ROOT / "data" / "fetch_log.csv"
    if not f.exists():
        return
    rows = list(csv.reader(f.open(encoding="utf-8", newline="")))
    k = rows[0].index("where")
    for r in rows[1:]:
        if len(r) > k and r[k] != "GitHub Actions":
            r[k] = "本機"
    with f.open("w", encoding="utf-8", newline="") as fh:
        csv.writer(fh, lineterminator=chr(10)).writerows(rows)


def stop_if_unsaved():
    """動到任何檔案之前先看：有沒有會被蓋掉、或會被一起 commit 的東西（2026-12-30，墨羽審查）。
    同步會把 LOCAL_FIRST 換回上次 commit 的版本，還沒 commit 的手填內容會不見；同步後的 commit 也會帶走暫存區裡其他的檔案。"""
    names = lambda *a: git("-c", "core.quotepath=false", *a).splitlines()
    hand = names("status", "--porcelain", "--untracked-files=all", "--", *LOCAL_FIRST)
    staged = names("diff", "--cached", "--name-only")
    if not hand and not staged:
        return
    say = ["停下來了，還沒有動到任何檔案。先 commit（或把暫存拿掉）再跑一次："]
    if hand:
        say += ["", "手填的檔案還沒 commit，繼續的話會被舊版蓋掉："] + ["  " + x for x in hand]
    if staged:
        say += ["", "已經 git add、還沒 commit，繼續的話會混進「同步資料」那個 commit："] + ["  " + x for x in staged]
    raise SystemExit("\n".join(say))


def sync_from_github():
    """data/ 每天由 GitHub Actions 更新，推之前先拿回本機 master，免得本機舊資料把它蓋掉。
    本機自己跑 fetch_quotes 產生、還沒 commit 的資料會被 GitHub 版取代（GitHub 版才是每天累積的正本）。"""
    paths = [p for p in SYNC_PATHS if git("ls-tree", "origin/main", "--", p)]   # GitHub 上還沒有的資料夾跳過
    if not paths:
        return
    git("checkout", "origin/main", "--", *paths)
    # Robert 在本機手填的檔案以本機為準，GitHub Actions 不會改它：拿回本機 commit 的版本
    # （2026-11-24：沒有這步時，新填的 events_manual.csv 被 GitHub 上的空檔蓋掉）
    keep = [p for p in LOCAL_FIRST if git("ls-tree", "HEAD", "--", p)]
    if keep:
        git("checkout", "HEAD", "--", *keep)
    clean_fetch_log()
    git("add", "--renormalize", "--", *paths)   # 重新加入，讓換行符號照本機設定統一
    if git("diff", "--cached", "--name-only", "--", *paths):
        git("commit", "-m", "同步 GitHub 上的每日資料")
        print(f"已把 GitHub 上最新的 {'、'.join(p + '/' for p in paths)} 同步回本機 master（已 commit）。\n")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("-m", "--message", default=f"更新網站與資料 {dt.date.today()}")
    args = ap.parse_args()
    stop_if_unsaved()
    setup()

    dirty = git("status", "--porcelain", "--", *PUBLIC_PATHS)
    if dirty:
        print("⚠ 下面這些公開檔案還沒 commit 到 master，這次不會包含：\n" + dirty + "\n")

    git(*SSL, "fetch", "origin", "main")
    parent = git("rev-parse", "origin/main")
    sync_from_github()

    # 用一個暫時的 index，只放 PUBLIC_PATHS 的檔案（內容取自 master 最新 commit）
    env = dict(os.environ, GIT_INDEX_FILE=str(ROOT / ".git" / "public-index"))
    git("read-tree", "--empty", env=env)
    listing = git("ls-tree", "-r", "HEAD", "--", *PUBLIC_PATHS)
    bad = [line for line in listing.splitlines() if "PRIVATE_" in line.upper()]
    if bad:
        raise SystemExit("擋下：公開清單裡出現 PRIVATE_ 檔案：\n" + "\n".join(bad))
    # 用 bytes 傳：Windows 的文字模式會把換行改成 \r\n，git 會把每個檔案都忽略掉
    subprocess.run(["git", "update-index", "--index-info"], cwd=ROOT, input=(listing + "\n").encode("utf-8"),
                   env=env, check=True)
    tree = git("write-tree", env=env)
    (ROOT / ".git" / "public-index").unlink(missing_ok=True)

    if tree == git("rev-parse", f"{parent}^{{tree}}"):
        print("和 GitHub 上一模一樣，不用推。")
        git("update-ref", "refs/heads/public", parent)
        rebuild_local()
        return

    files = git("ls-tree", "-r", "--name-only", tree).splitlines()
    if not files:
        raise SystemExit("擋下：公開內容是空的，沒有產生 commit。")
    commit = git("commit-tree", tree, "-p", parent, "-m", args.message)
    git("update-ref", "refs/heads/public", commit)
    print("已產生 public commit（還沒推）。這次會公開的變動：\n")
    print(git("diff", "--stat=100", parent, commit))
    print(f"\nGitHub 上公開的檔案共 {len(files)} 個，最上層：{sorted({f.split('/')[0] for f in files})}")
    print("確認後推送：git -c http.sslBackend=schannel push origin")
    rebuild_local()


def rebuild_local():
    """用本機的程式和剛同步的資料重建一次網頁，預覽台才看得到最新的版面和數字。網頁不進 Git，不影響 public commit。"""
    r = subprocess.run([sys.executable, "-I", str(ROOT / "scripts" / "build_site.py")], cwd=ROOT,
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    print("\n已在本機重建網頁（預覽台看得到最新版面）。" if r.returncode == 0
          else f"\n⚠ 本機重建網頁失敗，預覽台可能是舊版：\n{r.stderr[-800:]}")


if __name__ == "__main__":
    main()
