"""上線前檢查（2026-12-25）：用無頭 Chrome 把剛產生的 website/ 真的打開一次，壞掉就不部署、線上保留舊版。

為什麼要有：JS 寫錯一行，整頁的走勢圖都會停擺（2026-11-29 註解吃掉一行、12-25 變數重複宣告），以前只能靠人發現。
檢查什麼：
  1. 每一頁沒有 JS 錯誤、手機寬度（375px）不會橫向捲動、畫面上沒有 NaN／undefined 這類壞掉的字
  2. 首頁：晴雨大字、季節卡（含接下來的機率）、磚塊、日曆都在；每一個指標都點得開、畫得出線；比較圖、景氣燈號畫得出來；「顯示設定」能切換
執行：python -I scripts/check_site.py            → 檢查 website/（約 15 秒）；通過回 0，沒過回 1 並列出原因
      python -I scripts/check_site.py 別的資料夾   → 檢查別的資料夾（測試這支程式自己用）
只用 Python 內建功能；Chrome 用 make_og.py 同一套找法（GitHub 的機器本來就有）。
"""
import functools
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from make_og import chrome  # noqa: E402

# 要檢查的（頁面, 寬度）：手機和電腦的版面不一樣，首頁兩種都看
JOBS = [("index.html", 375), ("index.html", 1280), ("backtest.html", 375), ("guide.html", 375), ("logbook.html", 375)]
LIMIT = 30      # 每一頁最多等幾秒（正常 10 秒內）；JS 寫成無窮迴圈時頁面會卡住，靠這個判定沒過
RESULTS = {}    # 頁面檢查完把結果送回來放這裡

# 放在每一頁最前面：頁面自己的程式還沒跑，就先開始記錯誤
CATCH = ("<script>window.__err=[];addEventListener('error',e=>{if(e.message)__err.push(e.message+'（第 '+e.lineno+' 行）')});"
         "addEventListener('unhandledrejection',e=>__err.push('Promise：'+(e.reason&&e.reason.message||e.reason)));</script>")

# 外框頁：把要檢查的頁面放進固定寬度的框，操作一遍，做完馬上把結果送回 Python
HARNESS = r"""<!doctype html><meta charset="utf-8"><body style="margin:0"><iframe id="f" src="/__PAGE__" style="width:__W__px;height:800px;border:0"></iframe>
<script>
const bad=[], wait=ms=>new Promise(r=>setTimeout(r,ms));
const until=async(fn,ms)=>{ for(let t=0;t<ms;t+=100){ const v=fn(); if(v) return v; await wait(100); } return fn(); };
const need=(ok,msg)=>{ if(!ok) bad.push(msg); };
document.getElementById('f').addEventListener('load',async()=>{
  const w=document.getElementById('f').contentWindow, d=w.document, $=s=>d.querySelector(s), $$=s=>[...d.querySelectorAll(s)];
  const drawn=box=>!/NaN|undefined/.test(box.innerHTML)&&(box.querySelectorAll('svg rect').length>10   // 長條圖（景氣燈號），其他是線
    ||[...box.querySelectorAll('svg path,svg polyline')].some(p=>(p.getAttribute('d')||p.getAttribute('points')||'').length>40));
  const info={};
  try{
    await wait(300);
    need(d.documentElement.scrollWidth<=d.documentElement.clientWidth+1,'畫面會橫向捲動（內容寬 '+d.documentElement.scrollWidth+'，畫面寬 '+d.documentElement.clientWidth+'）');
    const m=(d.body.innerText.match(/\b(NaN|undefined|Infinity)\b/)||[])[0]; need(!m,'畫面上出現「'+m+'」');
    need(d.body.innerText.length>500,'頁面幾乎是空的');
    need($('.dset-btn'),'找不到「顯示設定」');
    if($('.dset-btn')){ $('.dset-btn').click(); const before=d.documentElement.getAttribute('data-theme'); $('.theme-seg [data-v=light]').click();
      need(d.documentElement.getAttribute('data-theme')==='light','「顯示設定」切換淺色沒有反應'); $('.theme-seg [data-v=dark]').click(); }
    if('__PAGE__'==='index.html'&&!(w.__err||[]).length){   // 已經有 JS 錯誤就不用一張一張等走勢圖，直接回報
      need(/^[晴陰雨]$/.test(($('.hero .word')||{}).textContent||''),'找不到晴雨大字');
      info.tiles=$$('a.tile').length; info.cells=$$('.cal .cell').length;
      need(info.tiles>=20,'磚塊只有 '+info.tiles+' 個'); need(info.cells>=15,'日曆只有 '+info.cells+' 格');
      // 面板：每一塊磚都點一次，要打開對的那一個、畫得出走勢圖、裡面不會橫向捲動
      const sheet=$('#sheet'), sb=sheet&&sheet.querySelector('.sh-body'), now=()=>sheet.open&&$('.ind:not([hidden])'); info.charts=0;
      need(sheet&&sb,'找不到指標面板');
      for(const t of $$('a.tile')){ const id=t.getAttribute('href').slice(1); t.click(); const p=now();
        if(!p||p.id!==id){ bad.push('點磚塊打不開面板：'+id.slice(2)); if(bad.length>8) break; continue; }
        if(await until(()=>drawn(p.querySelector('.plot')),4000)) info.charts++; else bad.push('走勢圖畫不出來：'+id.slice(2));
        need(sb.scrollWidth<=sb.clientWidth+1,'面板裡會橫向捲動：'+id.slice(2));
        if(id==='i-taiex'){ const mx=p.querySelector('.ranges button[data-r="MAX"]'); if(mx){ mx.click(); await wait(300); need(drawn(p.querySelector('.plot')),'加權指數切到「最長」畫不出來'); } else bad.push('加權指數沒有「最長」按鈕');
          $('.sh-next').click(); need(now()&&now().id!==id,'面板的「下一個」沒有反應');
          w.history.back(); need(await until(()=>!sheet.open,2000),'按「上一頁」面板沒有關掉'); }
        if(bad.length>8) break; }
      if(sheet.open){ $('.sh-x').click(); need(await until(()=>!sheet.open&&!w.location.hash,2000),'面板按 ✕ 關不掉'); }
      // 四季：兩張卡都打得開面板，季節色帶、佐證、圖例都在，圖存得出來
      // 存圖是真的按「下載 PNG」，攔下做好的圖看有沒有內容，不會真的存檔（頁面在框裡，要攔框裡的 w）
      const savePng=async box=>{ const U=w.URL, A=w.HTMLAnchorElement.prototype, mk=U.createObjectURL, ck=A.click; let got=null;
        U.createObjectURL=b=>{ got=b; return mk.call(U,b); }; A.click=function(){ if(!this.download) ck.call(this); };
        box.querySelector('[data-x="png"]').click(); const done=await until(()=>got,3000);
        U.createObjectURL=mk; A.click=ck; return done&&got.type==='image/png'&&got.size>20000; };
      const cards=$$('a.season'); need(cards.length===2,'季節卡應該有 2 張，現在 '+cards.length+' 張');
      for(const a of cards){ const id=a.getAttribute('href').slice(1); a.click(); const p=now(); if(!p||p.id!==id){ bad.push('點季節卡打不開面板：'+id); continue; }
        need(p.querySelectorAll('.shist rect').length>10,'季節色帶畫不出來：'+id); need(p.querySelectorAll('.lamps li').length>=3,'佐證少於 3 項：'+id); need(p.querySelectorAll('.srules li').length===4,'季節圖例不是 4 個：'+id);
        need(await savePng(p.querySelector('.sbox')),'季節圖存不出來：'+id);
        const nb=[...p.querySelectorAll('.nx .nb')]; need(p.querySelector('.nxw')||nb.length===4&&nb.every(b=>[...b.children].reduce((t,i)=>t+Number(i.style.flexGrow),0)===100),'接下來的季節機率不是 4 條，或加起來不是 100%：'+id);
        const wb=[...p.querySelectorAll('.way .wb')], ex=p.querySelector('.wex'); if(ex) ex.open=true;   // 這一路上會晃多大：走到最後的那段一定不比途中的長
        need(wb.length===2&&wb.every(b=>parseFloat(b.children[1].style.width)<=parseFloat(b.children[0].style.width))&&ex&&drawn(ex),'「這一路上，會晃多大」畫不出來：'+id);
        need(sb.scrollWidth<=sb.clientWidth+1,'面板裡會橫向捲動：'+id); $('.sh-x').click(); need(await until(()=>!sheet.open,2000),'季節面板關不掉：'+id); }
      const cmp=$('.cmp'), op=cmp&&cmp.querySelector('.open'); if(op&&op.getAttribute('aria-expanded')!=='true') op.click();
      need(cmp&&await until(()=>drawn(cmp),4000),'比較圖畫不出來');
      need(d.documentElement.scrollWidth<=d.documentElement.clientWidth+1,'看完走勢圖之後，畫面會橫向捲動');
    }
  }catch(e){ bad.push('檢查到一半出錯：'+e.message); }
  (w.__err||['頁面沒有正常載入']).slice(0,5).forEach(x=>bad.push('JS 錯誤：'+x));
  fetch('/__result__/__KEY__',{method:'POST',body:JSON.stringify({bad,info})});
});
</script>"""


class Server(http.server.ThreadingHTTPServer):
    request_queue_size = 128   # 預設只排 5 個連線，Chrome 同時要很多檔案時會掉，頁面就卡住（好的網站被誤判沒過）

    def handle_error(self, *a):   # Chrome 關掉時連線會斷，不是問題，不用印一大串
        pass


class Handler(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"   # 連線重複使用

    def do_GET(self):
        path = self.path.split("?")[0].lstrip("/")
        m = re.fullmatch(r"__check__/(\w+)/(\d+)/([\w.-]+\.html)", path)
        if m:
            return self.page(HARNESS.replace("__KEY__", m[1]).replace("__W__", m[2]).replace("__PAGE__", m[3]))
        f = Path(self.directory) / path
        if path.endswith(".html") and f.is_file():   # 拿掉外部網站的程式（LSA 推薦小卡），別人的網站慢或壞不算我們的錯
            t = re.sub(r'<script src="https://[^>]*></script>', "", f.read_text(encoding="utf-8"))
            return self.page(t.replace("<head>", "<head>" + CATCH, 1))
        super().do_GET()

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        RESULTS[self.path.rsplit("/", 1)[-1]] = json.loads(body)
        self.page("ok")

    def page(self, text):
        b = text.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def log_message(self, *a):
        pass


def look(exe, port, page, width, key):
    """打開一頁，回傳（問題清單, 統計）"""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        p = subprocess.Popen([exe, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--hide-scrollbars",
                              f"--user-data-dir={tmp}", "--window-size=1400,900", "--remote-debugging-port=0",
                              f"http://127.0.0.1:{port}/__check__/{key}/{width}/{page}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        end = time.time() + LIMIT
        while key not in RESULTS and time.time() < end and p.poll() is None:
            time.sleep(0.1)
        p.kill()
        p.wait()
    r = RESULTS.get(key)
    return (r["bad"], r["info"]) if r else ([f"等了 {LIMIT} 秒沒有結果（頁面打不開，或程式卡在無窮迴圈）"], {})


def main():
    site = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "website"
    exe = chrome()
    srv = Server(("127.0.0.1", 0), functools.partial(Handler, directory=str(site)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def one(job):
        page, width = job
        if not (site / page).exists():
            return job, ["檔案不存在"], {}, False
        key = f"{page.split('.')[0]}{width}"
        bad, info = look(exe, srv.server_port, page, width, key + "a")
        again = bool(bad)
        if again:   # 機器忙的時候偶爾會慢；再看一次，兩次都不行才算沒過
            bad, info = look(exe, srv.server_port, page, width, key + "b")
        return job, bad, info, again

    with ThreadPoolExecutor(1 if os.name == "nt" else 3) as pool:   # 本機一次只開 1 個 Chrome：筆電會過熱（Robert 2026-12-26）
        results = list(pool.map(one, JOBS))
    srv.shutdown()
    failed = 0
    for (page, width), bad, info, again in results:
        extra = f"：磚塊 {info['tiles']}、日曆 {info['cells']} 格、走勢圖 {info['charts']} 張" if info.get("charts") else ""
        print(f"{'沒過' if bad else '通過'}  {page}（{width}px）{extra}{'（第二次才過）' if again and not bad else ''}")
        for b in bad:
            print(f"      - {b}")
        failed += bool(bad)
    print("上線前檢查：" + (f"{failed} 項沒過，不要部署" if failed else "全部通過"))
    return 1 if failed else 0


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main())
