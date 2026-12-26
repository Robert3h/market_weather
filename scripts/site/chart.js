window.MW_SERIES = window.MW_SERIES || {};
const DAY = 86400000, SVGNS = "http://www.w3.org/2000/svg";
const SITE = "https://robert3h.github.io/market_weather/";   // 分享出去的連結一律用線上網址（本機預覽也一樣）
const RANGE_LABEL = {"5D":"5天","1M":"1個月","3M":"3個月","6M":"6個月","YTD":"今年以來","1Y":"1年","3Y":"3年","5Y":"5年","10Y":"10年","20Y":"20年","MAX":"最長"};
const loading = {};

// 點開才載入那個指標的完整歷史（website/series/<代號>.js）
function loadSeries(code) {
  if (MW_SERIES[code]) return Promise.resolve(decode(MW_SERIES[code]));
  if (!loading[code]) loading[code] = new Promise((ok, fail) => {
    const s = document.createElement("script");
    s.src = "series/" + code + ".js?v=__BUILD__";
    s.onload = () => MW_SERIES[code] ? ok(decode(MW_SERIES[code])) : fail();
    s.onerror = fail;
    document.head.appendChild(s);
  });
  return loading[code];
}
function decode(raw) {            // 日期是「和前一筆差幾天」，還原成 1970 起的天數（景氣燈號是每月資料，沒有 d，不用還原）
  if (!raw.days && raw.d) { let t = 0; raw.days = raw.d.map(x => (t += x)); }
  return raw;
}
const iso = day => new Date(day * DAY).toISOString().slice(0, 10);

// 走勢圖底下的時間刻度（2026-12-18 Robert：「依照不同區間，在底下標記 m 月、y 年」）。看盤軟體常見的做法：
//   1 個半月以內標日期（12/15）；1 年左右標月份（12月、2026年1月：跨年那格和最左邊那格帶年份）；更長標年份（2025年）。
//   太擠就自動隔幾個標一次（手機 1 年＝每 2 個月）。每個刻度畫一條淡淡的直線，方便對到圖上。
// d0、d1：起訖日（天數）；xOf(day)：那天在圖上的 x（交易日圖回傳那天或之後第一個交易日的位置）；
// tdays：交易日清單（只有標日期時用，避免把週末標在週一的位置），沒有就跳過週末。
function timeAxis(svg, d0, d1, xOf, W, pl, pr, y, gTop, gBot, tdays) {
  const tw = t => [...t].reduce((w, ch) => w + (ch.charCodeAt(0) > 255 ? 11 : 6.3), 0);   // 11px 字大約寬度
  const span = Math.max(d1 - d0, 1), room = W - pl - pr, pxDay = room / span;
  const U = (yy, mm, dd) => Date.UTC(yy, mm, dd) / DAY, D = d => new Date(d * DAY);
  const ticks = [];   // {d, long, short}
  if (span <= 45) {
    const cand = tdays ? tdays.filter(d => d >= d0 && d <= d1) : [];
    if (!tdays) for (let d = d0; d <= d1; d++) { const w = D(d).getUTCDay(); if (w && w < 6) cand.push(d); }
    const per = room / Math.max(cand.length, 1), k = Math.max(1, Math.ceil(40 / per));
    for (let j = cand.length - 1; j >= 0; j -= k) { const t = D(cand[j]); const lb = `${t.getUTCMonth() + 1}/${t.getUTCDate()}`; ticks.unshift({d: cand[j], long: lb, short: lb}); }
  } else if (span <= 400) {
    const step = [1, 2, 3, 6].find(k => k * 30.4 * pxDay >= 36) || 6;
    const a = D(d0);
    for (let yy = a.getUTCFullYear(), mm = a.getUTCMonth() + 1; ; mm++) {
      if (mm > 11) { yy++; mm = 0; }
      const d = U(yy, mm, 1); if (d > d1) break;
      if (mm % step) continue;
      const first = !ticks.length;
      ticks.push({d, long: mm === 0 || first ? `${yy}年${mm + 1}月` : `${mm + 1}月`, short: mm === 0 ? `${yy}年` : `${mm + 1}月`});
    }
  } else {
    const step = [1, 2, 5, 10, 20].find(k => k * 365.25 * pxDay >= 46) || 20;
    for (let yy = D(d0).getUTCFullYear() + 1; U(yy, 0, 1) <= d1; yy++)
      if (yy % step === 0) ticks.push({d: U(yy, 0, 1), long: `${yy}年`, short: `${yy}年`});
  }
  const pos = ticks.map(t => ({...t, x: xOf(t.d)})).filter(t => t.x != null && t.x >= pl - 0.5 && t.x <= W - pr + 0.5);
  let lastR = -Infinity;
  pos.forEach((t, k) => {
    const nx = k + 1 < pos.length ? pos[k + 1].x - tw(pos[k + 1].short) / 2 - 6 : W;
    let lb = tw(t.long) / 2 + t.x <= nx ? t.long : t.short;
    let w = tw(lb), left = Math.max(t.x - w / 2, pl), anchor = left > t.x - w / 2 ? "start" : "middle";
    if (left + w > W - 2) { left = W - 2 - w; anchor = "end"; }
    if (left < lastR + 6) return;   // 和前一個標籤疊到：這個不標
    lastR = left + w;
    svg.prepend(el("line", {x1: t.x.toFixed(1), x2: t.x.toFixed(1), y1: gTop, y2: gBot, stroke: "#1f2227"}, svg));   // 放最底層，不蓋到走勢線
    el("text", {x: anchor === "start" ? left : anchor === "end" ? W - 2 : t.x, y, "text-anchor": anchor}, svg).textContent = lb;
  });
}

// 區間起點：最後一個「日期 <= 目標日」的交易日（和 Google 財經一樣拿那天收盤當基準）
function startIndex(days, r) {
  const n = days.length;
  if (r === "MAX") return 0;
  if (r === "5D") return Math.max(0, n - 6);
  const L = new Date(days[n - 1] * DAY);
  const y = L.getUTCFullYear(), m = L.getUTCMonth(), d = L.getUTCDate();
  let target;
  if (r === "YTD") target = Date.UTC(y, 0, 1) / DAY - 1;      // 去年最後一天
  else {
    const mm = m - {"1M":1,"3M":3,"6M":6,"1Y":12,"3Y":36,"5Y":60}[r];
    const dim = new Date(Date.UTC(y, mm + 1, 0)).getUTCDate();
    target = Date.UTC(y, mm, Math.min(d, dim)) / DAY;
  }
  let lo = 0, hi = n - 1, ans = 0;
  while (lo <= hi) { const mid = (lo + hi) >> 1; if (days[mid] <= target) { ans = mid; lo = mid + 1; } else hi = mid - 1; }
  return ans;
}

// 點太多（例如最長 1 萬多天）時，每一小段只留最高和最低，畫起來一樣但快很多
function sample(i0, n, c, maxPts) {
  const len = n - i0;
  if (len <= maxPts) return Array.from({length: len}, (_, k) => i0 + k);
  const buckets = Math.floor(maxPts / 2), size = len / buckets, out = [i0];
  for (let b = 0; b < buckets; b++) {
    const s = i0 + Math.floor(b * size), e = Math.min(n, i0 + Math.floor((b + 1) * size));
    let mi = s, ma = s;
    for (let i = s; i < e; i++) { if (c[i] < c[mi]) mi = i; if (c[i] > c[ma]) ma = i; }
    if (mi === ma) out.push(mi); else out.push(Math.min(mi, ma), Math.max(mi, ma));
  }
  out.push(n - 1);
  return out;
}

function sma(c, n) {              // 簡單移動平均：前 n 天收盤的平均，不足 n 天是 null
  const out = new Array(c.length).fill(null); let sum = 0;
  for (let i = 0; i < c.length; i++) { sum += c[i]; if (i >= n) sum -= c[i - n]; if (i >= n - 1) out[i] = sum / n; }
  return out;
}
function niceTicks(lo, hi, count) {
  const span = hi - lo || Math.abs(hi) || 1, raw = span / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw))), e = raw / mag;
  const step = (e < 1.5 ? 1 : e < 3 ? 2 : e < 7 ? 5 : 10) * mag, out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi + 1e-9; v += step) out.push(+v.toFixed(10));
  return out;
}

function fmt(v, dg, suf) {
  const min = dg === 1 ? 0 : dg;
  return v.toLocaleString("en-US", {minimumFractionDigits: min, maximumFractionDigits: dg}) + (suf || "");
}
function change(a, b, kind, dg) {
  const diff = b - a, arrow = diff > 0 ? "▲" : diff < 0 ? "▼" : "－";
  if (kind === "price") {
    const p = (b / a - 1) * 100;
    return {text: arrow + " " + Math.abs(p).toFixed(2) + "%", color: p >= 0 ? UP : DN};
  }
  // 利率：兩天相減 × 100 ＝ bp（1 bp＝0.01 個百分點）
  if (kind === "vol") return {text: arrow + " " + Math.abs((b / a - 1) * 100).toFixed(1) + "%", color: NEUTRAL};
  if (kind === "bp") return {text: arrow + " " + (Math.abs(diff) * 100).toFixed(1) + " bp", color: NEUTRAL};
  return {text: arrow + " " + Math.abs(diff).toFixed(dg), color: NEUTRAL};
}
function el(tag, attrs, parent) {
  const e = document.createElementNS(SVGNS, tag);
  for (const k in attrs) {
    const v = attrs[k];
    if ((k === "fill" || k === "stroke") && typeof v === "string" && v.startsWith("var(")) e.style.setProperty(k, v);   // 主題色是 CSS 變數
    else e.setAttribute(k, v);
  }
  if (parent) parent.appendChild(e);
  return e;
}

// 河流圖（2026-11-29）：每天對上當天（或前幾天內最近一天）的本益比 → 每股盈餘＝股價 ÷ 本益比；
// 倍數＝所選期間本益比的第 10～90 百分位，切成大約 5 帶、取整數好讀的間隔（例 10、15、20、25、30 倍）
function riverPrep(pe, days, c, i0, last) {
  const pd = pe.days, pc = pe.c, peAt = new Array(last + 1).fill(null);
  let j = 0;
  for (let i = 0; i <= last; i++) {
    while (j + 1 < pd.length && pd[j + 1] <= days[i]) j++;
    if (pd[j] <= days[i] && days[i] - pd[j] <= 10 && pc[j] > 0) peAt[i] = pc[j];   // 虧損（本益比是空的或 0）就不畫
  }
  while (i0 < last && peAt[i0] == null) i0++;
  // 2026-12-11：倍數範圍改用期間本益比的第 10～90 百分位（原本是最低～最高）。
  // 輝達、特斯拉獲利很低的那幾季本益比衝到幾百倍，用最高值會把色帶拉到 250、1500 倍，股價線被壓扁看不到
  const vals = [];
  for (let i = i0; i <= last; i++) if (peAt[i] != null) vals.push(peAt[i]);
  if (!vals.length) return null;
  vals.sort((a, b) => a - b);
  const pct = q => vals[Math.min(vals.length - 1, Math.floor(q * (vals.length - 1)))];
  const lo = pct(0.1), hi = pct(0.9);
  if (hi / lo > 3) {   // 範圍很寬（特斯拉 50～900 倍）：等距切會讓最低一帶從 200 倍起跳 → 改用等比例的整數倍數（50、100、200、500…）
    const cand = [];
    for (let k = 0; k <= 4; k++) for (const b of [1, 1.5, 2, 3, 5, 7]) cand.push(b * 10 ** k);
    let a = cand.filter(v => v <= lo).pop() || cand[0], z = cand.find(v => v >= hi) || cand[cand.length - 1];
    let ms = cand.filter(v => v >= a && v <= z);
    if (ms.length > 6) ms = [0, 1, 2, 3, 4, 5].map(k => ms[Math.round(k * (ms.length - 1) / 5)]);
    return {i0, peAt, mults: ms, eps: i => peAt[i] == null ? null : c[i] / peAt[i]};
  }
  const raw = Math.max((hi - lo) / 5, 0.5), p = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(k => k * p).find(s => s >= raw - 1e-9);
  const mults = [];
  // 最低從一個間隔開始，不畫「0 倍」；最多 12 條線，保證一定會停
  for (let m = Math.max(Math.floor(lo / step) * step, step); mults.length < 12; m += step) { mults.push(+m.toFixed(2)); if (m >= hi - 1e-9) break; }
  if (mults.length < 2) mults.push(+(mults[0] + step).toFixed(2));
  return {i0, peAt, mults, eps: i => peAt[i] == null ? null : c[i] / peAt[i]};
}

// 三大法人買賣超（2026-12-05 Robert）：每條線＝從期間起點開始把每天的買賣超加起來（起點那天＝0）；
// 可以多選外資、投信、自營商、合計。有買超也有賣超（正負混在一起），所以畫成幾條線，不疊面積。
function renderFlow(box) {
  const data = box._data; if (!data) return;
  const r = box._range, days = data.days, n = days.length, last = n - 1, i0 = startIndex(days, r);
  const on = FLOW_LINES.filter(([k]) => box.querySelector(`.flowsel button[data-f="${k}"]`).getAttribute("aria-pressed") === "true");
  const daily = k => k === "sum" ? (i => data.c[i] + data.t[i] + data.s[i]) : (i => data[k][i]);
  const lines = on.map(([k, name, color]) => {
    const f = daily(k), cum = new Array(n).fill(0);
    for (let i = i0 + 1; i <= last; i++) cum[i] = cum[i - 1] + f(i);
    return {k, name, color, f, cum};
  });
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const bs = v => `${v >= 0 ? "買超" : "賣超"} ${Math.abs(v).toLocaleString("en-US", {maximumFractionDigits: 0})} 億`;
  if (!lines.length) { plot.replaceChildren(); readout.textContent = "點上面的按鈕，選要看哪幾個法人。"; return; }
  const W = Math.max(plot.clientWidth, 280), H = 230, pl = 4, pr = 58, pt = 10, pb = 34;
  const step = Math.max(1, Math.floor((last - i0) / (W * 2)));
  const pts = []; for (let i = i0; i <= last; i += step) pts.push(i); if (pts[pts.length - 1] !== last) pts.push(last);
  let lo = 0, hi = 0;
  for (const L of lines) for (let i = i0; i <= last; i++) { if (L.cum[i] < lo) lo = L.cum[i]; if (L.cum[i] > hi) hi = L.cum[i]; }
  if (lo === hi) { lo -= 1; hi += 1; }
  const pad = (hi - lo) * 0.05; lo -= pad; hi += pad;
  const span = Math.max(last - i0, 1);
  const X = i => pl + (i - i0) / span * (W - pl - pr), Y = v => pt + (1 - (v - lo) / (hi - lo)) * (H - pt - pb);
  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img", "aria-label": `${RANGE_LABEL[r]}三大法人累計買賣超：${iso(days[i0])} 到 ${iso(days[last])}`});
  svg.style.height = H + "px";   // 2026-12-25：高度要和 viewBox 一樣，不然圖被縮小置中，指的位置和線會差好幾十 px
  const ticks = niceTicks(lo, hi, 4);
  for (const t of ticks) {
    el("line", {x1: pl, x2: W - pr, y1: Y(t), y2: Y(t), stroke: t === 0 ? "#5a5d64" : "#262930", "stroke-dasharray": t === 0 ? "3 4" : ""}, svg);
    el("text", {x: W - pr + 6, y: Y(t) + 4}, svg).textContent = t.toLocaleString("en-US", {maximumFractionDigits: 0}) + " 億";
  }
  if (!ticks.includes(0)) el("line", {x1: pl, x2: W - pr, y1: Y(0), y2: Y(0), stroke: "#5a5d64", "stroke-dasharray": "3 4"}, svg);
  timeAxis(svg, days[i0], days[last], d => { if (d > days[last]) return null; let a = i0, b = last; while (a < b) { const m = (a + b) >> 1; if (days[m] < d) a = m + 1; else b = m; } return X(a); },
    W, pl, pr, H - 6, pt, H - pb, days);
  for (const L of lines) el("polyline", {points: pts.map(i => X(i).toFixed(1) + "," + Y(L.cum[i]).toFixed(1)).join(" "), fill: "none",
    stroke: L.color, "stroke-width": L.k === "sum" ? 1.2 : 1.8, "stroke-dasharray": L.k === "sum" ? "6 3" : "", "stroke-linejoin": "round"}, svg);
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dots = lines.map(L => el("circle", {r: 3.5, fill: L.color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg));
  plot.replaceChildren(svg);
  const dot = L => `<span style="color:${L.color}">●</span>`;
  const summary = `<b>${RANGE_LABEL[r]}累計</b>　` + lines.map(L => `<span class="nw">${dot(L)} ${L.name} ${bs(L.cum[last])}</span>`).join("　")
    + `　<span class="nw" style="color:#8f8d87">${iso(days[i0])} 起</span>`;
  readout.innerHTML = summary;
  const show = ev => {
    const rect = svg.getBoundingClientRect(), x = (ev.clientX - rect.left) / rect.width * W;
    const i = Math.max(i0, Math.min(last, Math.round(i0 + (x - pl) / (W - pl - pr) * span)));
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("visibility", "visible");
    lines.forEach((L, k) => { dots[k].setAttribute("cx", X(i)); dots[k].setAttribute("cy", Y(L.cum[i])); dots[k].setAttribute("visibility", "visible"); });
    readout.innerHTML = `<b>${iso(days[i])}</b>　` + lines.map(L => `<span class="nw">${dot(L)} ${L.name} 當天${bs(L.f(i))}・累計${bs(L.cum[i])}</span>`).join("　");
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); dots.forEach(d => d.setAttribute("visibility", "hidden")); readout.innerHTML = summary; };
  svg.addEventListener("pointerdown", show);
  svg.addEventListener("pointermove", show);
  svg.addEventListener("pointerleave", hide);
  svg.addEventListener("pointercancel", hide);
}

function render(box) {
  if (box.dataset.kind === "flow") return renderFlow(box);
  const pe = box._mode === "pe";                 // 「本益比」模式：畫本益比＋期間平均 ±1 標準差
  const river = box._mode === "river";           // 「河流圖」模式：股價＋每股盈餘 × 倍數的色帶（2026-11-29）
  // 成交金額、融資（2026-12-04）：選「上市」「上櫃」時換成那一條自己完整的走勢檔；預設合計，畫成堆疊（Y 軸從 0 起，才看得出比例）
  const part = !pe && !river && (box._mode === "a" || box._mode === "b") ? box._mode : null;
  const data = pe ? box._pe : part ? (box._pd || {})[part] : box._data; if (!data || (river && !box._pe)) return;
  const kind = pe ? "pe" : box.dataset.kind, dg = pe ? 2 : +box.dataset.dg, suf = pe ? "" : (box.dataset.suf || "");
  const stack = !pe && !river && !part && data.a && data.b;
  const r = box._range, days = data.days, c = data.c, n = days.length;
  let i0 = pe && data.monthly && (r === "5D" || r === "1M") ? Math.max(0, n - 2) : startIndex(days, r);   // 每月資料：期間太短時至少畫最近兩個月
  const last = n - 1;
  const rv = river ? riverPrep(box._pe, days, c, i0, last) : null;
  if (rv) i0 = rv.i0;
  const estTag = i => pe && data.est != null && days[i] >= data.est ? '<span style="color:#e0a95a">（估計）</span>' : "";
  let stat = null;
  if (pe) {                                      // 平均和標準差用所選期間的每一天算（選 3 年＝3 年平均）
    let s = 0, s2 = 0, k = last - i0 + 1;
    for (let i = i0; i <= last; i++) { s += c[i]; s2 += c[i] * c[i]; }
    const mean = s / k, sd = Math.sqrt(Math.max(s2 / k - mean * mean, 0));
    stat = {mean, sd, z: v => sd ? (v - mean) / sd : 0};
  }
  const zText = v => { const z = stat.z(v); return (z >= 0 ? "+" : "−") + Math.abs(z).toFixed(1) + "σ"; };
  const plot = box.querySelector(".plot"), readout = box.querySelector(".readout");
  const W = Math.max(plot.clientWidth, 280), H = 230, pl = 4, pr = 58, pt = 10, pb = 34;   // 圖和日期之間留一條放事件三角形
  const pts = sample(i0, n, c, Math.min(800, W * 2));
  // 移動平均線（只有價格類）：季線 60 日、年線 240 日，用完整歷史算，所以期間短也畫得出來
  const mas = kind === "price" && !river ? MA_LINES.map(m => ({...m, v: data["ma" + m.n] || (data["ma" + m.n] = sma(c, m.n))})) : [];
  let lo = Infinity, hi = -Infinity;
  for (const i of pts) {
    if (c[i] < lo) lo = c[i]; if (c[i] > hi) hi = c[i];
    for (const m of mas) { const v = m.v[i]; if (v != null) { if (v < lo) lo = v; if (v > hi) hi = v; } }
  }
  if (stat) { lo = Math.min(lo, stat.mean - stat.sd); hi = Math.max(hi, stat.mean + stat.sd); }
  if (rv) for (const i of pts) { const e = rv.eps(i); if (e != null) { lo = Math.min(lo, e * rv.mults[0]); hi = Math.max(hi, e * rv.mults[rv.mults.length - 1]); } }
  // 2026-12-11：縱軸最多到期間最高股價的 1.8 倍，超出的色帶切掉（不然獲利大增後最上面的倍數帶會把股價線壓扁）
  if (rv) { let ph = -Infinity; for (const i of pts) ph = Math.max(ph, c[i]); hi = Math.min(hi, ph * 1.8); lo = Math.max(lo, 0); }
  if (stack) lo = 0;
  if (lo === hi) { lo -= 1; hi += 1; }
  const span = Math.max(last - i0, 1);
  const X = i => pl + (i - i0) / span * (W - pl - pr);
  const Y = v => pt + (1 - (v - lo) / (hi - lo)) * (H - pt - pb);
  const ch = change(c[i0], c[last], kind, dg);
  const color = river ? "#ecebe6" : kind === "price" ? ch.color : NEUTRAL;   // 河流圖的股價線用白色，紅綠留給漲跌、不和色帶搶

  const svg = el("svg", {viewBox: `0 0 ${W} ${H}`, role: "img",
    "aria-label": `${RANGE_LABEL[r]}走勢：${iso(days[i0])} 到 ${iso(days[last])}，${ch.text}`});
  // 2026-12-25（Robert：「拖曳選取範圍很容易漂走」）：CSS 高度 220px、這張圖 230，瀏覽器會把圖縮小置中，
  // 電腦版兩側各空約 30px，滑鼠和直線對不上、越靠邊差越多。高度設成和 viewBox 一樣就對齊了。
  svg.style.height = H + "px";
  const ticks = niceTicks(lo, hi, 4);
  const step = ticks.length > 1 ? ticks[1] - ticks[0] : 1;
  const tdg = Math.max(0, Math.min(3, -Math.floor(Math.log10(step) + 1e-9)));   // 同一軸的刻度用同樣小數位
  for (const t of ticks) {
    el("line", {x1: pl, x2: W - pr, y1: Y(t), y2: Y(t), stroke: "#262930"}, svg);
    el("text", {x: W - pr + 6, y: Y(t) + 4}, svg).textContent =
      t.toLocaleString("en-US", {minimumFractionDigits: tdg, maximumFractionDigits: tdg}) + suf;
  }
  const xOfDay = d => { let a = i0, b = last; if (d > days[last]) return null; while (a < b) { const m = (a + b) >> 1; if (days[m] < d) a = m + 1; else b = m; } return X(a); };
  timeAxis(svg, days[i0], days[last], xOfDay, W, pl, pr, H - 6, pt, H - pb, days);
  if (stack) {   // 下層上市、上層上櫃；頂端那條線＝合計（下面照常畫）
    const A = pts.map(i => X(i).toFixed(1) + "," + Y(data.a[i]).toFixed(1)), T = pts.map(i => X(i).toFixed(1) + "," + Y(c[i]).toFixed(1));
    const floor = [X(pts[pts.length - 1]).toFixed(1) + "," + Y(0).toFixed(1), X(pts[0]).toFixed(1) + "," + Y(0).toFixed(1)];
    el("polygon", {points: A.concat(floor).join(" "), fill: STACK_COLORS[0], "fill-opacity": 0.4, stroke: "none"}, svg);
    el("polygon", {points: T.concat(A.slice().reverse()).join(" "), fill: STACK_COLORS[1], "fill-opacity": 0.4, stroke: "none"}, svg);
  }
  const peLabels = [];
  // 量類：期間平均（交易日平均，只算有資料的日子）；虛線畫在這裡，摘要和指到某天時都跟它比
  const volMode = !!box.dataset.avg && !pe && !rv;   // 成交金額、P/C 比（data-avg）
  let avg = 0; for (let k = i0; k <= last; k++) avg += c[k]; avg /= (last - i0 + 1);
  const vsAvg = v => {   // pct：差幾 %；diff（P/C 比這種比率）：差幾個百分點
    if (box.dataset.avg === "diff") { const d = v - avg; return (d >= 0 ? "+" : "−") + Math.abs(d).toFixed(dg) + " 個百分點"; }
    const p = (v / avg - 1) * 100; return (p >= 0 ? "+" : "−") + Math.abs(p).toFixed(0) + "%"; };
  const unitTxt = kind === "point" && ["億", "口"].includes(suf.trim()) ? suf : "";   // 融資：增減寫「▲ 40 億」；外資期貨：「▼ 74147 口」
  const otcShare = (a, b) => { let sb = 0, st = 0; for (let k = a; k <= b; k++) { sb += data.b[k]; st += c[k]; } return (st ? sb / st * 100 : 0).toFixed(0) + "%"; };
  if (stat) {                                    // 平均線、±1 標準差線，左邊標數字
    for (const [v, col, label] of [[stat.mean, PE_MEAN, "平均"], [stat.mean + stat.sd, PE_BAND, "+1σ"], [stat.mean - stat.sd, PE_BAND, "−1σ"]]) {
      el("line", {x1: pl, x2: W - pr, y1: Y(v), y2: Y(v), stroke: col, "stroke-dasharray": "5 4", "stroke-width": 1.1}, svg);
      peLabels.push([Y(v) - 4, col, `${label} ${v.toFixed(1)}`]);   // 標籤等曲線畫完再放，才不會被蓋住
    }
  } else if (rv) {                               // 色帶：相鄰兩個倍數之間塗一塊，右邊標「N 倍」
    const rp = pts.filter(i => rv.eps(i) != null), nb = rv.mults.length - 1;
    const cid = "rvclip-" + box.dataset.code;   // 色帶只畫在圖框內（縱軸有上限）
    el("rect", {x: pl, y: pt, width: W - pl - pr, height: H - pt - pb}, el("clipPath", {id: cid}, el("defs", {}, svg)));
    const g = el("g", {"clip-path": `url(#${cid})`}, svg);
    const line = m => rp.map(i => X(i).toFixed(1) + "," + Y(rv.eps(i) * m).toFixed(1));
    for (let k = 0; k < nb; k++) {
      const col = RIVER_COLORS[Math.round(nb > 1 ? k / (nb - 1) * (RIVER_COLORS.length - 1) : 2)];
      el("polygon", {points: line(rv.mults[k]).concat(line(rv.mults[k + 1]).reverse()).join(" "), fill: col, "fill-opacity": 0.34, stroke: "none"}, g);
    }
    const eL = rv.eps(rp[rp.length - 1]);
    let prevY = Infinity;
    for (const m of rv.mults) {
      el("polyline", {points: line(m).join(" "), fill: "none", stroke: "#8f8d87", "stroke-width": 0.6, "stroke-opacity": 0.7}, g);
      const y = Y(eL * m);
      if (y >= pt + 6 && prevY - y >= 12) { peLabels.push([y + 4, "#c9c7c0", `${m} 倍`, true]); prevY = y; }
    }
  } else {   // 虛線旁直接標字（2026-12-04 Robert：「虛線需要標記清楚是什麼」）；標在右端，左端是走勢線的起點會疊在一起
    const base = volMode ? avg : c[i0];
    el("line", {x1: pl, x2: W - pr, y1: Y(base), y2: Y(base), stroke: "#5a5d64", "stroke-dasharray": "3 4"}, svg);
    // 「起點」標在右端（左端是走勢線的起點）；「期間平均」標在左端（右端最近的日子線常常很密）
    peLabels.push([Y(base) - 5, "#8f8d87", volMode ? `期間平均 ${fmt(avg, dg, suf)}` : "起點", !volMode]);
  }
  for (const m of mas) {
    const p = pts.filter(i => m.v[i] != null).map(i => X(i).toFixed(1) + "," + Y(m.v[i]).toFixed(1));
    if (p.length > 1) el("polyline", {points: p.join(" "), fill: "none", stroke: m.color, "stroke-width": 1.2,
      "stroke-dasharray": "5 4", "stroke-linejoin": "round"}, svg);
  }
  el("polyline", {points: pts.map(i => X(i).toFixed(1) + "," + Y(c[i]).toFixed(1)).join(" "),
    fill: "none", stroke: color, "stroke-width": 1.6, "stroke-linejoin": "round"}, svg);
  for (const [y, col, t, right] of peLabels)
    el("text", {x: right ? W - pr - 4 : pl + 2, y, "text-anchor": right ? "end" : "start", style: `fill:${col};paint-order:stroke;stroke:#14161a;stroke-width:4px;stroke-linejoin:round`}, svg).textContent = t;
  // 「過去跌超過 20%」表格點了哪一次：從高點到回到前高塗一段底色（只在指數／股價模式）
  if (box._band && !pe) {
    const seek = v => { let a = i0, b = last; while (a < b) { const m = (a + b) >> 1; if (days[m] < v) a = m + 1; else b = m; } return a; };
    const a = seek(box._band.a), b = seek(box._band.b);
    if (b > a) {
      el("rect", {x: X(a), y: pt, width: Math.max(X(b) - X(a), 1), height: H - pt - pb, fill: "#d97757", "fill-opacity": 0.13}, svg);
      for (const k of [a, b]) el("line", {x1: X(k), x2: X(k), y1: pt, y2: H - pb, stroke: "#d97757", "stroke-dasharray": "2 3"}, svg);
      const lx = X(a) + 6, room = W - pr - lx;
      el("text", {x: room > 90 ? lx : X(b) - 6, y: pt + 14, "text-anchor": room > 90 ? "start" : "end",
        style: "fill:#d97757;font-weight:600;paint-order:stroke;stroke:#14161a;stroke-width:4px;stroke-linejoin:round"}, svg).textContent = box._band.label;
    }
  }
  // 政策事件：期間內、這個市場的事件，在圖底部畫小三角形（非交易日的事件，標在下一個交易日）
  const evs = EVENTS.filter(e => e[0] >= days[i0] && e[0] <= days[last] && (e[1] === "全部" || e[1] === box.dataset.mk))
    .map(e => { let a = i0, b = last; while (a < b) { const m = (a + b) >> 1; if (days[m] < e[0]) a = m + 1; else b = m; } return {i: a, x: X(a), e}; });
  const evMarks = evs.map(v => el("path", {d: `M${(v.x - 4.5).toFixed(1)},${H - pb + 11} l4.5,-8 l4.5,8 z`, fill: EV_COLOR}, svg));
  const vline = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dot = el("circle", {r: 4, fill: color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg);
  plot.replaceChildren(svg);
  const evline = box.querySelector(".evline");
  evline.textContent = evs.length ? `▲ 這段期間有 ${evs.length} 個政策事件` : "";
  evline.classList.remove("on");
  const showEvent = v => {   // 用 textContent 組，事件文字不會被當成 HTML
    evMarks.forEach((m, k) => m.style.fill = evs[k] === v ? "#d97757" : EV_COLOR);
    evline.replaceChildren();
    const b = document.createElement("b"); b.textContent = iso(v.e[0]) + "　"; evline.append(b, v.e[2]);
    if (v.e[3]) {
      const a = document.createElement("a"); a.href = v.e[3]; a.target = "_blank"; a.rel = "noopener"; a.textContent = "原文 ↗";
      evline.append("　", a);
    }
    evline.classList.add("on");
  };

  const band = v => {                            // 本益比落在哪兩個倍數之間
    const m = rv.mults; if (v <= m[0]) return `${m[0]} 倍以下`; if (v >= m[m.length - 1]) return `${m[m.length - 1]} 倍以上`;
    for (let k = 0; k < m.length - 1; k++) if (v < m[k + 1]) return `${m[k]}～${m[k + 1]} 倍那一帶`;
  };
  const riverText = i => rv.peAt[i] == null ? "這天沒有本益比"
    : `本益比 ${rv.peAt[i].toFixed(2)} 倍　<span class="nw"><span style="color:#8f8d87">位置</span> ${band(rv.peAt[i])}</span>　<span class="nw"><span style="color:#8f8d87">每股盈餘（近四季）</span> ${rv.eps(i).toFixed(2)}</span>`;
  const summary = rv
    ? `<b>${RANGE_LABEL[r]}</b>　股價 ${fmt(c[last], dg, suf)}　${riverText(last)}`
    : river ? "這段期間沒有本益比資料。"
    : pe
    ? `<b>${RANGE_LABEL[r]}</b>　本益比 ${c[last].toFixed(2)} 倍${estTag(last)}　<span class="nw"><span style="color:#8f8d87">平均</span> ${stat.mean.toFixed(1)}</span>　<span class="nw"><span style="color:#8f8d87">位置</span> ${zText(c[last])}</span>`
    : volMode
    ? `<b>${RANGE_LABEL[r]}</b>　<span class="nw"><span style="color:#8f8d87">${box.dataset.avg === "diff" ? "期間平均" : "平均每日"}</span> ${fmt(avg, dg, suf)}</span>　<span class="nw"><span style="color:#8f8d87">最新</span> ${fmt(c[last], dg, suf)}（比平均 ${vsAvg(c[last])}）</span>${stack ? `　<span class="nw"><span style="color:#8f8d87">上櫃占</span> ${otcShare(i0, last)}</span>` : ""}`
    : `<b>${RANGE_LABEL[r]}</b>　<span style="color:${ch.color}">${ch.text}${unitTxt}</span>　<span style="color:#8f8d87">${iso(days[i0])} → ${iso(days[last])}</span>${stack ? `　<span class="nw"><span style="color:#8f8d87">上櫃占</span> ${otcShare(i0, last)}</span>` : ""}`;
  readout.innerHTML = summary;

  const show = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    let i = Math.max(i0, Math.min(last, Math.round(i0 + (x - pl) / (W - pl - pr) * span)));
    const tol = 10 * W / rect.width;   // 靠近三角形 10px 內就算指到事件（期間長時一天不到 1px，對不準）
    // 只有指到圖底部三角形那一條才吸到事件（2026-12-25：原本整張圖高度都會吸，事件多的時候直線一直跳）
    const py = (ev.clientY - rect.top) / rect.height * H;
    let near = null;
    if (py >= H - pb - 14) for (const v of evs) if (Math.abs(v.x - x) <= tol && (!near || Math.abs(v.x - x) < Math.abs(near.x - x))) near = v;
    if (near) { i = near.i; showEvent(near); }
    vline.setAttribute("x1", X(i)); vline.setAttribute("x2", X(i)); vline.setAttribute("visibility", "visible");
    dot.setAttribute("cx", X(i)); dot.setAttribute("cy", Y(c[i])); dot.setAttribute("visibility", "visible");
    if (rv) { readout.innerHTML = `<b>${iso(days[i])}</b>　股價 ${fmt(c[i], dg, suf)}　${riverText(i)}`; return; }
    if (pe) {
      readout.innerHTML = `<b>${iso(days[i])}</b>　本益比 ${c[i].toFixed(2)} 倍${estTag(i)}　<span class="nw"><span style="color:#8f8d87">較期間平均</span> ${zText(c[i])}</span>`;
      return;
    }
    if (volMode) {
      readout.innerHTML = stack
        ? `<b>${iso(days[i])}</b>　合計 ${fmt(c[i], dg, suf)}　<span class="nw"><span style="color:#8f8d87">上市</span> ${fmt(data.a[i], dg, suf)}＋<span style="color:#8f8d87">上櫃</span> ${fmt(data.b[i], dg, suf)}（上櫃占 ${otcShare(i, i)}）</span>　<span class="nw"><span style="color:#8f8d87">比期間平均</span> ${vsAvg(c[i])}</span>`
        : `<b>${iso(days[i])}</b>　${fmt(c[i], dg, suf)}　<span style="color:#8f8d87">比期間平均</span> ${vsAvg(c[i])}`;
      return;
    }
    const ci = change(c[i0], c[i], kind, dg);
    if (stack) {   // 融資（跟起點比）的堆疊：寫出上市、上櫃各多少
      readout.innerHTML = `<b>${iso(days[i])}</b>　合計 ${fmt(c[i], dg, suf)}　<span class="nw"><span style="color:#8f8d87">上市</span> ${fmt(data.a[i], dg, suf)}＋<span style="color:#8f8d87">上櫃</span> ${fmt(data.b[i], dg, suf)}（上櫃占 ${otcShare(i, i)}）</span>　<span class="nw"><span style="color:#8f8d87">較起點</span> <span style="color:${ci.color}">${ci.text}${unitTxt}</span></span>`;
      return;
    }
    let extra = "";
    const y = mas.find(m => m.n === 240);
    if (y && y.v[i] != null) {
      const d = (c[i] / y.v[i] - 1) * 100;
      extra = `　<span class="nw"><span style="color:#8f8d87">距年線</span> ${d >= 0 ? "+" : "−"}${Math.abs(d).toFixed(1)}%</span>`;
    }
    readout.innerHTML = `<b>${iso(days[i])}</b>　${fmt(c[i], dg, suf)}　<span style="color:#8f8d87">較起點</span> <span style="color:${ci.color}">${ci.text}${unitTxt}</span>${extra}`;
  };
  const hide = () => { vline.setAttribute("visibility", "hidden"); dot.setAttribute("visibility", "hidden"); readout.innerHTML = summary; };

  // 區間量測（2026-12-01 Robert：「選取一個區間時，自動算出這個區間的變化」）：
  // 滑鼠按住拖曳、手指左右滑，量起訖漲跌、經過幾天、這段期間最大回檔；放開後結果留著，再點一下清掉。
  // 本益比、河流圖模式不量（那兩種看的是倍數位置，不是漲跌）。
  const measurable = !pe && !rv;
  const selRect = el("rect", {y: pt, height: H - pt - pb, fill: "#8f8d87", "fill-opacity": 0.16, visibility: "hidden"}, svg);
  const selLine = el("line", {y1: pt, y2: H - pb, stroke: "#8f8d87", visibility: "hidden"}, svg);
  const dot2 = el("circle", {r: 4, fill: color, stroke: "#14161a", "stroke-width": 2, visibility: "hidden"}, svg);
  const unit = box.dataset.code === "btc" ? "天" : "個交易日";
  let anchor = null, held = false, downX = 0;
  const idxAt = ev => {
    const rect = svg.getBoundingClientRect();
    const x = (ev.clientX - rect.left) / rect.width * W;
    return Math.max(i0, Math.min(last, Math.round(i0 + (x - pl) / (W - pl - pr) * span)));
  };
  const clearSel = () => { held = false; for (const e of [selRect, selLine, dot2]) e.setAttribute("visibility", "hidden"); };
  const measure = b => {
    const a = anchor, lo = Math.min(a, b), hi = Math.max(a, b);
    selRect.setAttribute("x", X(lo)); selRect.setAttribute("width", Math.max(X(hi) - X(lo), 1)); selRect.setAttribute("visibility", "visible");
    selLine.setAttribute("x1", X(a)); selLine.setAttribute("x2", X(a)); selLine.setAttribute("visibility", "visible");
    dot2.setAttribute("cx", X(a)); dot2.setAttribute("cy", Y(c[a])); dot2.setAttribute("visibility", "visible");
    vline.setAttribute("x1", X(b)); vline.setAttribute("x2", X(b)); vline.setAttribute("visibility", "visible");
    dot.setAttribute("cx", X(b)); dot.setAttribute("cy", Y(c[b])); dot.setAttribute("visibility", "visible");
    const ci = change(c[lo], c[hi], kind, dg);
    let dd = "";
    if (kind === "price") {   // 這段期間最大回檔：從期間內的高點往下跌最多的一次
      let peak = c[lo], worst = 0;
      for (let k = lo; k <= hi; k++) { if (c[k] > peak) peak = c[k]; worst = Math.min(worst, c[k] / peak - 1); }
      dd = `　<span class="nw"><span style="color:#8f8d87">期間最大回檔</span> ${worst < 0 ? "−" + Math.abs(worst * 100).toFixed(1) + "%" : "沒有"}</span>`;
    }
    readout.innerHTML = `<b>${iso(days[lo])} → ${iso(days[hi])}</b>　<span style="color:${ci.color}">${ci.text}</span>`
      + `　<span class="nw"><span style="color:#8f8d87">經過</span> ${hi - lo} ${unit}</span>${dd}`;
  };
  svg.addEventListener("pointerdown", ev => {
    clearSel();
    // 滑鼠按住拖曳時不要反白網頁上的字（2026-12-25）
    if (measurable) { anchor = idxAt(ev); downX = ev.clientX; if (ev.pointerType === "mouse") { ev.preventDefault(); svg.setPointerCapture(ev.pointerId); } }
    show(ev);
  });
  svg.addEventListener("pointermove", ev => {
    // 移動 6px 以上才算拖曳：手指點一下的晃動不算
    if (anchor != null && (held || Math.abs(ev.clientX - downX) >= 6)) {
      const b = idxAt(ev);
      if (b !== anchor) { held = true; measure(b); return; }
    }
    if (held) return;   // 量好的結果留著，滑鼠經過不蓋掉
    show(ev);
  });
  svg.addEventListener("pointerup", () => { anchor = null; });
  svg.addEventListener("pointerleave", ev => {
    if (held && ev.pointerType !== "mouse") return;   // 手指放開也會觸發，結果要留著
    anchor = null; clearSel(); hide();
  });
  svg.addEventListener("pointercancel", () => { anchor = null; clearSel(); hide(); });
}

document.querySelectorAll(".chart").forEach(box => {
  box._range = "1Y";
  box._open = () => {   // 面板打開這個指標時呼叫（sheet.js）；第一次才載入資料
    if (box._data) { render(box); return; }
    loadSeries(box.dataset.code).then(d => { box._data = d; if (!box.closest("[hidden]")) render(box); })   // 載入途中換到別的指標：先不畫，下次打開再畫
      .catch(() => { box.querySelector(".readout").textContent = "走勢資料載入失敗。"; });
  };
  box.querySelectorAll(".ranges button").forEach(b => b.addEventListener("click", () => {
    box._range = b.dataset.r;
    box.querySelectorAll(".ranges button").forEach(x => x.setAttribute("aria-pressed", x === b));
    render(box);
  }));
  box.querySelectorAll(".flowsel button").forEach(b => b.addEventListener("click", () => {   // 三大法人：可多選
    b.setAttribute("aria-pressed", String(b.getAttribute("aria-pressed") !== "true"));
    render(box);
  }));
  box.querySelectorAll(".modes button").forEach(b => b.addEventListener("click", () => {   // 股價｜本益比
    box._mode = b.dataset.m;
    box.querySelectorAll(".modes button").forEach(x => x.setAttribute("aria-pressed", x === b));
    box.querySelectorAll(".legend").forEach(l => { l.hidden = l.dataset.for !== box._mode; });
    const pm = box._mode === "a" || box._mode === "b" ? box._mode : null;   // 上市／上櫃：第一次切過去才載入
    if (pm && !(box._pd || {})[pm]) {
      box.querySelector(".readout").textContent = "載入中…";
      loadSeries(box.dataset["p" + pm]).then(d => { (box._pd = box._pd || {})[pm] = d; render(box); })
        .catch(() => { box.querySelector(".readout").textContent = "走勢資料載入失敗。"; });
    } else if ((box._mode === "pe" || box._mode === "river") && !box._pe) {   // 河流圖也要本益比
      box.querySelector(".readout").textContent = "載入中…";
      loadSeries(box.dataset.pe).then(d => { box._pe = d; render(box); })
        .catch(() => { box.querySelector(".readout").textContent = "本益比資料載入失敗。"; });
    } else render(box);
  }));
});
document.querySelectorAll(".ddbtn").forEach(btn => btn.addEventListener("click", () => {
  const det = btn.closest(".ind"), box = det.querySelector(".chart"), on = btn.getAttribute("aria-pressed") !== "true";
  det.querySelectorAll(".ddbtn").forEach(b => b.setAttribute("aria-pressed", "false"));
  box._band = on ? {a: +btn.dataset.a, b: +btn.dataset.b, label: btn.dataset.label} : null;
  btn.setAttribute("aria-pressed", String(on));
  if (box._mode === "pe" || box._mode === "river") box.querySelector('.modes button[data-m="price"]').click();   // 本益比、河流圖模式不畫，先切回指數
  if (on) box.querySelector('.ranges button[data-r="MAX"]').click(); else render(box);
  if (on) box.scrollIntoView({block: "nearest"});
}));

// ---------- 存圖（2026-11-27）：把現在畫面上的走勢圖畫到 canvas，照目前的深淺色、漲跌顏色 ----------
// 頁面顏色是 CSS 變數，SVG 單獨變成圖片時讀不到 → 先把每個元素「實際算出來的顏色」寫死在複本上
// 晴雨日曆存圖（2026-12-06 Robert：「日曆也加上」）：日曆是一格一格的 HTML，不是 SVG 圖，照畫面上每一格的位置、顏色畫到 canvas
function calImage(box) {
  const cal = box.querySelector(".cal"), r0 = cal.getBoundingClientRect();
  if (!r0.width) return Promise.reject(new Error("no calendar"));
  const font = getComputedStyle(document.body).fontFamily;
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const bg = css("--c-bg") || getComputedStyle(document.body).backgroundColor, ink = css("--c-ink") || "#ecebe6", muted = css("--c-muted") || "gray";
  const name = "晴雨日曆", title = box.querySelector(".calhead h2").textContent.trim();
  const sub = box.querySelector(".calhead span").innerText.split("\n").map(t => t.trim()).filter(Boolean);
  const rel = el => { const r = el.getBoundingClientRect(); return {x: r.left - r0.left, y: r.top - r0.top, w: r.width, h: r.height}; };
  const icons = [...cal.querySelectorAll(".ch svg")].map(svg => {
    const copy = svg.cloneNode(true), a = svg.querySelectorAll("*"), b = copy.querySelectorAll("*");
    a.forEach((o, k) => { const s = getComputedStyle(o);
      b[k].setAttribute("style", `fill:${s.fill};stroke:${s.stroke};stroke-width:${s.strokeWidth};stroke-linecap:${s.strokeLinecap};stroke-linejoin:${s.strokeLinejoin}`); });
    const r = rel(svg); copy.setAttribute("xmlns", SVGNS); copy.setAttribute("width", r.w * 2); copy.setAttribute("height", r.h * 2); copy.removeAttribute("class");
    const im = new Image(); im.src = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
    return {im, r, p: im.decode().catch(() => {})};
  });
  return Promise.all(icons.map(i => i.p)).then(() => new Promise((ok, fail) => {
    const S = 2, pad = 20, W = r0.width, H = r0.height, headH = 30 + sub.length * 18 + 8, footH = 50;
    const cw = Math.max(W + pad * 2, 360), chh = pad + headH + H + footH;
    const cv = document.createElement("canvas"); cv.width = cw * S; cv.height = chh * S;
    const g = cv.getContext("2d"); g.scale(S, S);
    g.fillStyle = bg; g.fillRect(0, 0, cw, chh); g.textBaseline = "alphabetic";
    g.font = `700 18px ${font}`; g.fillStyle = ink; g.fillText(name, pad, pad + 18);
    g.font = `13px ${font}`; g.fillStyle = muted; g.fillText(title, pad + g.measureText(name).width + 40, pad + 18);
    sub.forEach((t, k) => g.fillText(t, pad, pad + 30 + 14 + k * 18));
    const ox = pad, oy = pad + headH;
    const rr = (r, rad) => { g.beginPath(); g.roundRect ? g.roundRect(ox + r.x, oy + r.y, r.w, r.h, rad) : g.rect(ox + r.x, oy + r.y, r.w, r.h); };
    cal.querySelectorAll(".ch").forEach(el => { rr(rel(el), 3); g.fillStyle = getComputedStyle(el).backgroundColor; g.fill(); });
    cal.querySelectorAll(".cell-off").forEach(el => { rr(rel(el), 4); g.setLineDash([3, 3]); g.strokeStyle = getComputedStyle(el).borderTopColor; g.lineWidth = 1; g.stroke(); g.setLineDash([]); });
    icons.forEach(({im, r}) => { try { g.drawImage(im, ox + r.x, oy + r.y, r.w, r.h); } catch (e) {} });
    cal.querySelectorAll(".calwd, .calside small, .calside .tu span").forEach(el => {
      const s = getComputedStyle(el), r = rel(el); g.font = `${s.fontSize} ${font}`; g.fillStyle = s.color;
      const t = el.textContent.trim(), tw = g.measureText(t).width;
      g.fillText(t, ox + r.x + (s.textAlign === "left" ? 0 : (r.w - tw) / 2), oy + r.y + r.h / 2 + parseFloat(s.fontSize) * 0.36);
    });
    g.font = `12px ${font}`; g.fillStyle = muted;
    g.fillText(`資料至 ${box.dataset.last}　每格上半＝台股、下半＝前一晚美股`, pad, oy + H + 22, cw - pad * 2);
    g.fillText("股市晴雨表 robert3h.github.io/market_weather・非投資建議", pad, oy + H + 39, cw - pad * 2);
    cv.toBlob(bl => bl ? ok({blob: bl, url: cv.toDataURL("image/png"), name, last: box.dataset.last}) : fail(new Error("toBlob")), "image/png");
  }));
}
// 四季存圖（2026-12-26 Robert：「圖片也可以下載跟分享」）：現在的季節＋走勢＋季節色帶＋圖例。
// 網頁上的圖會隨寬度伸縮，這裡固定 480 寬重畫，手機、電腦存出來一樣，傳到 LINE 字也夠大
function seasonImage(box) {
  const ind = box.closest(".ind"), svg = box.querySelector(".shist svg"), S = 3, pad = 20, cw = 480, W = cw - pad * 2;
  const font = getComputedStyle(document.body).fontFamily, css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const bg = css("--c-bg"), ink = css("--c-ink"), ink2 = css("--c-ink2"), muted = css("--c-muted"), name = ind.dataset.name, last = box.dataset.last;
  return new Promise((ok, fail) => {
    const cv = document.createElement("canvas"), g = cv.getContext("2d"), H = 462; cv.width = cw * S; cv.height = H * S; g.scale(S, S);
    const text = (t, x, y, size, color, bold) => { g.font = `${bold ? "700 " : ""}${size}px ${font}`; g.fillStyle = color; g.fillText(t, x, y); return g.measureText(t).width; };
    const block = (x, y, w, h, r, color) => { g.beginPath(); g.roundRect ? g.roundRect(x, y, w, h, r) : g.rect(x, y, w, h); g.fillStyle = color; g.fill(); };
    g.fillStyle = bg; g.fillRect(0, 0, cw, H);
    let y = 38;
    const tw = text(name, pad, y, 20, ink, true); text(ind.dataset.sub.split(" · ")[0], pad + tw + 10, y, 14, muted);
    // 現在是哪一季
    const seal = ind.querySelector(".sval .seal"), sc = getComputedStyle(seal), ch = seal.textContent;
    block(pad, 56, 56, 56, 10, sc.backgroundColor);
    g.textAlign = "center"; text(ch, pad + 28, 97, 35, sc.color, true); g.textAlign = "left";
    const nw = text(ch + "天", pad + 70, 82, 26, ink, true); text(ind.querySelector(".chg").textContent, pad + 70 + nw + 12, 82, 16, ink2);
    text(box.dataset.line, pad + 70, 106, 14, ink2);
    // 走勢、色帶、年份（座標是 0～1000 × 0～100）
    const top = 130, px = v => pad + v / 1000 * W;
    g.beginPath(); svg.querySelector("polyline").getAttribute("points").split(" ").forEach((p, i) => { const [a, b] = p.split(",").map(Number); g[i ? "lineTo" : "moveTo"](px(a), top + b * 1.6); });
    g.strokeStyle = ink2; g.lineWidth = 1.5; g.lineJoin = "round"; g.stroke();
    svg.querySelectorAll("rect").forEach(r => { g.fillStyle = getComputedStyle(r).fill; g.fillRect(px(+r.getAttribute("x")), top + 132, +r.getAttribute("width") / 1000 * W, 26); });
    g.textAlign = "center"; box.querySelectorAll(".syears span").forEach(e => text(e.textContent, pad + parseFloat(e.style.left) / 100 * W, top + 176, 13, muted)); g.textAlign = "left";
    // 圖例：兩排兩個
    box.querySelectorAll(".srules li").forEach((li, k) => {
      const x = pad + k % 2 * (W / 2), t = top + 194 + (k >> 1) * 42;
      block(x, t, 16, 16, 4, getComputedStyle(li.querySelector("i")).backgroundColor);
      text(li.querySelector("b").textContent, x + 24, t + 14, 15, ink, true); text(li.querySelector("span").lastChild.textContent, x + 24, t + 32, 13, ink2);
    });
    text(`資料至 ${last}　來源：${box.dataset.src}`, pad, H - 33, 12, muted); text("股市晴雨表 robert3h.github.io/market_weather・非投資建議", pad, H - 15, 12, muted);
    cv.toBlob(bl => bl ? ok({blob: bl, url: cv.toDataURL("image/png"), name, last}) : fail(new Error("toBlob")), "image/png");
  });
}
function chartImage(box) {
  if (box.classList.contains("calbox")) return calImage(box);
  if (box.classList.contains("sbox")) return seasonImage(box);
  const svg = box.querySelector(".plot svg");
  if (!svg) return Promise.reject(new Error("no chart"));
  const isCmp = box.classList.contains("cmp");   // 比較圖（2026-11-27 Robert：「疊圖也要可以下載」）
  const ind = box.closest(".ind");
  const name = isCmp ? "比較" : ind ? ind.dataset.name : box.dataset.code;
  const src = isCmp ? (box._mode === "overlay" ? "疊在一起：從期間起點算漲跌 %，由高到低" : "各自刻度，依漲跌幅由高到低")
    : ind ? ind.dataset.sub : "";
  const data = box._mode === "pe" ? box._pe : box._data;
  const isNdc = box.classList.contains("ndc");   // 景氣燈號（2026-12-06 補分享）：每月一筆，資料至＝最後一個有分數的月份
  const ndcLast = d => { const [y0, m0] = d.start.split("-").map(Number); let k = d.s.length - 1; while (k > 0 && d.s[k] == null) k--;
    const t = y0 * 12 + m0 - 1 + k; return Math.floor(t / 12) + "-" + String(t % 12 + 1).padStart(2, "0"); };
  const last = isCmp ? (box._T1 || "") : !data ? "" : isNdc ? ndcLast(data) : iso(data.days[data.days.length - 1]);
  const srcOf = c => c === "ndc" ? "國發會" : ((document.querySelector(`.chart[data-code="${c}"]`) || {dataset: {}}).dataset.src || "");
  const from = isCmp ? [...new Set((box._sel || []).map(srcOf).filter(Boolean))].join("、")
    : box._mode === "pe" ? box.dataset.pesrc : box.dataset.src;
  const cs = getComputedStyle(box), font = getComputedStyle(document.body).fontFamily;
  const css = v => getComputedStyle(document.documentElement).getPropertyValue(v).trim();
  const bg = css("--c-bg") || getComputedStyle(document.body).backgroundColor, ink = css("--c-ink") || cs.color, muted = css("--c-muted") || "gray";
  const vb = svg.viewBox.baseVal, W = vb.width, H = vb.height;
  const copy = svg.cloneNode(true), a = svg.querySelectorAll("*"), b = copy.querySelectorAll("*");
  a.forEach((o, k) => {
    const s = getComputedStyle(o), t = b[k];
    if (s.visibility === "hidden" || s.display === "none") { t.remove(); return; }   // 滑鼠十字線、圓點不要
    let st = `fill:${s.fill};stroke:${s.stroke};fill-opacity:${s.fillOpacity};stroke-opacity:${s.strokeOpacity};stroke-width:${s.strokeWidth};stroke-dasharray:${s.strokeDasharray};paint-order:${s.paintOrder}`;
    if (o.tagName === "text") st += `;font-family:${font};font-size:${s.fontSize};font-weight:${s.fontWeight};font-variant-numeric:tabular-nums`;
    t.setAttribute("style", st);
  });
  copy.setAttribute("xmlns", SVGNS); copy.setAttribute("width", W); copy.setAttribute("height", H);
  copy.removeAttribute("class");
  const url = "data:image/svg+xml;charset=utf-8," + encodeURIComponent(new XMLSerializer().serializeToString(copy));
  return new Promise((ok, fail) => {
    const img = new Image();
    img.onerror = fail;
    img.onload = () => {
      const S = 2, pad = 20, titleH = 30, LH = 22, legs = [...box.querySelectorAll(".legend:not([hidden]) span")];
      const cw = W + pad * 2, maxX = cw - pad, FS = 14;
      // 期間、漲跌那一行：每一段照網頁上的顏色畫；放不下就換行（比較圖最多 5 個指標、手機圖窄）
      const m = document.createElement("canvas").getContext("2d");
      const ro = box.querySelector(".readout"), roColor = getComputedStyle(ro).color;
      const draw = (g, n, color, st, paint) => {    // 畫（或只量）一個節點，st.x 往右推
        if (n.nodeType === 3) {
          if (!n.textContent) return;
          if (paint) { g.fillStyle = color; g.fillText(n.textContent, st.x, st.y); }
          st.x += g.measureText(n.textContent).width;
        } else if (n.nodeType === 1) {
          const s = getComputedStyle(n), was = g.font;
          if (+s.fontWeight >= 600) g.font = `700 ${FS}px ${font}`;
          n.childNodes.forEach(c => draw(g, c, s.color, st, paint)); g.font = was;
        }
      };
      m.font = `${FS}px ${font}`;
      const place = [];                             // 每一段：放在第幾行、x 多少
      let line = 0, px = pad;
      for (const n of ro.childNodes) {
        const st = {x: 0, y: 0}; draw(m, n, roColor, st, false);
        const blank = n.nodeType === 3 && !n.textContent.trim();
        if (px + st.x > maxX && px > pad) { line++; px = pad; if (blank) continue; }
        if (blank && px === pad) continue;
        place.push([n, line, px]); px += st.x;
      }
      const readH = (line + 1) * LH + 6;
      m.font = `12px ${font}`;
      const f1 = `資料至 ${last}${from ? "　來源：" + from : ""}`, f2 = "股市晴雨表 robert3h.github.io/market_weather・非投資建議";
      const two = m.measureText(f1 + "　" + f2).width > cw - pad * 2;   // 頁尾放不下就分兩行
      const legH = legs.length ? 22 : 0, footH = two ? 50 : 34;
      const chh = pad + titleH + readH + H + legH + footH;
      const cv = document.createElement("canvas"); cv.width = cw * S; cv.height = chh * S;
      const g = cv.getContext("2d"); g.scale(S, S);
      g.fillStyle = bg; g.fillRect(0, 0, cw, chh);
      g.textBaseline = "alphabetic";
      let y = pad + 18, x;
      g.font = `700 18px ${font}`; g.fillStyle = ink; g.fillText(name, pad, y);
      const nw = g.measureText(name).width;
      if (src && cw - pad * 2 - nw - 10 > 40) { g.font = `13px ${font}`; g.fillStyle = muted; g.fillText(src, pad + nw + 10, y, cw - pad * 2 - nw - 10); }
      g.font = `${FS}px ${font}`;
      for (const [n, ln, x0] of place) draw(g, n, roColor, {x: x0, y: pad + titleH + 14 + ln * LH}, true);
      g.drawImage(img, pad, pad + titleH + readH, W, H);
      y = pad + titleH + readH + H;
      if (legs.length) {                            // 圖例：虛線＋文字
        x = pad; g.font = `12px ${font}`;
        for (const l of legs) {
          const i = l.querySelector("i");
          if (i && i.classList.contains("sw")) {   // 景氣燈號的色塊圖例
            g.fillStyle = getComputedStyle(i).backgroundColor; g.fillRect(x, y - 1, 10, 10); x += 15;
          } else if (i) { g.strokeStyle = getComputedStyle(i).borderTopColor; g.lineWidth = 2; g.setLineDash([4, 3]);
            g.beginPath(); g.moveTo(x, y + 4); g.lineTo(x + 18, y + 4); g.stroke(); g.setLineDash([]); x += 23; }
          g.fillStyle = muted; g.fillText(l.textContent, x, y + 8); x += g.measureText(l.textContent).width + 14;
        }
        y += legH;
      }
      g.font = `12px ${font}`; g.fillStyle = muted;
      if (two) { g.fillText(f1, pad, y + 20, cw - pad * 2); g.fillText(f2, pad, y + 37, cw - pad * 2); }
      else g.fillText(f1 + "　" + f2, pad, y + 20, cw - pad * 2);
      cv.toBlob(bl => bl ? ok({blob: bl, url: cv.toDataURL("image/png"), name, last}) : fail(new Error("toBlob")), "image/png");
    };
    img.src = url;
  });
}
function xpName(box, info) {
  return `股市晴雨表_${info.name}${box._range ? "_" + (RANGE_LABEL[box._range] || box._range) : ""}_資料至${info.last}.png`.replace(/[\\/:*?"<>|\s]+/g, "");
}
document.querySelectorAll(".xp").forEach(xp => {
  const box = xp.closest(".chart, .cmp, .ndc, .calbox, .sbox"), msg = xp.querySelector(".xp-msg");
  const say = t => { msg.textContent = t; clearTimeout(xp._t); xp._t = setTimeout(() => { msg.textContent = ""; }, 4000); };
  const copyBtn = xp.querySelector('[data-x="copy"]');
  if (!(navigator.clipboard && window.ClipboardItem)) copyBtn.hidden = true;   // 不支援複製圖片的瀏覽器就不顯示這一項
  // 分享（2026-12-04）：手機各自的分享選單（iPhone、Android 自動是自己的樣子），不用分開寫。
  // iPhone 的 Safari 要「點下去的當下」就叫分享選單，所以選單一打開就先把圖做好放著；圖換了（期間、模式、顏色）就重做
  const shareBtn = xp.querySelector('[data-x="share"]');
  if (!navigator.share) shareBtn.textContent = "複製連結";
  const link = SITE + "#" + ((box.closest("[id]") || {}).id || "");
  const sig = () => [box._range, box._mode, (box.querySelector(".readout") || {}).textContent,
    document.documentElement.getAttribute("data-theme"), document.documentElement.getAttribute("data-updn")].join("|");
  const prep = () => { const s = sig(); if (xp._sig === s) return; xp._sig = s; xp._shot = null;
    chartImage(box).then(i => { if (xp._sig === s) xp._shot = i; }).catch(() => { xp._sig = null; }); };
  xp.addEventListener("toggle", () => { if (xp.open && navigator.share) prep(); });
  shareBtn.addEventListener("pointerenter", () => { if (navigator.share) prep(); });
  const copyLink = () => (navigator.clipboard ? navigator.clipboard.writeText(link) : Promise.reject())
    .then(() => say("已複製連結，可以貼到 LINE"), () => say("連結：" + link));
  xp.addEventListener("click", ev => {
    const btn = ev.target.closest("button[data-x]"); if (!btn) return;
    const act = btn.dataset.x;
    if (act === "share") {
      if (!navigator.share) { copyLink(); return; }
      const go = info => {
        const t = `${info.name}（資料至 ${info.last}）`;
        const file = new File([info.blob], xpName(box, info), {type: "image/png"});
        if (navigator.canShare && navigator.canShare({files: [file]}))
          return navigator.share({files: [file], title: t, text: t + "\n" + link});
        return navigator.share({title: t, text: t, url: link});   // 不能分享圖片檔（例如某些 App 內建瀏覽器）→ 分享網址
      };
      const ready = xp._sig === sig() && xp._shot;
      (ready ? go(xp._shot) : chartImage(box).then(go)).then(() => say("已分享"), e => {
        if (e && e.name === "AbortError") return;   // 自己按了取消
        xp._sig = null; prep(); say("圖剛做好，請再按一次「分享」");   // iPhone：等做圖太久就不讓叫分享選單
      });
      return;
    }
    if (act === "copy") {   // Safari 要在點擊當下就呼叫 clipboard.write，所以把「做圖」的 Promise 直接交給它
      const p = chartImage(box);
      navigator.clipboard.write([new ClipboardItem({"image/png": p.then(r => r.blob)})])
        .then(() => { say("已複製，可以直接貼到 PPT、LINE"); })
        .catch(() => say("這個瀏覽器不能複製圖片，請改用「下載 PNG」"));
      return;
    }
    chartImage(box).then(info => {
      if (act === "png") {
        const file = new File([info.blob], xpName(box, info), {type: "image/png"});
        if (matchMedia("(pointer:coarse)").matches && navigator.canShare && navigator.canShare({files: [file]})) {
          navigator.share({files: [file]}).catch(() => {});   // 手機：叫出分享選單，可以存到相簿
        } else {
          const a = document.createElement("a"); a.href = URL.createObjectURL(info.blob); a.download = file.name;
          document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
        }
        say("已存成圖片");
      } else {               // 只印這一張圖：放進列印專用的框，印完拿掉；在列印視窗選「另存為 PDF」就是 PDF
        let pr = document.getElementById("xp-print");
        if (!pr) { pr = document.createElement("div"); pr.id = "xp-print"; document.body.appendChild(pr); }
        const im = new Image(); im.alt = info.name + "走勢圖"; im.src = info.url;
        pr.replaceChildren(im);
        const done = () => { document.documentElement.classList.remove("print1"); pr.replaceChildren(); removeEventListener("afterprint", done); };
        addEventListener("afterprint", done);
        document.documentElement.classList.add("print1");
       
        // 2026-12-06 Robert：日曆這種直的圖印出來被切成兩頁 → 整張縮到一頁裡（max-height），直的圖用直向紙、橫的用橫向
        im.decode().catch(() => {}).then(() => {
          let pg = document.getElementById("xp-page");
          if (!pg) { pg = document.createElement("style"); pg.id = "xp-page"; document.head.appendChild(pg); }
          pg.textContent = `@page{size:${im.naturalHeight > im.naturalWidth ? "portrait" : "landscape"}}`;
          window.print();
        });
      }
    }).catch(() => say("圖還沒畫好，請稍等一下再按"));
  });
});
let resizeTimer;
window.addEventListener("resize", () => {
  clearTimeout(resizeTimer);
  resizeTimer = setTimeout(() => document.querySelectorAll(".sheet[open] .ind:not([hidden]) > .chart").forEach(b => { if (b._data) render(b); }), 150);
});
