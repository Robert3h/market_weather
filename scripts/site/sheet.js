/* 指標面板（2026-12-25 磚塊和列表合併）：點磚塊打開走勢圖和細節，看完按 ✕、手機的「上一頁」或 Esc，回到原本的位置。
   網址會變成 #i-代號：分享出去的連結、維修日誌的「去看看」、頁首的「景氣」都是同一個入口 */
(function(){
  const dlg=document.getElementById('sheet'); if(!dlg||!dlg.showModal) return;   // 很舊的瀏覽器沒有這種面板：磚塊照樣看得到數字
  const root=document.documentElement, body=dlg.querySelector('.sh-body'), inds=[...dlg.querySelectorAll('.ind')];
  const prev=dlg.querySelector('.sh-prev'), next=dlg.querySelector('.sh-next');
  let cur=null, moved=false;   // 現在看的指標；有沒有按過上一個／下一個
  const label=(b,s,word)=>{ b.disabled=!s; const t=s?word+'：'+s.dataset.name:word; b.setAttribute('aria-label',t); b.title=t; };
  function show(s,keep){
    cur=s; inds.forEach(x=>{ x.hidden=x!==s; });
    const i=inds.indexOf(s); label(prev,inds[i-1],'上一個'); label(next,inds[i+1],'下一個');
    dlg.setAttribute('aria-label',s.dataset.name);
    if(!dlg.open){ root.classList.add('sheet-on'); dlg.showModal(); }
    body.scrollTop=0;
    const box=s.querySelector('.chart,.ndc'); if(box&&box._open) box._open();   // 面板打開之後才畫：圖要量得到寬度
    // 焦點放在標題，報讀軟體會唸出名稱；一直按「下一個」時（keep）留在按鈕上，按到底才換回標題
    const a=document.activeElement; if(!keep||a.disabled||!dlg.contains(a)) s.querySelector('h2').focus({preventScroll:true});
  }
  function hide(){
    if(!cur) return;
    const t=document.querySelector('a.tile[href="#'+cur.id+'"],a.season[href="#'+cur.id+'"]'); cur=null;
    if(dlg.open) dlg.close();
    root.classList.remove('sheet-on');
    if(t){ t.focus({preventScroll:true}); if(moved) t.scrollIntoView({block:'nearest'}); }   // 換過指標才需要捲到那一塊；沒換過就停在原地
  }
  const go=(s,push,keep)=>{ if(push) history.pushState({sheet:1},'','#'+s.id); else history.replaceState(history.state,'','#'+s.id); show(s,keep); };
  // 關掉：從這一頁打開的就退回上一步（手機按「上一頁」也是同一步）；別的地方連過來的，把網址的 #i-代號 拿掉
  const leave=()=>{ const pushed=history.state&&history.state.sheet; hide();
    if(pushed) history.back(); else history.replaceState(null,'',location.href.split('#')[0]); };
  const sync=()=>{ const id=decodeURIComponent(location.hash.slice(1)), s=inds.find(x=>x.id===id);
    if(s){ if(s!==cur){ if(!cur) moved=false; show(s); } } else hide(); };
  document.addEventListener('click',e=>{   // 按住 Ctrl、Shift 或滑鼠中鍵（開新分頁）照瀏覽器原本的
    const a=e.target.closest('a[href^="#i-"]'); if(!a||e.button||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey) return;
    const s=inds.find(x=>'#'+x.id===a.hash); if(!s) return;
    e.preventDefault(); moved=false; go(s,!cur);
  });
  const step=n=>{ const s=inds[inds.indexOf(cur)+n]; if(s){ moved=true; go(s,false,true); } };
  prev.addEventListener('click',()=>step(-1)); next.addEventListener('click',()=>step(1));
  dlg.querySelector('.sh-x').addEventListener('click',leave);
  dlg.addEventListener('cancel',e=>{ if(e.target===dlg){ e.preventDefault(); leave(); } });   // Esc、Android 的返回手勢
  dlg.addEventListener('close',()=>{ if(cur) leave(); });
  let out=false;   // 點面板外面關掉；在圖上拖曳、放開時滑到外面不算
  dlg.addEventListener('pointerdown',e=>{ out=e.target===dlg; });
  dlg.addEventListener('click',e=>{ if(out&&e.target===dlg) leave(); });
  addEventListener('popstate',sync); addEventListener('hashchange',sync);
  sync();
})();
