(function(){
  const nav=document.querySelector(".lb-topics"); if(!nav) return; nav.hidden=false;
  const pick=t=>{
    nav.querySelectorAll("button").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.t===t)));
    document.querySelectorAll(".mx-list").forEach(ul=>{
      let n=0; ul.querySelectorAll(":scope>li").forEach(li=>{ const on=!t||li.dataset.t===t; li.hidden=!on; if(on) n++; });
      ul.closest("section").hidden=!n;
    });
  };
  nav.addEventListener("click",e=>{ const b=e.target.closest("button"); if(b) pick(b.dataset.t); });
  addEventListener("hashchange",()=>{ const c=document.getElementById(decodeURIComponent(location.hash.slice(1))); if(c&&c.closest("li[hidden]")){ pick(""); openTo(c); } });
})();
