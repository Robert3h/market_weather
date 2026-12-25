// 比較：勾選幾個指標放在一起看
const CMP_MAX = 5;
function lastLE(days, t) { let lo = 0, hi = days.length - 1, ans = -1; while (lo <= hi) { const m = (lo + hi) >> 1; if (days[m] <= t) { ans = m; lo = m + 1; } else hi = m - 1; } return ans; }
function ndcMonthly(raw) {   // 景氣燈號（每月）→ 比較用的格式：每個月放在該月 1 日，end＝最後一個月的下個月 1 日
  const [y, m] = raw.start.split("-").map(Number), days = [], c = [], l = [];
  raw.s.forEach((v, i) => { if (v != null) { days.push(Date.UTC(y, m - 1 + i, 1) / DAY); c.push(v); l.push(raw.l[i]); } });
  const e = new Date(days[days.length - 1] * DAY);
  return {days, c, l, monthly: true, end: Date.UTC(e.getUTCFullYear(), e.getUTCMonth() + 1, 1) / DAY};
}
function cmpRender(box) {
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const ser = box._sel.filter(c => box._d[c]).map(code => ({code, m: CMP_META[code], d: box._d[code], color: CMP_COLORS[box._slot[code]]}));
  if (!ser.length) { plot.replaceChildren(); readout.textContent = "按「＋ 加指標」挑幾個來比較（最多 5 個）。"; return; }
  const stack = box._mode !== "overlay", r = box._range;
  const lastDay = s => s.d.days[s.d.days.length - 1];
  const ref = ser.reduce((a, b) => lastDay(b) > lastDay(a) ? b : a);   // 用最晚收盤的那個指標對齊日期
  const T0 = r === "MAX" ? Math.max(...ser.map(s => s.d.days[0])) : ref.d.days[startIndex(ref.d.days, r)];   // 最長＝大家都有資料的那天起
  const T1 = lastDay(ref); box._T1 = iso(T1);   // 存圖時寫「資料至」
  for (const s of ser) {
    s.i0 = Math.max(0, lastLE(s.d.days, T0)); s.last = s.d.days.length - 1; s.base = s.d.c[s.i0];
    s.pct = i => (s.d.c[i] - s.base) / (Math.abs(s.base) || 1) * 100;   // 除以絕對值：利差、外資淨口數起點是負的時候，方向才不會相反
    s.isPct = !stack || s.m.kind === "price" || s.m.kind === "vol";
  }
  // 圖例和上下排的順序：依這段期間的漲跌幅由高到低（2026-12-24 Robert）；上下排時，不是用 % 表示的（殖利率、VIX、燈號）排後面、照挑選順序
  ser.sort((a, b) => (b.isPct - a.isPct) || (a.isPct ? b.pct(b.last) - a.pct(a.last) : 0));
  const W = Math.max(plot.clientWidth, 280), pl = 4, pr = 58, pt = 8, pb = ser.some(s => s.d.l) ? 30 : 22, GAP = 18;   // 有景氣燈號色帶時，底下多留一點給日期
  const PH = stack ? (ser.length > 3 ? 84 : 104) : 250;
  const H = pt + (stack ? ser.length * PH + (ser.length - 1) * GAP : PH) + pb;
  const X = day => pl + (day - T0) / Math.max(T1 - T0, 1) * (W - pl - pr);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": "比較：" + ser.map(s => s.m.name).join("、")});
  svg.style.height = H + "px";
  const tickText = (t, step, suf) => { const d = Math.max(0, Math.min(3, -Math.floor(Math.log10(step) + 1e-9))); return t.toLocaleString("en-US", {minimumFractionDigits: d, maximumFractionDigits: d}) + suf; };
  const Xc = day => Math.max(pl, X(day));   // 期間起點前的那一筆（例如上個月的燈號）畫在最左邊
  const line = (s, Y) => {
    let pts;
    if (s.d.monthly) {   // 每月資料畫成階梯：一整個月同一個高度
      pts = [];
      for (let i = s.i0; i <= s.last; i++) {
        const y = Y(i).toFixed(1), x1 = Math.min(X(i < s.last ? s.d.days[i + 1] : s.d.end), W - pr);
        pts.push(Xc(s.d.days[i]).toFixed(1) + "," + y, x1.toFixed(1) + "," + y);
      }
    } else pts = sample(s.i0, s.last + 1, s.d.c, Math.min(800, W * 2)).map(i => Xc(s.d.days[i]).toFixed(1) + "," + Y(i).toFixed(1));
    el("polyline", {points: pts.join(" "), fill: "none", stroke: s.color, "stroke-width": 1.6, "stroke-linejoin": "round"}, svg);
  };
  const strip = (s, y) => {   // 景氣燈號色帶（2026-11-23）：每個月一格，顏色＝當月燈號
    for (let i = s.i0; i <= s.last; i++) {
      const x0 = Xc(s.d.days[i]), x1 = Math.min(X(i < s.last ? s.d.days[i + 1] : s.d.end), W - pr);
      if (x1 > x0) el("rect", {x: x0.toFixed(1), y: y.toFixed(1), width: (x1 - x0 + 0.3).toFixed(2), height: 5, fill: NDC_COLORS[s.d.l[i]]}, svg);
    }
  };
  const labels = [];
  const chg = (s, i) => {   // 上下排的漲跌：照指標自己的單位（%、bp、點、分），小圖和圖例寫一樣的
    const ch = change(s.base, s.d.c[i], s.m.kind, s.m.dg);
    if (s.m.kind === "score") ch.text += " 分";
    return ch;
  };
  if (stack) {
    ser.forEach((s, k) => {
      const top = pt + k * (PH + GAP);
      let lo = Infinity, hi = -Infinity;
      for (let i = s.i0; i <= s.last; i++) { const v = s.d.c[i]; if (v < lo) lo = v; if (v > hi) hi = v; }
      if (lo === hi) { lo -= 1; hi += 1; }
      const pad = (hi - lo) * 0.06; lo -= pad; hi += pad;
      const Yv = v => top + (1 - (v - lo) / (hi - lo)) * PH;
      if (s.d.l) for (const [a, b, k] of [[8.5, 16.5, 0], [16.5, 22.5, 1], [22.5, 31.5, 2], [31.5, 37.5, 3], [37.5, 45.5, 4]]) {
        const y0 = Yv(Math.min(b, hi)), y1 = Yv(Math.max(a, lo));   // 燈號分數區間：9–16 藍、17–22 黃藍、23–31 綠、32–37 黃紅、38–45 紅
        if (y1 > y0) el("rect", {x: pl, y: y0.toFixed(1), width: W - pl - pr, height: (y1 - y0).toFixed(1), fill: NDC_COLORS[k], opacity: 0.14}, svg);
      }
      const ticks = niceTicks(lo, hi, 3), step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
      for (const t of ticks) {
        el("line", {x1: pl, x2: W - pr, y1: Yv(t), y2: Yv(t), stroke: "#262930"}, svg);
        el("text", {x: W - pr + 6, y: Yv(t) + 4}, svg).textContent = tickText(t, step, s.m.suf);
      }
      el("line", {x1: pl, x2: W - pr, y1: Yv(s.base), y2: Yv(s.base), stroke: "#5a5d64", "stroke-dasharray": "3 4"}, svg);
      s.Y = i => Yv(s.d.c[i]);
      line(s, s.Y);
      if (s.d.l) strip(s, top + PH + 3);
      labels.push([top + 13, s, chg(s, s.last)]);
    });
  } else {
    let lo = 0, hi = 0;
    for (const s of ser) for (let i = s.i0; i <= s.last; i++) { const v = s.pct(i); if (v < lo) lo = v; if (v > hi) hi = v; }
    if (lo === hi) { lo -= 1; hi += 1; }
    const Yp = v => pt + (1 - (v - lo) / (hi - lo)) * PH;
    const ticks = niceTicks(lo, hi, 4), step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
    for (const t of ticks) {
      el("line", {x1: pl, x2: W - pr, y1: Yp(t), y2: Yp(t), stroke: t === 0 ? "#5a5d64" : "#262930", "stroke-dasharray": t === 0 ? "3 4" : ""}, svg);
      el("text", {x: W - pr + 6, y: Yp(t) + 4}, svg).textContent = (t > 0 ? "+" : "") + tickText(t, step, "%");
    }
    for (const s of ser) { s.Y = i => Yp(s.pct(i)); line(s, s.Y); }
    for (const s of ser) if (s.d.l) strip(s, pt + PH + 3);
  }
  for (const [y, s, ch] of labels) {   // 每張小圖左上角：名稱＋期間漲跌（最後畫，才不會被線蓋住）
    const t = el("text", {x: pl + 2, y, style: "paint-order:stroke;stroke:#14161a;stroke-width:4px;stroke-linejoin:round;font-size:12px"}, svg);
    const a = el("tspan", {style: `fill:${s.color}`}, t); a.textContent = s.m.name + "  ";
    const b = el("tspan", {style: `fill:${ch.color}`}, t); b.textContent = ch.text;
  }
  timeAxis(svg, T0, T1, X, W, pl, pr, H - 6, pt, H - pb, null);
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dots = ser.map(s => el("circle", {r: 3.5, fill: s.color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg));
  plot.replaceChildren(svg);

  const dot = s => `<span style="color:${s.color}">●</span>`;
  const pctText = v => `${v > 0 ? "▲" : v < 0 ? "▼" : "－"} ${Math.abs(v).toFixed(2)}%`;
  const chgHtml = (s, i) => {
    if (stack) { const ch = chg(s, i); return `<span style="color:${ch.color}">${ch.text}</span>`; }
    const v = s.pct(i);
    return `<span style="color:${v >= 0 ? UP : DN}">${pctText(v)}</span>`;
  };
  const summary = `<b>${RANGE_LABEL[r]}</b>　` + ser.map(s => `<span class="nw">${dot(s)} ${s.m.name} ${chgHtml(s, s.last)}</span>`).join("　") +
    `　<span class="nw" style="color:#8f8d87">${iso(T0)} 起</span>`;
  readout.innerHTML = summary;
  const show = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    const want = T0 + (x - pl) / (W - pl - pr) * (T1 - T0);
    const day = ref.d.days[Math.max(ref.i0, lastLE(ref.d.days, want))];
    vline.setAttribute("x1", X(day)); vline.setAttribute("x2", X(day)); vline.setAttribute("visibility", "visible");
    readout.innerHTML = `<b>${iso(day)}</b>　` + ser.map((s, k) => {
      const i = Math.max(s.i0, lastLE(s.d.days, day));
      dots[k].setAttribute("cx", s.d.monthly ? X(day) : Xc(s.d.days[i])); dots[k].setAttribute("cy", s.Y(i)); dots[k].setAttribute("visibility", "visible");
      const extra = s.d.monthly ? ` ${iso(s.d.days[i]).slice(0, 7)}` : "";   // 每月資料標出是哪個月的
      const light = s.d.l ? ` ${NDC_NAMES[s.d.l[i]]}燈` : "";
      return `<span class="nw">${dot(s)} ${s.m.name}${extra} ${fmt(s.d.c[i], s.m.dg, s.m.suf)}${light} ${chgHtml(s, i)}</span>`;
    }).join("　");
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); dots.forEach(d => d.setAttribute("visibility", "hidden")); readout.innerHTML = summary; };
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("pointercancel", hide);
}
document.querySelectorAll(".cmp").forEach(box => {
  box._d = {}; box._range = "1Y"; box._mode = "stack";
  try { box._sel = JSON.parse(localStorage.getItem("mw_compare")); } catch (e) {}   // 記住上次勾了哪些（只存在這台裝置的瀏覽器）
  if (!Array.isArray(box._sel)) box._sel = CMP_DEFAULT.slice();
  box._sel = box._sel.filter(c => CMP_META[c]).slice(0, CMP_MAX);
  const $ = q => box.querySelector(q), $$ = q => [...box.querySelectorAll(q)], readout = $(".readout");
  const opts = $$(".opt"), picker = $(".picker"), bg = $(".pick-bg"), add = $(".add"), find = $(".picker input"), msg = $(".pmsg");
  const optOf = c => opts.find(o => o.dataset.c === c);
  const norm = x => x.normalize("NFKC").toLowerCase().replace(/臺/g, "台").replace(/[^\p{L}\p{N}]/gu, "");
  const small = matchMedia("(max-width:640px)");
  let tab = $(".ptabs button").dataset.g;
  box._slot = {};   // 指標 → 第幾個顏色。加進來時拿第一個沒人用的顏色，之後不變；移除別的指標也不會換色
  const sync = () => {
    for (const c in box._slot) if (!box._sel.includes(c)) delete box._slot[c];
    for (const c of box._sel) if (!(c in box._slot)) { const used = Object.values(box._slot); box._slot[c] = CMP_COLORS.findIndex((_, i) => !used.includes(i)); }
    const full = box._sel.length >= CMP_MAX;
    opts.forEach(o => {
      const on = box._sel.includes(o.dataset.c);
      o.setAttribute("aria-pressed", on);
      o.style.setProperty("--c", on ? CMP_COLORS[box._slot[o.dataset.c]] : "transparent");
      o.disabled = !on && full;
    });
    $(".plist").replaceChildren(...box._sel.map(c => {
      const chip = document.createElement("span"), x = document.createElement("button");
      chip.className = "pchip"; chip.style.setProperty("--c", CMP_COLORS[box._slot[c]]);
      chip.innerHTML = optOf(c).querySelector(".on").innerHTML;
      x.type = "button"; x.textContent = "×"; x.dataset.x = c; x.setAttribute("aria-label", "移除" + CMP_META[c].name);
      chip.append(x); return chip;
    }));
    $(".cnt").textContent = `${box._sel.length}／${CMP_MAX}` + (full ? "　已選滿，按 × 移除再加" : "");
    $(".done").textContent = `完成 ${box._sel.length}／${CMP_MAX}`;   // 手機選單蓋住上面，選了幾個寫在這裡
    $$(".presets button").forEach(p => p.setAttribute("aria-pressed", p.dataset.set.split(",").sort().join() === [...box._sel].sort().join()));
  };
  const filter = () => {   // 有打字：跨組搜尋；沒打字：看選中的那一組
    const q = norm(find.value); let n = 0;
    opts.forEach(o => { const hit = q ? o.dataset.k.replace(/ /g, "").includes(q) : o.dataset.g === tab; o.hidden = !hit; n += hit; });
    $$(".ptabs button").forEach(t => t.setAttribute("aria-pressed", !q && t.dataset.g === tab));
    msg.hidden = n > 0; msg.textContent = n ? "" : `找不到「${find.value.trim()}」，換個名稱或代號試試。`;
  };
  const showPicker = on => {
    picker.hidden = !on; bg.hidden = !on; add.setAttribute("aria-expanded", on);
    document.documentElement.classList.toggle("pick-lock", on && small.matches);
    if (on) { find.value = ""; filter(); if (!small.matches) find.focus({preventScroll: true}); else $(".done").focus({preventScroll: true}); }
    else add.focus({preventScroll: true});
  };
  add.addEventListener("click", () => showPicker(picker.hidden));
  $(".done").addEventListener("click", () => showPicker(false));
  bg.addEventListener("click", () => showPicker(false));
  small.addEventListener("change", () => document.documentElement.classList.toggle("pick-lock", !picker.hidden && small.matches));
  picker.addEventListener("keydown", e => {
    if (e.isComposing) return;   // 注音選字時的 Enter、Esc 不算
    if (e.key === "Escape") { e.preventDefault(); showPicker(false); }
    else if (e.key === "Enter" && e.target === find) { e.preventDefault(); const o = opts.find(o => !o.hidden); if (norm(find.value) && o && !o.disabled) o.click(); }
    else if (e.key === "Tab" && small.matches) {   // 手機版蓋住整頁：Tab 留在選單裡
      const f = [...picker.querySelectorAll("input,button")].filter(x => !x.disabled && x.offsetParent), a = f[0], z = f[f.length - 1];
      if (e.shiftKey && document.activeElement === a) { e.preventDefault(); z.focus(); } else if (!e.shiftKey && document.activeElement === z) { e.preventDefault(); a.focus(); }
    }
  });
  find.addEventListener("input", filter);
  $$(".ptabs button").forEach(t => t.addEventListener("click", () => { tab = t.dataset.g; find.value = ""; filter(); }));
  const load = () => Promise.all([...box._sel].map(c => box._d[c] || loadSeries(c).then(d => { box._d[c] = c === "ndc" ? ndcMonthly(d) : d; })))
    .then(() => cmpRender(box)).catch(() => { readout.textContent = "走勢資料載入失敗。"; });
  sync();
  const body = box.querySelector(".body"), open = box.querySelector(".open");
  const setOpen = on => {   // 展開／收起比較圖
    body.hidden = !on;
    open.setAttribute("aria-expanded", on);
    open.firstChild.textContent = on ? "收起比較圖" : "看比較圖";
    open.lastChild.textContent = on ? "▴" : "▾";
    if (on) load();
  };
  open.addEventListener("click", () => setOpen(body.hidden));
  const pick = (sel, show) => {   // 換一組選擇：記住、更新按鈕；挑新的就自動展開圖
    box._sel = sel;
    try { localStorage.setItem("mw_compare", JSON.stringify(box._sel)); } catch (e) {}
    sync();
    if (!body.hidden) load(); else if (show) setOpen(true);
  };
  opts.forEach(o => o.addEventListener("click", () => {
    const c = o.dataset.c, on = box._sel.includes(c);
    if (on || box._sel.length < CMP_MAX) pick(on ? box._sel.filter(x => x !== c) : [...box._sel, c], !on);
  }));
  $(".plist").addEventListener("click", e => {
    const c = e.target.dataset.x; if (!c) return;
    const k = box._sel.indexOf(c); pick(box._sel.filter(x => x !== c), false);
    const rest = $$(".plist button"); (rest[Math.min(k, rest.length - 1)] || add).focus({preventScroll: true});   // 鍵盤使用者不會掉焦點
  });
  $$(".presets button").forEach(p => p.addEventListener("click", () => pick(p.dataset.set.split(",").filter(c => CMP_META[c]), true)));
  box.querySelectorAll(".ranges button").forEach(b => b.addEventListener("click", () => {
    box._range = b.dataset.r;
    box.querySelectorAll(".ranges button").forEach(x => x.setAttribute("aria-pressed", x === b));
    cmpRender(box);
  }));
  box.querySelectorAll(".modes button").forEach(b => b.addEventListener("click", () => {
    box._mode = b.dataset.m;
    box.querySelectorAll(".modes button").forEach(x => x.setAttribute("aria-pressed", x === b));
    cmpRender(box);
  }));
});
window.addEventListener("resize", () => setTimeout(() => document.querySelectorAll(".cmp").forEach(box => { if (!box.querySelector(".body").hidden) cmpRender(box); }), 170));
