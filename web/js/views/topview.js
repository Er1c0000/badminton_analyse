// 站位视图：俯视球场上和视频同步回放场上的人（近端 A 蓝、B 橙，远端灰，带 2 秒尾迹），叠加站位热度图和统计。
// 只负责显示：热度图、筛选、分区占比、两人相对位置都由后端算（/api/<编号>/stats，analysis.py）。
// 回放用的逐帧位置：/api/<编号>/frames/court（所有人，米）和 /api/<编号>/near_tracks（近端 A、B 和逐时刻的两人站位）。
import { state, on, fmt } from '../state.js';
import { segs } from '../segments.js';
import { loadNearTracks, hasNearTracks, nearAt, NEAR_COLORS } from '../neartracks.js';

const W = 6.10, L = 13.40, NET = 6.70, SINGLES = 0.46, SHORT = 1.98, LONG_D = 0.76;
const X0 = -0.8, X1 = W + 0.8, Y0 = -0.3, Y1 = L + 1.5;     // 画布范围，和后端热度图网格一致
const TRAIL_S = 2;
const C = { near: '#3987e5', far: '#a0a6b0', surface: '#1f2229', line: '#4f545d', net: '#d8dbe0', text: '#9aa0aa' };   // 场线压暗，网保持亮
// “所有人”用单一蓝色色阶（dataviz 参考色板 blue 700→100）：深色背景上数值越小越接近背景，越大越亮
const RAMP = ['#0d366b', '#104281', '#184f95', '#1c5cab', '#256abf', '#2a78d6', '#3987e5', '#5598e7', '#6da7ec', '#86b6ef', '#9ec5f4', '#b7d3f6', '#cde2fb'];
const FILTERS = { all: '全部时间', rally: '仅回合内', idle: '仅空闲', game: '当前这一局', cur: '当前这一分' };
const WHO = { both: 'A、B 两色', A: '只看近端 A', B: '只看近端 B', overlap: '两人共同区域', all: '所有人（含远端）' };
// 热度色阶（低 → 高）：A 蓝 → 冰蓝，B 橙 → 浅琥珀，共同区域暖白。实时位置的点用饱和的本色加白边，和柔和的热度区分开
const HEAT_RAMP = { A: ['#3987e5', '#a9cdf6'], B: ['#d95926', '#f7b68c'], overlap: ['#bdb6a6', '#fbf6ea'] };
const PAIR = { fb: '前后站位', lr: '左右站位', diag: '斜线' };

const tv = { vid: null, data: null, loading: null, error: null, body: null, canvas: null, bg: null, k: 1,
             heat: true, smooth: true, c80: true, c50: true, filter: null, who: 'both', stats: null, req: 0 };   // filter 默认：有近端身份时“当前这一局”（A、B 只在一局之内指同一个人），否则“仅回合内”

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

// ---------- 统计：后端算 ----------
const whoNow = () => (hasNearTracks() ? tv.who : 'all');
function refT() {            // “当前这一分 / 这一局”以当前选中的那一分为准，没有就用播放时间
  const s = segs.list[segs.cur];
  return s && !s.deleted ? (s.start_s + s.end_s) / 2 : state.time;
}
async function fetchStats() {
  const id = tv.vid, req = ++tv.req;
  const q = new URLSearchParams({ filter: tv.filter });
  if (tv.filter === 'cur' || tv.filter === 'game') q.set('t', refT().toFixed(2));
  const r = await fetch(`/api/${id}/stats?${q}`, { cache: 'no-store' });
  const j = await r.json();
  if (req !== tv.req) return false;          // 期间又换了筛选：丢掉旧结果
  if (!r.ok) throw new Error(j.error || r.statusText);
  tv.stats = j;
  return true;
}

// ---------- 画图 ----------
const px = (x, y) => [(x - X0) * tv.k, (Y1 - y) * tv.k];       // 近端在下、远端在上，从近端看左边 x=0 在左
const hexRgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));

// 热度层：先画到 nx×ny 的小画布（一格一个像素），再放大到球场上。平滑模式用后端的高斯平滑结果 + 双线性放大，
// 网格模式用原始统计 + 最近邻放大。透明度 = 强度^0.65，低频区域也看得见。
const lerp = (a, b, f) => a.map((v, i) => Math.round(v + (b[i] - v) * f));
function heatLayer(values, max, ramp) {
  const G = tv.stats.grid, off = document.createElement('canvas'); off.width = G.nx; off.height = G.ny;
  const img = off.getContext('2d').createImageData(G.nx, G.ny), c0 = hexRgb(ramp[0]), c1 = hexRgb(ramp[1]);
  for (let gy = 0; gy < G.ny; gy++) for (let gx = 0; gx < G.nx; gx++) {
    const v = values[gy * G.nx + gx]; if (!v) continue;
    const f = Math.min(1, v / max); if (f < 0.02) continue;
    const [r, g, b] = lerp(c0, c1, f), o = ((G.ny - 1 - gy) * G.nx + gx) * 4;     // 图像第 0 行是最远（y 最大）
    img.data[o] = r; img.data[o + 1] = g; img.data[o + 2] = b; img.data[o + 3] = Math.round(255 * 0.92 * f ** 0.65);
  }
  off.getContext('2d').putImageData(img, 0, 0);
  return off;
}
function drawHeat(g, off) {
  const G = tv.stats.grid, [x, y] = px(G.x0, G.y0 + G.ny * G.cell);
  g.imageSmoothingEnabled = tv.smooth;
  g.drawImage(off, x, y, G.nx * G.cell * tv.k, G.ny * G.cell * tv.k);
  g.imageSmoothingEnabled = true;
}
// 轮廓线：在平滑后的网格上找等于 level 的等值线（marching squares，线性插值），格子中心为采样点
function contourSegs(values, level) {
  const G = tv.stats.grid, nx = G.nx, ny = G.ny, v = (x, y) => values[y * nx + x], segs = [];
  const at = (x0, y0, x1, y1) => { const a = v(x0, y0), b = v(x1, y1), f = (level - a) / (b - a || 1e-9); return [x0 + (x1 - x0) * f, y0 + (y1 - y0) * f]; };
  for (let y = 0; y < ny - 1; y++) for (let x = 0; x < nx - 1; x++) {
    const c = (v(x, y) >= level) | (v(x + 1, y) >= level) << 1 | (v(x + 1, y + 1) >= level) << 2 | (v(x, y + 1) >= level) << 3;
    if (c === 0 || c === 15) continue;
    const B = () => at(x, y, x + 1, y), R = () => at(x + 1, y, x + 1, y + 1), T = () => at(x, y + 1, x + 1, y + 1), Lf = () => at(x, y, x, y + 1);
    const table = { 1: [[Lf, B]], 2: [[B, R]], 3: [[Lf, R]], 4: [[R, T]], 5: [[Lf, T], [B, R]], 6: [[B, T]], 7: [[Lf, T]],
                    8: [[Lf, T]], 9: [[B, T]], 10: [[Lf, B], [R, T]], 11: [[R, T]], 12: [[Lf, R]], 13: [[B, R]], 14: [[Lf, B]] };
    for (const [p, q] of table[c]) segs.push([p(), q()]);
  }
  return segs;
}
function drawContour(g, values, level, color, dashed) {
  if (level == null) return;
  const G = tv.stats.grid, toPx = ([gx, gy]) => px(G.x0 + (gx + 0.5) * G.cell, G.y0 + (gy + 0.5) * G.cell);
  g.strokeStyle = color; g.lineWidth = dashed ? 1.5 : 2.2; g.setLineDash(dashed ? [5, 4] : []); g.lineJoin = 'round';
  g.beginPath();
  for (const [a, b] of contourSegs(values, level)) { const [x1, y1] = toPx(a), [x2, y2] = toPx(b); g.moveTo(x1, y1); g.lineTo(x2, y2); }
  g.stroke(); g.setLineDash([]);
}

function heatData(k) {        // 平滑 / 原始，以及色阶上限（A、B 用统一上限）
  const st = tv.stats, H = tv.smooth ? st.heat_smooth : st.heat, M = tv.smooth ? st.heat_smooth_max : st.heat_max;
  return [H[k], k === 'A' || k === 'B' ? M.AB : M[k]];
}

function drawBackground() {
  const cw = tv.canvas.width, ch = tv.canvas.height;
  const bg = tv.bg = document.createElement('canvas'); bg.width = cw; bg.height = ch;
  const g = bg.getContext('2d');
  g.fillStyle = C.surface; g.fillRect(0, 0, cw, ch);
  if (tv.heat && tv.stats) {
    const who = whoNow();
    if (who === 'all') {
      const [v, m] = heatData('all'); drawHeat(g, heatLayer(v, m, [RAMP[3], RAMP[11]]));
    } else if (who === 'both') {      // A、B 两层淡填充（滤色叠加），主体是两人各自的覆盖范围轮廓线
      const [va, ma] = heatData('A'), [vb, mb] = heatData('B');
      g.globalAlpha = 0.55; drawHeat(g, heatLayer(va, ma, HEAT_RAMP.A));
      g.globalCompositeOperation = 'screen'; drawHeat(g, heatLayer(vb, mb, HEAT_RAMP.B)); g.globalCompositeOperation = 'source-over'; g.globalAlpha = 1;
    } else {
      const [v, m] = heatData(who); drawHeat(g, heatLayer(v, m, HEAT_RAMP[who]));
    }
    if (who === 'both' || who === 'A' || who === 'B') {      // 覆盖范围：实线 80%、虚线 50% 停留时间（后端算的门槛）
      for (const n of who === 'both' ? ['A', 'B'] : [who]) {
        const cv = tv.stats.coverage?.[n]; if (!cv) continue;
        if (tv.c80) drawContour(g, tv.stats.heat_smooth[n], cv.p80, HEAT_RAMP[n][1], false);
        if (tv.c50) drawContour(g, tv.stats.heat_smooth[n], cv.p50, HEAT_RAMP[n][1], true);
      }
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
    if (!mine) { const [cx, cy] = px(x, y); g.setLineDash([2, 2]); g.beginPath(); g.arc(cx, cy, 4, 0, Math.PI * 2); g.lineWidth = 1.5; g.strokeStyle = '#9aa0aa'; g.stroke(); g.setLineDash([]); nOther++; }   // 没分给 A、B 的近端框（路人）：灰色虚线小圈
  }
  let shape = null;
  if (useAB && ab.A && ab.B) {                 // A、B 连线，中间标距离；站位类型由后端算好（ab.pair）
    const p = ab.pair;
    shape = p ? { kind: p[1], dist: p[2], dy: p[3], dx: p[4], ang: p[5], front: p[6] } : null;
    const [ax, ay] = px(ab.A[1], ab.A[2]), [bx, by] = px(ab.B[1], ab.B[2]);
    g.strokeStyle = '#ffffff'; g.globalAlpha = 0.9; g.lineWidth = 1.5;
    g.beginPath(); g.moveTo(ax, ay); g.lineTo(bx, by); g.stroke(); g.globalAlpha = 1;
    const label = `${Math.hypot(ab.A[1] - ab.B[1], ab.A[2] - ab.B[2]).toFixed(1)} 米`;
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
  const z = s.zones, n = s.near, pr = s.pair;
  return `
    <table>
      <tr><td>样本</td><td>${s.samples} 个采样时刻（每 ${s.dt} 秒一个，约 ${fmt.mmss(s.samples * s.dt, 0)}）</td></tr>
      <tr><td>近端正好 2 人</td><td>${s.two}/${s.samples}（${pct(s.two, s.samples)}）</td></tr>
      <tr><td>近端前 / 中 / 后场</td><td>${pct(z.front, n)} / ${pct(z.mid, n)} / ${pct(z.back, n)}</td></tr>
      <tr><td>近端左 / 右半边</td><td>${pct(z.left, n)} / ${pct(z.right, n)}</td></tr>
      ${pr?.n ? `
      <tr><td>两人站位</td><td>前后 ${pct(pr.fb, pr.n)} · 左右 ${pct(pr.lr, pr.n)} · 斜线 ${pct(pr.diag, pr.n)}（${pr.n} 个 A、B 都在的时刻）</td></tr>
      <tr><td>平均相距</td><td>${pr.dist_mean.toFixed(1)} 米</td></tr>
      <tr><td>前后站位时谁在前</td><td>A ${pct(pr.a_front, pr.fb)} · B ${pct(pr.fb - pr.a_front, pr.fb)}</td></tr>` : ''}
      ${s.coverage?.A?.p80 != null ? `
      <tr><td>覆盖范围（80% 时间）</td><td><i class="dotc" style="background:${NEAR_COLORS.A}"></i>A ${s.coverage.A.area80.toFixed(1)} 平方米 · <i class="dotc" style="background:${NEAR_COLORS.B}"></i>B ${s.coverage.B.area80.toFixed(1)} 平方米 · 两人重叠 ${s.coverage.overlap80.toFixed(1)} 平方米</td></tr>
      <tr><td>常驻区域（50% 时间）</td><td>A ${s.coverage.A.area50.toFixed(1)} 平方米 · B ${s.coverage.B.area50.toFixed(1)} 平方米</td></tr>` : ''}
      ${s.person ? ['A', 'B'].map(k => { const q = s.person[k]; return `
      <tr><td><i class="dotc" style="background:${NEAR_COLORS[k]}"></i>${k} 前 / 中 / 后</td><td>${pct(q.front, q.n)} / ${pct(q.mid, q.n)} / ${pct(q.back, q.n)}（${q.n} 个点）</td></tr>
      <tr><td><i class="dotc" style="background:${NEAR_COLORS[k]}"></i>${k} 左 / 右</td><td>${pct(q.left, q.n)} / ${pct(q.right, q.n)}</td></tr>`; }).join('') : ''}
    </table>
    <div class="dim small" style="margin-top:4px">两人站位按 A、B 连线和网的夹角分：≥ ${s.rules.pair_fb_deg}° 前后、≤ ${s.rules.pair_lr_deg}° 左右、中间算斜线。前中后场按近端半场三等分（每段约 2.23 米）；百分比的分母是近端的脚点数 ${n}（每个采样时刻每人算一个），只用模型检出，没有插值或人工标注。统计按已保存的分段算。覆盖范围在平滑后的热度上算（σ = ${s.smooth_sigma_cells} 格），平滑只影响显示和轮廓，其他数字按原始 0.25 米网格。</div>`;
}

function legendHtml() {
  const who = whoNow(), st = tv.stats;
  const grad = ([a, b]) => `<span class="bar" style="background:linear-gradient(90deg, rgba(${hexRgb(a)},.25), ${a}, ${b})"></span>`;
  const maxOf = k => (tv.smooth ? st.heat_smooth_max : st.heat_max)[k === 'A' || k === 'B' ? 'AB' : k];
  let ramp = '';
  if (tv.heat && st) {
    const rows = who === 'all' ? [['所有人', [RAMP[3], RAMP[11]], 'all']] : who === 'both' ? [['A', HEAT_RAMP.A, 'A'], ['B', HEAT_RAMP.B, 'B']]
      : who === 'overlap' ? [['共同', HEAT_RAMP.overlap, 'overlap']] : [[who, HEAT_RAMP[who], who]];
    ramp = rows.map(([name, r, k]) => `<div class="tv-ramp"><span class="dim small">${name}</span>${grad(r)}<span class="dim small">≥${maxOf(k).toFixed(1)} 秒/格</span></div>`).join('');
    const notes = [];
    if ((who === 'both' || who === 'A' || who === 'B') && (tv.c80 || tv.c50))
      notes.push([tv.c80 && '实线：80% 停留时间的范围', tv.c50 && '虚线：50%'].filter(Boolean).join('，'));
    if (who === 'both') notes.push('A、B 同一标尺');
    if (who === 'overlap') notes.push('两人都常到的区域，<b>不代表同时在那里</b>');
    if ((who === 'both' || who === 'overlap') && tv.filter !== 'game' && tv.filter !== 'cur') notes.push('<b>A、B 只在一局之内指同一个人</b>，建议选“当前这一局”');
    ramp += notes.length ? `<div class="dim small">${notes.join('；')}</div>` : '';
  }
  return `
    <div class="tv-legend">
      ${hasNearTracks() ? `<span><i style="background:${NEAR_COLORS.A}"></i>近端 A</span><span><i style="background:${NEAR_COLORS.B}"></i>近端 B</span>`
        : `<span><i style="background:${C.near}"></i>近端（我方）</span>`}
      <span><i style="background:${C.far}"></i>远端（对手）</span>
      ${tv.heat ? `<span class="dim">格子 ${st?.grid.cell ?? 0.25} 米</span>` : ''}
    </div>${ramp}`;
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

async function refreshHeat() {
  if (!tv.body || state.view !== 'heatmap' || !tv.data) return;
  try { if (!(await fetchStats())) return; }
  catch (err) { const el = tv.body?.querySelector('#tvStats'); if (el) el.innerHTML = `<div class="dim">统计失败：${err.message}</div>`; return; }
  if (!tv.body?.querySelector('#tvStats')) return;
  tv.bg = null;
  tv.body.querySelector('#tvLegend').innerHTML = legendHtml();
  tv.body.querySelector('#tvStats').innerHTML = statsHtml();
  layout();          // 图例高度可能变了，重新算球场大小
}

function hover(e) {
  const tip = tv.body.querySelector('#tvTip');
  if (!tv.heat || !tv.stats) { tip.style.display = 'none'; return; }
  const G = tv.stats.grid, dpr = window.devicePixelRatio || 1;
  const x = X0 + e.offsetX * dpr / tv.k, y = Y1 - e.offsetY * dpr / tv.k;
  const gx = Math.floor((x - G.x0) / G.cell), gy = Math.floor((y - G.y0) / G.cell);
  const ok = gx >= 0 && gx < G.nx && gy >= 0 && gy < G.ny, at = k => (ok ? tv.stats.heat[k][gy * G.nx + gx] : 0);
  const who = whoNow();
  const vals = who === 'all' ? `所有人 ${at('all').toFixed(1)} 秒` : who === 'overlap' ? `A ${at('A').toFixed(1)} 秒 · B ${at('B').toFixed(1)} 秒 · 共同 ${at('overlap').toFixed(1)} 秒`
    : (who === 'both' ? ['A', 'B'] : [who]).map(n => `${n} ${at(n).toFixed(1)} 秒`).join(' · ');
  tip.style.display = 'block';
  tip.style.left = `${e.offsetX + 12}px`; tip.style.top = `${e.offsetY + 8}px`;
  tip.textContent = `x ${x.toFixed(1)} 米，y ${y.toFixed(1)} 米（${half(y) === 'near' ? '近端' : '远端'}）· ${vals}`;
}

let ro = null;
export default {
  id: 'heatmap', label: '站位', title: '俯视站位和热度图',
  available: v => (!v.has.court ? '需要先在“标定”视图里标定场地' : !v.has.persons ? '需要人体检测：.\\run.bat process ' + v.id : true),
  async render(el, video) {
    tv.body = el;
    if (!tv.filter) tv.filter = video.has.near_tracks ? 'game' : 'rally';
    el.innerHTML = '<div class="dim">正在换算站位（第一次打开约 5–10 秒）…</div>';
    await Promise.all([ensureData(video.id), video.has.near_tracks ? loadNearTracks(video.id) : null]);
    if (state.view !== 'heatmap' || tv.body !== el) return;
    if (tv.error) { el.innerHTML = `<div class="placeholder">${tv.error}</div>`; return; }
    el.innerHTML = `
      <div class="tv-controls">
        <label><input type="checkbox" id="tvHeat" ${tv.heat ? 'checked' : ''}> 热度图</label>
        <label title="关掉显示原始 0.25 米网格"><input type="checkbox" id="tvSmooth" ${tv.smooth ? 'checked' : ''}> 平滑</label>
        ${hasNearTracks() ? `<label title="实线：这个人 80% 停留时间所在的范围"><input type="checkbox" id="tvC80" ${tv.c80 ? 'checked' : ''}> 覆盖范围</label>
        <label title="虚线：这个人 50% 停留时间所在的范围"><input type="checkbox" id="tvC50" ${tv.c50 ? 'checked' : ''}> 常驻区域</label>` : ''}
      </div>
      <div class="tv-controls">
        ${hasNearTracks() ? `<select id="tvWho">${Object.entries(WHO).map(([k, v]) => `<option value="${k}" ${k === tv.who ? 'selected' : ''}>${v}</option>`).join('')}</select>` : ''}
        <select id="tvFilter">${Object.entries(FILTERS).map(([k, v]) => `<option value="${k}" ${k === tv.filter ? 'selected' : ''}>${v}</option>`).join('')}</select>
      </div>
      <div id="tvLegend"></div>
      <div class="tv-wrap"><canvas id="tvCanvas"></canvas><div id="tvTip" class="tv-tip"></div></div>
      <div id="tvNow" class="small mono" style="margin:4px 0"></div>
      <div id="tvPair" class="small" style="margin:2px 0 4px"></div>
      <h4>站位统计（${FILTERS[tv.filter]}）</h4><div id="tvStats"></div>
      <div class="dim small" style="margin-top:8px">${hasNearTracks() ? '同一局里 A、B 指同一个人，换了一局（衣服变了）A、B 就是新的两个人；回合外不分 A、B。' : '还没区分是谁，按网的哪一侧分近端 / 远端。'}远端人小、容易被挡，位置误差比近端大，只作参考。</div>`;
    tv.canvas = el.querySelector('#tvCanvas');
    el.querySelector('#tvHeat').onchange = e => { tv.heat = e.target.checked; refreshHeat(); };
    for (const [id, key] of [['#tvC80', 'c80'], ['#tvC50', 'c50']]) {
      const box = el.querySelector(id);
      if (box) box.onchange = e => { tv[key] = e.target.checked; el.querySelector('#tvLegend').innerHTML = legendHtml(); layout(); };
    }
    el.querySelector('#tvSmooth').onchange = e => { tv.smooth = e.target.checked; el.querySelector('#tvLegend').innerHTML = legendHtml(); layout(); };
    const who = el.querySelector('#tvWho'); if (who) who.onchange = e => { tv.who = e.target.value; refreshHeat(); };
    el.querySelector('#tvFilter').onchange = e => { tv.filter = e.target.value; el.querySelector('h4').textContent = `站位统计（${FILTERS[tv.filter]}）`; refreshHeat(); };
    tv.canvas.addEventListener('mousemove', hover);
    tv.vid = video.id;
    tv.canvas.addEventListener('mouseleave', () => { el.querySelector('#tvTip').style.display = 'none'; });
    ro?.disconnect(); ro = new ResizeObserver(() => layout()); ro.observe(el);
    layout();
    await refreshHeat();
  },
  leave() { ro?.disconnect(); ro = null; tv.canvas = null; tv.bg = null; },
};

on('frame', t => drawFrame(t));
on('segments', () => { if (tv.filter !== 'all') refreshHeat(); });
on('cur', () => { if (tv.filter === 'cur' || tv.filter === 'game') refreshHeat(); });
on('nearTracks', () => refreshHeat());   // 分局或 A、B 修正后重新统计
