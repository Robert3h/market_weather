/* 指標分組收合：記住每一組上次是開還是關（localStorage「mw_groups」，只存在這台裝置的瀏覽器） */
(function(){
  let st={}; try{ st=JSON.parse(localStorage.getItem('mw_groups'))||{}; }catch(e){}
  document.querySelectorAll('details.grp').forEach(d=>{
    if(typeof st[d.id]==='boolean') d.open=st[d.id];
    d.addEventListener('toggle',()=>{ st[d.id]=d.open; try{ localStorage.setItem('mw_groups',JSON.stringify(st)); }catch(e){} });
  });
  /* 點磚塊或組名：打開那一組、那一行，捲過去 */
  document.querySelectorAll('.overview a[href^="#"]').forEach(a=>a.addEventListener('click',e=>{
    const id=a.getAttribute('href').slice(1), t=document.getElementById(id); if(!t) return;
    e.preventDefault(); history.replaceState(null,'','#'+id); openTo(t);
  }));
})();
