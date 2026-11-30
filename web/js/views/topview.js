// 站位视图：俯视球场上和视频同步回放场上的人（近端蓝、远端橙，带 2 秒尾迹），可以叠加站位热度图。
// 数据来自 /api/<编号>/frames/court：每 0.1 秒一组主场内人的脚点，已换算成球场坐标（米）。
// 还不区分是谁（阶段 3 做），按脚点在网的哪一侧分近端 / 远端。
import { state, on, fmt } from '../state.js';
import { segs } from '../segments.js';
import { loadNearTracks, hasNearTracks, nearAt, NEAR_COLORS, gameAt, nearRallies } from '../neartracks.js';

const W = 6.10, L = 13.40, NET = 6.70, SINGLES = 0.46, SHORT = 1.98, LONG_D = 0.76;
const X0 = -0.8, X1 = W + 0.8, Y0 = -0.3, Y1 = L + 1.5;     // 和自动主场选区的外扩余量一致
const CELL = 0.25;                                          // 热度图格子 0.25 米
const NX = Math.round((X1 - X0) / CELL), NY = Math.round((Y1 - Y0) / CELL);
const TRAIL_S = 2;
const C = { near: '#3987e5', far: '#d95926', surface: '#1f2229', line: '#8a8f98', net: '#c9ccd2', text: '#c9ccd2' };
// 单一蓝色色阶（dataviz 参考色板 blue 700→100）：深色背景上数值越小越接近背景，越大越亮
const RAMP = ['#0d366b', '#104281', '#184f95', '#1c5cab', '#256abf', '#2a78d6', '#3987e5', '#5598e7', '#6da7ec', '#86b6ef', '#9ec5f4', '#b7d3f6', '#cde2fb'];
const FILTERS = { all: '全部时间', rally: '仅回合内', idle: '仅空闲', game: '当前这一局', cur: '当前这一分' };
const WHO = { all: '所有人', A: '只看近端 A', B: '只看近端 B' };

const tv = { vid: null, data: null, loading: null, error: null, body: null, canvas: null, bg: null, k: 1,
             heat: true, filter: 'rally', who: 'all', grid: null, gridMax: 1, stats: null };

const half = y => (y < NET ? 'near' : 'far');

async function ensureData(id) {
  if (tv.vid === id && (tv.data || tv.error)) return;
  if (tv.vid === id && tv.loading) return tv.loading;
  tv.vid = id; tv.data = null; tv.error = null;
  tv.loading = fetch(`/api/${id}/frames/court`).then(async r => {
    const j = await r.json();
    if (!r.ok) throw new Error(j.error || r.statusText);
    tv.data = j;
  }).catch(err => { tv.error = err.message; }).finally(() => { tv.loading = null; });
  return tv.loading;
}

// ---------- 筛选：哪些采样时刻算进热度图 ----------
function intervals() {
  const live = segs.list.filter(s => !s.deleted).map(s => [s.start_s, s.end_s]).sort((a, b) => a[0] - b[0]);
  if (tv.filter === 'cur') { const s = segs.list[segs.cur]; return s && !s.deleted ? [[s.start_s, s.end_s]] : []; }
  if (tv.filter === 'game') {      // 当前这一局：近端身份数据里和当前这一分同一局的所有分
    const s = segs.list[segs.cur] || null;
    const g = gameAt(s ? (s.start_s + s.end_s) / 2 : state.time); if (!g) return [];
    return g.game.rallies.map(i => nearRallies()[i]).map(r => [r.start_s, r.end_s]);
  }
  return live;
}
function selector() {
  if (tv.filter === 'all') return () => true;
  const iv = intervals();
  const inside = t => { let lo = 0, hi = iv.length - 1;            // 二分找 t 所在的回合
    while (lo <= hi) { const m = (lo + hi) >> 1; if (iv[m][1] < t) lo = m + 1; else if (iv[m][0] > t) hi = m - 1; else return true; }
    return false; };
  return tv.filter === 'idle' ? t => !inside(t) : inside;
}

function computeHeat() {
  const d = tv.data; if (!d) return;
  const grid = new Float32Array(NX * NY);
  const keep = selector();
  const st = { samples: 0, two: 0, near: 0, zones: { back: 0, mid: 0, front: 0, left: 0, right: 0 } };
  for (let i = 0; i < d.t.length; i++) {
    if (!keep(d.t[i])) continue;
    st.samples++;
    let nNear = 0;
    for (const [x, y] of d.p[i]) {
      const gx = Math.floor((x - X0) / CELL), gy = Math.floor((y - Y0) / CELL);
      if (gx >= 0 && gx < NX && gy >= 0 && gy < NY) grid[gy * NX + gx] += d.dt;
      if (half(y) === 'near') {
        nNear++; st.near++;
        st.zones[y < NET / 3 ? 'back' : y < NET * 2 / 3 ? 'mid' : 'front']++;
        st.zones[x < W / 2 ? 'left' : 'right']++;
      }
    }
    if (nNear === 2) st.two++;
  }
  // 色阶上限取非零格子的 98 百分位，避免几个久站的格子（比如发球位）把其余格子都压暗
  // 近端 A、B 各自的分区占比（只在回合内有 A、B）；只看 A 或 B 时热度图也只算这个人
  st.person = null; st.pair = null;
  if (hasNearTracks()) {
    st.person = {};
    if (tv.who !== 'all') grid.fill(0);
    for (const n of ['A', 'B']) {
      const z = { n: 0, back: 0, mid: 0, front: 0, left: 0, right: 0 };
      for (const r of nearRallies()) for (const [t, x, y] of r[n] || []) {
        if (!keep(t)) continue;
        z.n++; z[y < NET / 3 ? 'back' : y < NET * 2 / 3 ? 'mid' : 'front']++; z[x < W / 2 ? 'left' : 'right']++;
        if (tv.who === n) {
          const gx = Math.floor((x - X0) / CELL), gy = Math.floor((y - Y0) / CELL);
          if (gx >= 0 && gx < NX && gy >= 0 && gy < NY) grid[gy * NX + gx] += d.dt;
        }
      }
      st.person[n] = z;
    }
    // 两人相对位置：A、B 在同一采样时刻都有点才算
    const pr = { n: 0, fb: 0, lr: 0, diag: 0, dist: 0, aFront: 0 };
    for (const r of nearRallies()) {
      const B = new Map((r.B || []).map(p => [p[0], p]));
      for (const a of r.A || []) {
        const b = B.get(a[0]); if (!b || !keep(a[0])) continue;
        const sh = pairShape(a, b);
        pr.n++; pr[sh.kind]++; pr.dist += sh.dist; if (sh.kind === 'fb' && sh.front === 'A') pr.aFront++;
      }
    }
    st.pair = pr;
  }
  const nz = [...grid].filter(v => v > 0).sort((a, b) => a - b);
  tv.gridMax = nz.length ? Math.max(nz[Math.floor(nz.length * 0.98)], d.dt) : 1;
  tv.grid = grid; tv.stats = st;
}

// ---------- 画图 ----------
const px = (x, y) => [(x - X0) * tv.k, (Y1 - y) * tv.k];       // 近端在下、远端在上，从近端看左边 x=0 在左
function rampColor(v) { const f = Math.min(1, v / tv.gridMax); return RAMP[Math.min(RAMP.length - 1, Math.floor(f * RAMP.length))]; }

function drawBackground() {
  const cw = tv.canvas.width, ch = tv.canvas.height;
  const bg = tv.bg = document.createElement('canvas'); bg.width = cw; bg.height = ch;
  const g = bg.getContext('2d');
  g.fillStyle = C.surface; g.fillRect(0, 0, cw, ch);
  if (tv.heat && tv.grid) {
    const s = CELL * tv.k;
    for (let gy = 0; gy < NY; gy++) for (let gx = 0; gx < NX; gx++) {
      const v = tv.grid[gy * NX + gx]; if (!v) continue;
      g.fillStyle = rampColor(v);
      const [x, y] = px(X0 + gx * CELL, Y0 + (gy + 1) * CELL);
      g.fillRect(x, y, s + 0.5, s + 0.5);
    }
  }
  g.strokeStyle = C.line; g.lineWidth = 1;
  const seg = (a, b, c, d) => { const p = px(a, b), q = px(c, d); g.beginPath(); g.moveTo(p[0], p[1]); g.lineTo(q[0], q[1]); g.stroke(); };
  for (const x of [0, SINGLES, W - SINGLES, W]) seg(x, 0, x, L);
  for (const y of [0, LONG_D, NET - SHORT, NET + SHORT, L - LONG_D, L]) seg(0, y, W, y);
  seg(W / 2, 0, W / 2, NET - SHORT); seg(W / 2, NET + SHORT, W / 2, L);
  g.strokeStyle = C.net; g.lineWidth = 2; seg(-0.3, NET, W + 0.3, NET);
  g.fillStyle = C.text; g.font = '11px sans-serif';
  const [lx, ly] = px(X0 + 0.05, NET); g.fillText('网', lx, ly - 4);
  const [nx, ny] = px(W / 2, Y0); g.textAlign = 'center'; g.fillText('近端（摄像机这边）', nx, ny - 3);
  const [fx, fy] = px(W / 2, Y1); g.fillText('远端', fx, fy + 12); g.textAlign = 'left';
}

function sampleIndex(t) {           // 最后一个 <= t 的采样
  const T = tv.data.t; let lo = 0, hi = T.length - 1;
  if (!T.length || t < T[0]) return -1;
  while (lo < hi) { const m = (lo + hi + 1) >> 1; if (T[m] <= t) lo = m; else hi = m - 1; }
  return lo;
}

// 两人相对位置：连线和网的夹角 ≥ 60° 算前后站位（进攻），≤ 30° 算左右站位（防守），中间算斜线（轮转过渡）
const PAIR = { fb: '前后站位', lr: '左右站位', diag: '斜线' };
function pairShape(a, b) {
  const dx = Math.abs(a[1] - b[1]), dy = Math.abs(a[2] - b[2]);
  const ang = Math.atan2(dy, dx) * 180 / Math.PI;           // 0° = 和网平行（并排），90° = 垂直于网（一前一后）
  const kind = ang >= 60 ? 'fb' : ang <= 30 ? 'lr' : 'diag';
  const front = a[2] > b[2] ? 'A' : 'B';                    // y 越大越靠网
  return { dx, dy, dist: Math.hypot(dx, dy), ang, kind, front };
}

function dot(g, x, y, color, label) {      // 当前位置：实心点 + 描边（叠在蓝色热度图上用白圈，否则近端蓝点会淹没），可带字母
  const [cx, cy] = px(x, y);
  g.beginPath(); g.arc(cx, cy, 6, 0, Math.PI * 2);
  g.fillStyle = color; g.fill(); g.lineWidth = 2; g.strokeStyle = tv.heat ? '#ffffff' : C.surface; g.stroke();
  if (label) { g.font = 'bold 12px sans-serif'; g.lineWidth = 3; g.strokeStyle = C.surface; g.strokeText(label, cx + 8, cy + 4); g.fillStyle = '#fff'; g.fillText(label, cx + 8, cy + 4); }
}
function trailDot(g, x, y, color, a) {
  const [cx, cy] = px(x, y);
  g.globalAlpha = 0.15 + 0.45 * a; g.fillStyle = color;
  g.beginPath(); g.arc(cx, cy, 2, 0, Math.PI * 2); g.fill(); g.globalAlpha = 1;
}

function drawFrame(t = state.time) {
  if (!tv.canvas || !tv.data || state.view !== 'heatmap') return;
  if (!tv.bg) drawBackground();
  const g = tv.canvas.getContext('2d');
  g.drawImage(tv.bg, 0, 0);
  const i = sampleIndex(t); const info = tv.body.querySelector('#tvNow');
  if (i < 0 || t - tv.data.t[i] > 0.5) { if (info) info.textContent = '此刻没有站位数据（摄像机在动或还没检测到）'; return; }
  // 回合内、有近端身份数据时：近端按 A、B 分色，没接到 A、B 上的近端框（路人）画成灰色小圈
  const ab = hasNearTracks() ? nearAt(t, TRAIL_S) : null;
  const useAB = !!ab;
  for (let j = i; j >= 0 && tv.data.t[j] > t - TRAIL_S; j--) {          // 尾迹：过去 2 秒，越早越淡
    const a = 1 - (t - tv.data.t[j]) / TRAIL_S;
    for (const [x, y] of tv.data.p[j]) if (!useAB || half(y) === 'far') trailDot(g, x, y, C[half(y)], a);
  }
  if (useAB) for (const n of ['A', 'B']) for (const p of ab[n + 'trail']) trailDot(g, p[1], p[2], NEAR_COLORS[n], 1 - (t - p[0]) / TRAIL_S);
  const now = tv.data.p[i];
  let nNear = 0, nFar = 0, nOther = 0;
  for (const [x, y] of now) {
    if (half(y) === 'far') { dot(g, x, y, C.far); nFar++; continue; }
    nNear++;
    if (!useAB) { dot(g, x, y, C.near); continue; }
    const mine = ['A', 'B'].some(n => ab[n] && Math.abs(ab[n][1] - x) < 0.02 && Math.abs(ab[n][2] - y) < 0.02);
    if (!mine) { const [cx, cy] = px(x, y); g.beginPath(); g.arc(cx, cy, 4, 0, Math.PI * 2); g.lineWidth = 1.5; g.strokeStyle = '#9aa0aa'; g.stroke(); nOther++; }
  }
  let shape = null;
  if (useAB && ab.A && ab.B) {                 // A、B 连线，中间标距离
    shape = pairShape(ab.A, ab.B);
    const [ax, ay] = px(ab.A[1], ab.A[2]), [bx, by] = px(ab.B[1], ab.B[2]);
    g.strokeStyle = '#ffffff'; g.globalAlpha = 0.85; g.lineWidth = 2;
    g.beginPath(); g.moveTo(ax, ay); g.lineTo(bx, by); g.stroke(); g.globalAlpha = 1;
    const label = `${shape.dist.toFixed(1)} 米`;
    g.font = '11px sans-serif'; g.lineWidth = 3; g.strokeStyle = C.surface;
    g.strokeText(label, (ax + bx) / 2 + 6, (ay + by) / 2 - 4); g.fillStyle = '#fff'; g.fillText(label, (ax + bx) / 2 + 6, (ay + by) / 2 - 4);
  }
  if (useAB) for (const n of ['A', 'B']) if (ab[n]) dot(g, ab[n][1], ab[n][2], NEAR_COLORS[n], n);
  const pairEl = tv.body.querySelector('#tvPair');
  if (pairEl) pairEl.innerHTML = shape
    ? `<b>${PAIR[shape.kind]}</b>${shape.kind === 'fb' ? `（${shape.front} 在前）` : ''} · 相距 ${shape.dist.toFixed(1)} 米 · 前后差 ${shape.dy.toFixed(1)} 米 · 左右差 ${shape.dx.toFixed(1)} 米 · 连线和网夹角 ${shape.ang.toFixed(0)}°`
    : (useAB ? '此刻 A、B 没有同时检出' : '回合外不分 A、B');
  if (info) info.textContent = `${fmt.mmss(t, 1)} · 近端 ${nNear} 人${useAB ? `（A ${ab.A ? '✓' : '—'} B ${ab.B ? '✓' : '—'}${nOther ? `，${nOther} 个未分配` : ''}）` : ''} · 远端 ${nFar} 人`;
}

function pct(a, b) { return b ? `${Math.round(a / b * 100)}%` : '—'; }
function statsHtml() {
  const s = tv.stats; if (!s) return '';
  const z = s.zones, n = s.near;
  return `
    <table>
      <tr><td>样本</td><td>${s.samples} 个采样时刻（每 ${tv.data.dt} 秒一个，约 ${fmt.mmss(s.samples * tv.data.dt, 0)}）</td></tr>
      <tr><td>近端正好 2 人</td><td>${s.two}/${s.samples}（${pct(s.two, s.samples)}）</td></tr>
      <tr><td>近端前 / 中 / 后场</td><td>${pct(z.front, n)} / ${pct(z.mid, n)} / ${pct(z.back, n)}</td></tr>
      <tr><td>近端左 / 右半边</td><td>${pct(z.left, n)} / ${pct(z.right, n)}</td></tr>
      ${s.pair?.n ? `
      <tr><td>两人站位</td><td>前后 ${pct(s.pair.fb, s.pair.n)} · 左右 ${pct(s.pair.lr, s.pair.n)} · 斜线 ${pct(s.pair.diag, s.pair.n)}（${s.pair.n} 个 A、B 都在的时刻）</td></tr>
      <tr><td>平均相距</td><td>${(s.pair.dist / s.pair.n).toFixed(1)} 米</td></tr>
      <tr><td>前后站位时谁在前</td><td>A ${pct(s.pair.aFront, s.pair.fb)} · B ${pct(s.pair.fb - s.pair.aFront, s.pair.fb)}</td></tr>` : ''}
      ${s.person ? ['A', 'B'].map(k => { const q = s.person[k]; return `
      <tr><td><i class="dotc" style="background:${NEAR_COLORS[k]}"></i>${k} 前 / 中 / 后</td><td>${pct(q.front, q.n)} / ${pct(q.mid, q.n)} / ${pct(q.back, q.n)}（${q.n} 个点）</td></tr>
      <tr><td><i class="dotc" style="background:${NEAR_COLORS[k]}"></i>${k} 左 / 右</td><td>${pct(q.left, q.n)} / ${pct(q.right, q.n)}</td></tr>`; }).join('') : ''}
    </table>
    <div class="dim small" style="margin-top:4px">两人站位按 A、B 连线和网的夹角分：≥ 60° 前后、≤ 30° 左右、中间算斜线。前中后场按近端半场三等分（每段约 2.23 米）；百分比的分母是近端的脚点数 ${n}（每个采样时刻每人算一个），只用模型检出，没有插值或人工标注。</div>`;
}

function legendHtml() {
  const bar = RAMP.map(c => `<span style="background:${c}"></span>`).join('');
  return `
    <div class="tv-legend">
      ${hasNearTracks() ? `<span><i style="background:${NEAR_COLORS.A}"></i>近端 A</span><span><i style="background:${NEAR_COLORS.B}"></i>近端 B</span>`
        : `<span><i style="background:${C.near}"></i>近端（我方）</span>`}
      <span><i style="background:${C.far}"></i>远端（对手）</span>
      ${tv.heat ? `<span class="dim">格子 ${CELL} 米</span>` : ''}
    </div>
    ${tv.heat ? `<div class="tv-ramp"><span class="dim small">0</span><span class="bar">${bar}</span><span class="dim small">≥${tv.gridMax.toFixed(1)} 秒/格</span></div>` : ''}`;
}

function layout() {
  const cs = getComputedStyle(tv.body);
  const avail = tv.body.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 2;
  // 整个球场尽量不用滚动就能看全：宽度按面板宽，高度不超过面板高度减去上方控件
  const top = tv.canvas.parentElement.offsetTop - tv.body.offsetTop;
  const k = Math.min(avail / (X1 - X0), Math.max(360, tv.body.clientHeight - top - 40) / (Y1 - Y0));
  const w = (X1 - X0) * k, h = (Y1 - Y0) * k;
  const dpr = window.devicePixelRatio || 1;
  tv.canvas.width = Math.round(w * dpr); tv.canvas.height = Math.round(h * dpr);
  tv.canvas.style.width = `${w}px`; tv.canvas.style.height = `${h}px`;
  tv.k = k * dpr; tv.bg = null;
  drawFrame();
}

function refreshHeat() {
  if (!tv.body || state.view !== 'heatmap' || !tv.data) return;
  computeHeat(); tv.bg = null;
  tv.body.querySelector('#tvLegend').innerHTML = legendHtml();
  tv.body.querySelector('#tvStats').innerHTML = statsHtml();
  drawFrame();
}

function hover(e) {
  const tip = tv.body.querySelector('#tvTip');
  if (!tv.heat || !tv.grid) { tip.style.display = 'none'; return; }
  const dpr = window.devicePixelRatio || 1;
  const x = X0 + e.offsetX * dpr / tv.k, y = Y1 - e.offsetY * dpr / tv.k;
  const gx = Math.floor((x - X0) / CELL), gy = Math.floor((y - Y0) / CELL);
  const v = gx >= 0 && gx < NX && gy >= 0 && gy < NY ? tv.grid[gy * NX + gx] : 0;
  tip.style.display = 'block';
  tip.style.left = `${e.offsetX + 12}px`; tip.style.top = `${e.offsetY + 8}px`;
  tip.textContent = `x ${x.toFixed(1)} 米，y ${y.toFixed(1)} 米（${half(y) === 'near' ? '近端' : '远端'}）· ${v.toFixed(1)} 秒`;
}

let ro = null;
export default {
  id: 'heatmap', label: '站位', title: '俯视站位和热度图',
  available: v => (!v.has.court ? '需要先在“标定”视图里标定场地' : !v.has.persons ? '需要人体检测：.\\run.bat process ' + v.id : true),
  async render(el, video) {
    tv.body = el;
    el.innerHTML = '<div class="dim">正在换算站位（第一次打开约 5–10 秒）…</div>';
    await Promise.all([ensureData(video.id), video.has.near_tracks ? loadNearTracks(video.id) : null]);
    if (state.view !== 'heatmap' || tv.body !== el) return;
    if (tv.error) { el.innerHTML = `<div class="placeholder">${tv.error}</div>`; return; }
    el.innerHTML = `
      <div class="tv-controls">
        <label><input type="checkbox" id="tvHeat" ${tv.heat ? 'checked' : ''}> 热度图</label>
        ${hasNearTracks() ? `<select id="tvWho">${Object.entries(WHO).map(([k, v]) => `<option value="${k}" ${k === tv.who ? 'selected' : ''}>${v}</option>`).join('')}</select>` : ''}
        <select id="tvFilter">${Object.entries(FILTERS).map(([k, v]) => `<option value="${k}" ${k === tv.filter ? 'selected' : ''}>${v}</option>`).join('')}</select>
      </div>
      <div id="tvLegend"></div>
      <div class="tv-wrap"><canvas id="tvCanvas"></canvas><div id="tvTip" class="tv-tip"></div></div>
      <div id="tvNow" class="small mono" style="margin:4px 0"></div>
      <div id="tvPair" class="small" style="margin:2px 0 4px"></div>
      <h4>站位统计（${FILTERS[tv.filter]}）</h4><div id="tvStats"></div>
      <div class="dim small" style="margin-top:8px">${hasNearTracks() ? '近端 A、B 只在一分之内区分（A 是这一分出现最多的人），跨分还没对应到同一个人；回合外不分 A、B。' : '还没区分是谁，按网的哪一侧分近端 / 远端。'}远端人小、容易被挡，位置误差比近端大，只作参考。</div>`;
    tv.canvas = el.querySelector('#tvCanvas');
    el.querySelector('#tvHeat').onchange = e => { tv.heat = e.target.checked; refreshHeat(); };
    const who = el.querySelector('#tvWho'); if (who) who.onchange = e => { tv.who = e.target.value; refreshHeat(); };
    el.querySelector('#tvFilter').onchange = e => { tv.filter = e.target.value; el.querySelector('h4').textContent = `站位统计（${FILTERS[tv.filter]}）`; refreshHeat(); };
    tv.canvas.addEventListener('mousemove', hover);
    tv.canvas.addEventListener('mouseleave', () => { el.querySelector('#tvTip').style.display = 'none'; });
    ro?.disconnect(); ro = new ResizeObserver(() => layout()); ro.observe(el);
    computeHeat();
    el.querySelector('#tvLegend').innerHTML = legendHtml();
    el.querySelector('#tvStats').innerHTML = statsHtml();
    layout();
  },
  leave() { ro?.disconnect(); ro = null; tv.canvas = null; tv.bg = null; },
};

on('frame', t => drawFrame(t));
on('segments', () => { if (tv.filter !== 'all') refreshHeat(); });
on('cur', () => { if (tv.filter === 'cur' || tv.filter === 'game') refreshHeat(); });
on('nearTracks', () => { if (tv.filter === 'game' || tv.who !== 'all' || tv.stats?.person) refreshHeat(); });
