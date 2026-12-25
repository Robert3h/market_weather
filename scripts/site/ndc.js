// 景氣燈號：每月一根長條（顏色＝燈號），另一個模式畫領先、同時指標
function ndcRender(box) {
  const data = box._data; if (!data) return;
  const lead = box._mode === "lead", n = data.s.length, last = n - 1;
  const [y0, m0] = data.start.split("-").map(Number);
  const ym = i => { const t = y0 * 12 + m0 - 1 + i; return Math.floor(t / 12) + "-" + String(t % 12 + 1).padStart(2, "0"); };
  const first = data.s.findIndex(v => v != null);
  const months = {"1Y":12,"3Y":36,"5Y":60,"10Y":120,"20Y":240}[box._range];
  const i0 = Math.max(lead ? 0 : first, months ? n - months : 0);
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const W = Math.max(plot.clientWidth, 280), H = 220, pl = 4, pr = 58, pt = 10, pb = 24;
  const cnt = n - i0, slot = (W - pl - pr) / cnt;
  const X = i => pl + (i - i0 + 0.5) * slot;
  let lo, hi;
  if (lead) {
    lo = Infinity; hi = -Infinity;
    for (let i = i0; i < n; i++) for (const v of [data.ld[i], data.co[i]]) if (v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    lo = Math.min(lo, 100); hi = Math.max(hi, 100); const pad = (hi - lo) * 0.05 || 1; lo -= pad; hi += pad;
  } else { lo = 8; hi = 45; }   // 最低分是 9，底線放 8，9 分的月份才看得到長條
  const Y = v => pt + (1 - (v - lo) / (hi - lo)) * (H - pt - pb);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `景氣${lead ? "領先指標" : "燈號"}：${ym(i0)} 到 ${ym(last)}`});
  if (lead) {
    const ticks = niceTicks(lo, hi, 4);
    for (const t of ticks) {
      el("line", {x1: pl, x2: W - pr, y1: Y(t), y2: Y(t), stroke: t === 100 ? "#5a5d64" : "#262930", "stroke-dasharray": t === 100 ? "3 4" : ""}, svg);
      el("text", {x: W - pr + 6, y: Y(t) + 4}, svg).textContent = t;
    }
    for (const [key, col] of [["co", NDC_COIN], ["ld", NDC_LEAD]]) {
      const p = []; for (let i = i0; i < n; i++) if (data[key][i] != null) p.push(X(i).toFixed(1) + "," + Y(data[key][i]).toFixed(1));
      el("polyline", {points: p.join(" "), fill: "none", stroke: col, "stroke-width": 1.6, "stroke-linejoin": "round"}, svg);
    }
  } else {
    for (const [v, t] of [[17, "17"], [23, "23"], [32, "32"], [38, "38"]]) {   // 燈號分界：黃藍、綠、黃紅、紅的起點
      el("line", {x1: pl, x2: W - pr, y1: Y(v - 0.5), y2: Y(v - 0.5), stroke: "#262930"}, svg);
      el("text", {x: W - pr + 6, y: Y(v - 0.5) + 4}, svg).textContent = t;
    }
    const bw = Math.max(slot * 0.78, 0.8);
    for (let i = i0; i < n; i++) if (data.s[i] != null)
      el("rect", {x: (X(i) - bw / 2).toFixed(2), y: Y(data.s[i]).toFixed(1), width: bw.toFixed(2), height: (Y(8) - Y(data.s[i])).toFixed(1), fill: NDC_COLORS[data.l[i]]}, svg);
  }
  el("text", {x: pl, y: H - 6}, svg).textContent = ym(i0);
  el("text", {x: W - pr, y: H - 6, "text-anchor": "end"}, svg).textContent = ym(last);
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  plot.replaceChildren(svg);

  const lastScored = data.s.map((v, i) => v != null ? i : -1).filter(i => i >= 0).pop();
  const dot = (k) => `<span style="color:${NDC_COLORS[k]}">●</span>`;
  let summary;
  if (lead) {
    const li = data.ld.map((v, i) => v != null ? i : -1).filter(i => i >= 0).pop();
    const d6 = li >= 6 && data.ld[li - 6] != null ? data.ld[li] - data.ld[li - 6] : null;
    summary = `<b>${ym(li)}</b>　領先 ${data.ld[li].toFixed(2)}　同時 ${data.co[li] != null ? data.co[li].toFixed(2) : "—"}` +
      (d6 != null ? `　<span class="nw"><span style="color:#8f8d87">領先較半年前</span> ${d6 >= 0 ? "+" : "−"}${Math.abs(d6).toFixed(2)}</span>` : "");
  } else {
    const c = [0, 0, 0, 0, 0]; for (let i = i0; i < n; i++) if (data.l[i] != null) c[data.l[i]]++;
    const order = [4, 3, 2, 1, 0];
    summary = `<b>${ym(i0)} 起</b>　` + order.filter(k => c[k]).map(k => `<span class="nw">${dot(k)} ${NDC_NAMES[k]} ${c[k]}</span>`).join("　") +
      `　<span style="color:#8f8d87">（個月）</span>　<span class="nw"><span style="color:#8f8d87">最新</span> ${NDC_NAMES[data.l[lastScored]]}燈連續 ${box.dataset.streak} 個月</span>`;
  }
  readout.innerHTML = summary;
  const show = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    const i = Math.max(i0, Math.min(last, Math.floor(i0 + (x - pl) / slot)));
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("visibility", "visible");
    readout.innerHTML = lead
      ? `<b>${ym(i)}</b>　領先 ${data.ld[i] != null ? data.ld[i].toFixed(2) : "—"}　同時 ${data.co[i] != null ? data.co[i].toFixed(2) : "—"}`
      : data.s[i] != null ? `<b>${ym(i)}</b>　${dot(data.l[i])} ${NDC_NAMES[data.l[i]]}燈　${data.s[i]} 分` : `<b>${ym(i)}</b>　還沒公布`;
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); readout.innerHTML = summary; };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("pointercancel", hide);
}
document.querySelectorAll(".ndc").forEach(box => {
  box._range = "5Y"; box._mode = "signal";
  box._open = () => {   // 面板打開時呼叫（sheet.js）
    if (box._data) return ndcRender(box);
    loadSeries("ndc").then(d => { box._data = d; if (!box.closest("[hidden]")) ndcRender(box); })
      .catch(() => { box.querySelector(".readout").textContent = "景氣資料載入失敗。"; });
  };
  box.querySelectorAll(".ranges button").forEach(b => b.addEventListener("click", () => {
    box._range = b.dataset.r;
    box.querySelectorAll(".ranges button").forEach(x => x.setAttribute("aria-pressed", x === b));
    ndcRender(box);
  }));
  box.querySelectorAll(".modes button").forEach(b => b.addEventListener("click", () => {
    box._mode = b.dataset.m;
    box.querySelectorAll(".modes button").forEach(x => x.setAttribute("aria-pressed", x === b));
    box.querySelectorAll(".legend").forEach(l => { l.hidden = l.dataset.for !== box._mode; });
    ndcRender(box);
  }));
});
window.addEventListener("resize", () => setTimeout(() => document.querySelectorAll(".sheet[open] .ind:not([hidden]) > .ndc").forEach(b => { if (b._data) ndcRender(b); }), 160));
