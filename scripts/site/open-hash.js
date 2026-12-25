/* 網址帶 #代號 時打開那一塊；外面的組收起來也一起打開（維修日誌的卡片；首頁的指標改用面板，見 sheet.js） */
function openTo(t){ for(let p=t;p;p=p.parentElement) if(p.tagName==='DETAILS') p.open=true; requestAnimationFrame(()=>t.scrollIntoView()); }
(function(){
  const closed=t=>{ for(let p=t;p;p=p.parentElement) if(p.tagName==='DETAILS'&&!p.open) return true; return false; };
  const open=()=>{ const id=decodeURIComponent(location.hash.slice(1)), t=id&&document.getElementById(id);
    if(t&&closed(t)) openTo(t); };
  open(); addEventListener('hashchange',open);
})();
