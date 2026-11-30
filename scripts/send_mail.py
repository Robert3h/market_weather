"""每天早上寄「股市晴雨表」給家人（2026-11-30）。只用 Python 內建功能。

GitHub Actions（.github/workflows/mail.yml）每天早上跑：讀 website/today.json 寫信件內文，
用無頭 Chrome 把網頁存成 PDF 當附件，用 Gmail 一封一封寄（每個人只看得到自己的收件地址）。

寄件帳號、密碼、收件名單都放在 GitHub 的 Secrets，不寫在程式裡（這個 repo 是公開的）：
    MAIL_USER      寄件的 Gmail
    MAIL_PASSWORD  那個 Gmail 的「應用程式密碼」（不是登入密碼）
    MAIL_LIST      收件名單（CSV 文字，由本機的 工具/sync_mail_list.py 放上去）

本機試做（不寄出，只產生信件給人看）：
    python -I scripts/send_mail.py --preview 輸出資料夾
"""
import csv
import html
import io
import json
import os
import shutil
import smtplib
import subprocess
import sys
import tempfile
from email.message import EmailMessage
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = ROOT / "website"
URL = "https://robert3h.github.io/market_weather/"
PAGES = {"首頁": "index.html"}   # 名單「寄哪一頁」可以填的值 → 網站檔案
COLORS = {"晴": "#c0661f", "陰": "#6b6f76", "雨": "#2f6fb0"}   # 信件是白底，用深一點的晴橘、陰灰、雨藍


def md(d):
    return f"{int(d[5:7])}/{int(d[8:10])}"


def recipients(text):
    """名單 CSV：Email,稱呼,寄哪一頁,要不要寄,備註。只寄「要不要寄」是「是」的。"""
    out = []
    for r in csv.DictReader(io.StringIO(text.lstrip("\ufeff"))):
        email = (r.get("Email") or "").strip()
        if (r.get("要不要寄") or "").strip() == "是" and "@" in email:
            out.append({"email": email, "name": (r.get("稱呼") or "").strip(),
                        "page": (r.get("寄哪一頁") or "首頁").strip() or "首頁"})
    return out


def chrome():
    for c in (os.environ.get("CHROME"), "google-chrome", "google-chrome-stable", "chromium",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"):
        if c and (shutil.which(c) or Path(c).exists()):
            return c
    raise SystemExit("找不到 Chrome，無法產生 PDF")


def make_pdf(page_file, out):
    """無頭 Chrome 把網頁印成 PDF（網站的列印樣式＝淺色、不印按鈕）。"""
    src = (SITE / page_file).resolve().as_uri()
    with tempfile.TemporaryDirectory() as prof:
        subprocess.run([chrome(), "--headless=new", "--disable-gpu", "--no-sandbox", f"--user-data-dir={prof}",
                        "--no-pdf-header-footer", "--allow-file-access-from-files", "--virtual-time-budget=8000",
                        f"--print-to-pdf={out}", src], check=True, capture_output=True, timeout=180)
    if not Path(out).exists() or Path(out).stat().st_size < 1000:
        raise SystemExit("PDF 沒有產生出來")


def body(s, name):
    w, c = s["weather"], COLORS.get(s["weather"], "#333")
    hi = f"{html.escape(name)} 早安，" if name else "早安，"
    notes = "".join(f"<li>{html.escape(n)}</li>" for n in s["notes"])
    notes = f'<p style="margin:16px 0 4px;font-weight:600">今天值得注意</p><ul style="margin:0;padding-left:20px">{notes}</ul>' if notes else ""
    return f"""<div style="font-family:'Microsoft JhengHei','PingFang TC','Noto Sans TC',sans-serif;font-size:15px;line-height:1.7;color:#1b1c1e;max-width:560px">
<p style="margin:0 0 8px">{hi}這是今天的股市晴雨表。</p>
<p style="margin:0;font-size:28px;font-weight:700;color:{c}">{w}</p>
<p style="margin:4px 0 0">{html.escape(s["reason"])}</p>
<p style="margin:2px 0 0;color:#6b6f76;font-size:13px">台股 {md(s["tw_date"])} 收盤 · 美股 {md(s["us_date"])} 收盤</p>
{notes}
<p style="margin:16px 0 0">完整的圖在附件 PDF，或打開網站：<a href="{URL}" style="color:#b4532e">{URL}</a></p>
<p style="margin:16px 0 0;color:#6b6f76;font-size:12px">只整理公開行情的數字和漲跌，不是投資建議。資料來源：證交所、櫃買中心、期交所、Yahoo Finance、國發會。<br>
這封信由 GitHub Actions 每天自動寄出；不想再收到，跟 Robert 說一聲就好。</p></div>"""


def message(s, r, sender, pdf):
    m = EmailMessage()
    m["Subject"] = f"股市晴雨表 {md(s['tw_date'])}：{s['weather']}"
    m["From"] = f"股市晴雨表 <{sender}>"
    m["To"] = r["email"]
    m.set_content(f"{s['weather']}。{s['reason']}\n完整的圖在附件 PDF，或打開網站：{URL}")
    m.add_alternative(body(s, r["name"]), subtype="html")
    m.add_attachment(Path(pdf).read_bytes(), maintype="application", subtype="pdf",
                     filename=f"股市晴雨表_{s['tw_date']}.pdf")
    return m


def main():
    s = json.loads((SITE / "today.json").read_text(encoding="utf-8"))
    preview = sys.argv[2] if len(sys.argv) > 2 and sys.argv[1] == "--preview" else None
    if preview:   # 本機試做：用假的收件人，產生 .eml 和 .html 給人看，不寄
        out = Path(preview); out.mkdir(parents=True, exist_ok=True)
        pdf = out / "首頁.pdf"
        make_pdf("index.html", pdf)
        r = {"email": "someone@example.com", "name": "範例", "page": "首頁"}
        (out / "信件.html").write_text(body(s, r["name"]), encoding="utf-8")
        (out / "信件.eml").write_bytes(bytes(message(s, r, "sender@example.com", pdf)))
        print(f"已產生試做信件：{out}（沒有寄出）")
        return
    sender, password, lst = (os.environ.get(k, "").strip() for k in ("MAIL_USER", "MAIL_PASSWORD", "MAIL_LIST"))
    if not (sender and password and lst):
        print("還沒設定 MAIL_USER、MAIL_PASSWORD、MAIL_LIST（GitHub Secrets），這次不寄。")
        return
    rs = recipients(lst)
    if not rs:
        print("名單裡沒有「要不要寄」＝是的人，這次不寄。")
        return
    with tempfile.TemporaryDirectory() as tmp:
        pdfs = {}
        for page in sorted({r["page"] for r in rs}):
            pdfs[page] = Path(tmp) / f"{PAGES.get(page, 'index.html')}.pdf"
            make_pdf(PAGES.get(page, "index.html"), pdfs[page])
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=60) as smtp:
            smtp.login(sender, password)
            for r in rs:   # 一人一封：收件人看不到彼此的地址
                smtp.send_message(message(s, r, sender, pdfs[r["page"]]))
    print(f"寄出 {len(rs)} 封（{s['tw_date']}，{s['weather']}）")   # 不印出收件地址：Actions 的紀錄是公開的


if __name__ == "__main__":
    main()
