(function(){
  const root=document.documentElement, box=document.querySelector('.dset'); if(!box) return;
  // 顯示設定（2026-12-25）：按一下打開；點外面或按 Esc 關掉。選了馬上變，記在瀏覽器
  const dbtn=box.querySelector('.dset-btn'), panel=box.querySelector('.dset-panel');
  const openSet=o=>{ panel.hidden=!o; dbtn.setAttribute('aria-expanded',String(o)); };
  dbtn.addEventListener('click',()=>openSet(panel.hidden));
  document.addEventListener('click',e=>{ if(!box.contains(e.target)) openSet(false); });
  box.addEventListener('keydown',e=>{ if(e.key==='Escape'&&!panel.hidden){ openSet(false); dbtn.focus(); } });
  const themeBtns=box.querySelectorAll('.theme-seg button');
  const paint=()=>{ const now=root.getAttribute('data-theme')==='light'?'light':'dark'; themeBtns.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.v===now))); };
  themeBtns.forEach(b=>b.addEventListener('click',()=>{ root.setAttribute('data-theme',b.dataset.v);
    try{ localStorage.setItem('theme',b.dataset.v); }catch(e){} paint(); }));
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
  // 漲跌顏色：綠漲紅跌（美股習慣）｜紅漲綠跌（台股習慣），按鈕上的 ▲▼ 跟著變色
  const g=document.querySelector('.updn'); if(!g) return;
  const paintU=()=>{ const us=root.getAttribute('data-updn')==='us';
    g.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String((b.dataset.v==='us')===us)));
  };
  g.querySelectorAll('button').forEach(b=>b.addEventListener('click',()=>{ const us=b.dataset.v==='us';
    if(us) root.setAttribute('data-updn','us'); else root.removeAttribute('data-updn');
    try{ localStorage.setItem('updn2',us?'us':'tw'); }catch(e){} paintU(); }));
  paintU();
})();
