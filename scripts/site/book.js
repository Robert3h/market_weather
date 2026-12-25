(function(){
  const bk=document.querySelector('.bk'); if(!bk) return;
  const $=q=>bk.querySelector(q), stage=$('.bk-stage'), book=$('.bk-book'), L=$('.bk-l'), R=$('.bk-r'), leaf=$('.bk-leaf'), F=$('.bk-f'), B=$('.bk-b');
  const picks=[...bk.querySelectorAll('.bk-pick button')], prev=$('.prev'), next=$('.next'), pos=$('.pos'), jump=$('select'), fs=$('.fs');
  const calm=matchMedia('(prefers-reduced-motion: reduce)');
  const decks={}; bk.querySelectorAll('.bk-strip').forEach(s=>decks[s.dataset.r]={imgs:[...s.querySelectorAll('img')].map(i=>({src:i.getAttribute('src'),alt:i.alt,t:i.dataset.t})), a:+s.dataset.a, toc:JSON.parse(s.dataset.toc||'null')});
  // c＝翻過了幾張紙。攤開兩頁：左邊是第 2c 頁、右邊是第 2c+1 頁；一次一頁：就是第 c+1 頁（c 從 0 算）
  let live=!('IntersectionObserver' in window);   // 捲到書附近才開始載圖
  let r=innerHeight<480&&decks['16x9']?'16x9':(decks['4x5']?'4x5':'16x9'), two=false, c=0, busy=false;
  const D=()=>decks[r], N=()=>D().imgs.length, last=()=>two?Math.floor(N()/2):N()-1;
  const left=k=>two?2*k-1:-1, right=k=>two?2*k:k, pageOf=k=>Math.min(N()-1,two?Math.max(0,2*k-1):k), at=p=>two?Math.ceil(p/2):p;
  function put(el,i,links){   // 把第 i 頁（從 0 算）放進一面；links＝目錄頁放上可以點的區塊
    el.querySelectorAll('.bk-go').forEach(b=>b.remove());
    const im=el.querySelector('img'), p=D().imgs[i];
    if(!p){ el.hidden=!el.classList.contains('bk-face'); im.removeAttribute('src'); im.alt=''; return; }
    el.hidden=false; if(live&&im.getAttribute('src')!==p.src) im.src=p.src; im.alt=links?p.alt:'';
    const toc=D().toc;
    if(links&&toc&&toc.at===i+1) toc.rows.forEach(t=>{ const b=document.createElement('button'); b.type='button'; b.className='bk-go'; b.setAttribute('aria-label','翻到「'+t.name+'」，第 '+t.page+' 頁');
      b.style.cssText=`left:${t.x}%;top:${t.y}%;width:${t.w}%;height:${t.h}%`; b.dataset.p=t.page-1; el.append(b); });
  }
  const shift=k=>two?(k===0?-25:right(k)>=N()?25:0):0;   // 只有封面或封底時，把那一頁放到正中間
  function render(){
    put(L,left(c),true); put(R,right(c),true); leaf.hidden=true; stage.style.setProperty('--sh',0);
    book.style.transform=`translateX(${shift(c)}%)`;
    const a=left(c), b=right(c), shown=[a,b].filter(i=>i>=0&&i<N()).map(i=>i+1);
    pos.textContent=shown.join('–')+' / '+N(); prev.disabled=c===0;
    next.textContent=c===last()?'↺':'›'; next.setAttribute('aria-label',c===last()?'回到封面':'下一頁'); jump.value=pageOf(c);
    if(live) for(let k=c-2;k<=c+3;k++) [left(k),right(k)].forEach(i=>{ const p=D().imgs[i]; if(p&&!p.pre){ p.pre=new Image(); p.pre.src=p.src; } });   // 前後幾頁先載好，翻的時候才不會空白
  }
  let turn=null;   // 正在翻的那張紙：{to, dir, t}，t＝0 還沒翻、1 翻完
  function begin(to){
    live=true;
    const dir=to>c?1:-1, lo=dir>0?c:to, hi=dir>0?to:c;
    turn={to,dir,t:0};
    put(L,left(lo)); put(R,right(hi)); put(F,right(lo)); put(B,two?left(hi):-1); leaf.hidden=false; angle(0);
  }
  function angle(t){
    turn.t=t; const k=turn.dir>0?t:1-t;
    leaf.style.transform=`rotateY(${-k*(two?180:92)}deg)`;
    stage.style.setProperty('--sh',(two?Math.sin(Math.PI*k)*.5:k*.5).toFixed(3));
  }
  function settle(end){   // 從現在的角度翻到底（end=1）或放回去（end=0）
    busy=true; const from=turn.t, ms=Math.max(140,(two?760:460)*Math.abs(end-from)), t0=performance.now();
    if(end) book.style.transform=`translateX(${shift(turn.to)}%)`;
    const done=()=>{ if(end) c=turn.to; turn=null; busy=false; render(); };
    if(calm.matches){ done(); return; }
    requestAnimationFrame(function step(now){
      const x=Math.min(1,Math.max(0,(now-t0)/ms)), e=x<.5?2*x*x:1-Math.pow(-2*x+2,2)/2;
      angle(from+(end-from)*e); if(x<1) requestAnimationFrame(step); else done();
    });
  }
  function headH(){   // 頁首＋捲下去才出現的段落選單
    const h=document.querySelector('.site-header'), m=document.querySelector('.toc-menu'), bar=m&&m.closest('.tw')&&m.closest('.tw').parentElement;
    return (h?h.offsetHeight:0)+(bar?bar.offsetHeight:0);
  }
  function align(){   // 翻頁時，書如果沒有整本在畫面裡，順手捲到頁首下面，不用自己對位置
    if(bk.classList.contains('full')) return;
    const top=headH(), b=stage.getBoundingClientRect(), end=$('.bk-ctl').getBoundingClientRect().bottom;
    if(b.top<top-1||end>innerHeight) scrollBy({top:b.top-top,behavior:calm.matches?'auto':'smooth'});
  }
  function go(to){ to=Math.max(0,Math.min(last(),to)); if(busy||turn||to===c) return; align(); begin(to); settle(1); }
  const fwd=()=>go(c===last()?0:c+1), back=()=>go(c-1);
  function fit(){   // 書的大小：寬度和高度都塞得下；直式夠寬就攤開兩頁
    const p=turn||busy?null:pageOf(c), full=bk.classList.contains('full'), W=stage.clientWidth, a=D().a;
    const H=innerHeight-(full?$('.bk-ctl').offsetHeight+26:headH()+$('.bk-ctl').offsetHeight+56);
    const was=two; two=r==='4x5'&&W>=720;
    const h=Math.max(full?160:Math.min(420,W/a,innerHeight-24),Math.min(H,(two?W/2:W)/a)), w=Math.min(two?W/2:W,h*a);
    book.style.width=(two?2*w:w)+'px'; book.style.height=w/a+'px'; bk.classList.toggle('bk-one',!two);
    if(p!==null){ if(was!==two) c=at(p); render(); }
  }
  function show(v){ const p=decks[v].imgs.length===N()?pageOf(c):0; r=v;   // 兩個版本頁數不同（內容不是一對一）就從封面開始
    jump.replaceChildren(...D().imgs.map((x,i)=>new Option((i+1)+'　'+x.t,i))); picks.forEach(b=>b.setAttribute('aria-pressed',b.dataset.r===v)); two=false; c=0; fit(); c=at(Math.min(p,N()-1)); render(); }
  picks.forEach(b=>b.addEventListener('click',()=>{ if(!busy&&!turn) show(b.dataset.r); }));
  prev.addEventListener('click',back); next.addEventListener('click',fwd);
  jump.addEventListener('change',()=>go(at(+jump.value)));
  // 拖著翻：手指或滑鼠左右拉，紙跟著走；放開時超過一點點就翻過去，不然放回來。放大（兩指縮放）看的時候不翻頁
  let d=null, dragged=false;
  const zoomed=()=>window.visualViewport&&visualViewport.scale>1.05;
  if(window.visualViewport) visualViewport.addEventListener('resize',()=>{ stage.style.touchAction=zoomed()?'auto':''; });
  stage.addEventListener('pointerdown',e=>{ dragged=false; if(e.button||!e.isPrimary||busy||turn||zoomed()) { d=null; return; } d={x:e.clientX,y:e.clientY,id:e.pointerId,time:e.timeStamp}; });
  stage.addEventListener('pointermove',e=>{
    if(!d||e.pointerId!==d.id) return; const dx=e.clientX-d.x;
    if(!turn){ if(Math.abs(dx)<8||Math.abs(dx)<Math.abs(e.clientY-d.y)) return; const to=c+(dx<0?1:-1); dragged=true; if(to<0||to>last()){ d=null; return; } begin(to); try{ stage.setPointerCapture(d.id); }catch(x){} }
    angle(Math.max(0,Math.min(1,-dx*turn.dir/(book.clientWidth*(two?.8:.9)))));
  });
  const drop=e=>{ if(!d||e.pointerId!==d.id) return; const o=d; d=null; if(turn&&!busy) settle(e.type==='pointerup'&&(turn.t>.25||(turn.t>.06&&e.timeStamp-o.time<260))?1:0); };
  stage.addEventListener('pointerup',drop); stage.addEventListener('pointercancel',drop);
  stage.addEventListener('click',e=>{
    if(dragged||zoomed()){ dragged=false; return; }
    const g=e.target.closest('.bk-go'); if(g){ go(at(+g.dataset.p)); return; }
    const b=stage.getBoundingClientRect(); if((e.clientX-b.left)/b.width<(two?.5:.3)&&c>0) back(); else fwd();
  });
  bk.addEventListener('keydown',e=>{ if(e.target===jump) return; if(e.key==='ArrowRight'){ fwd(); e.preventDefault(); } if(e.key==='ArrowLeft'){ back(); e.preventDefault(); } });
  // 全螢幕：iPhone 的 Safari 不支援真的全螢幕，就把書鋪滿整個畫面。橫式在 Android 順便轉成橫的
  function full(on){ bk.classList.toggle('full',on); document.documentElement.classList.toggle('bk-lock',on); fs.textContent=on?'離開':'全螢幕'; fs.setAttribute('aria-label',on?'離開全螢幕':'全螢幕'); fit();
    const o=screen.orientation; if(!on&&o&&o.unlock) try{ o.unlock(); }catch(e){} }
  const lock=()=>{ const o=screen.orientation; fit(); if(r==='16x9'&&o&&o.lock) o.lock('landscape').catch(()=>{}); };
  fs.addEventListener('click',()=>{ const on=!bk.classList.contains('full');
    full(on); if(on&&bk.requestFullscreen) bk.requestFullscreen().then(lock,()=>{}); if(!on&&document.fullscreenElement) document.exitFullscreen().catch(()=>{}); });
  document.addEventListener('fullscreenchange',()=>{ if(!document.fullscreenElement&&bk.classList.contains('full')) full(false); else fit(); });
  document.addEventListener('keydown',e=>{ if(e.key==='Escape'&&bk.classList.contains('full')) full(false); });
  let rt; addEventListener('resize',()=>{ clearTimeout(rt); rt=setTimeout(fit,120); });
  addEventListener('load',()=>{ if(!turn&&!busy) fit(); });   // 段落選單比較晚才放進頁首，載入完再量一次高度
  bk.classList.add('on'); stage.hidden=false; $('.bk-ctl').hidden=false; $('.bk-pick').hidden=false; $('.bk-tip').hidden=false; show(r);
  if(!live) new IntersectionObserver((es,o)=>{ if(es.some(e=>e.isIntersecting)){ o.disconnect(); live=true; if(!turn&&!busy) render(); } },{rootMargin:'900px 0px'}).observe(stage);
})();
