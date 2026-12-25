(() => {
  const wrap = document.querySelector(".calwrap"); if (!wrap) return;
  const tip = wrap.querySelector(".caltip"); let pinned = null;
  const show = c => { tip.textContent = c.dataset.tip; tip.hidden = false;
    tip.style.top = (c.offsetTop + c.offsetHeight + 6) + "px"; };
  const hide = () => { if (!pinned) tip.hidden = true; };
  wrap.querySelectorAll(".cell").forEach(c => {
    c.addEventListener("mouseenter", () => show(c));
    c.addEventListener("mouseleave", hide);
    c.addEventListener("focus", () => show(c));
    c.addEventListener("blur", hide);
    c.addEventListener("click", e => { e.stopPropagation(); pinned = pinned === c ? null : c; pinned ? show(c) : (tip.hidden = true); });
  });
  document.addEventListener("click", () => { pinned = null; tip.hidden = true; });
})();
