(function(){
  const b=document.querySelector('.share-site'), msg=document.querySelector('.share-msg'); if(!b) return;
  const say=t=>{ msg.textContent=t; msg.hidden=false; clearTimeout(say.t); say.t=setTimeout(()=>{ msg.hidden=true; },3500); };
  b.addEventListener('click',()=>{
    const f=location.pathname.split('/').pop(), url='https://robert3h.github.io/market_weather/'+(f==='index.html'?'':f);
    const d=document.querySelector('meta[property="og:description"]'), title=document.title;
    if(navigator.share){ navigator.share({title, text: d ? d.content : title, url}).catch(()=>{}); return; }
    (navigator.clipboard?navigator.clipboard.writeText(url):Promise.reject()).then(()=>say('已複製網址，可以貼到 LINE'),()=>say(url));
  });
})();
