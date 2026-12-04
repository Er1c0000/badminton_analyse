// 画面叠加图层：人框和脚点、球的位置和尾迹。用来看清“为什么这一段被切成 / 没切成一分”。
import { registerLayer, ensureRoiData, roiPolygonAt, redraw } from './overlay.js';
import { state, on } from './state.js';
import { loadNearTracks, hasNearTracks, nearAt, NEAR_COLORS } from './neartracks.js';

const data = { persons: null, shuttle: null };

// 点在多边形内（射线法），坐标都是原图像素
function inside(poly, x, y) {
  let c = false;
  for (let i = 0, j = poly.length - 1; i < poly.length; j = i++) {
    const [xi, yi] = poly[i], [xj, yj] = poly[j];
    if ((yi > y) !== (yj > y) && x < (xj - xi) * (y - yi) / (yj - yi) + xi) c = !c;
  }
  return c;
}
// 有序数组里离 t 最近的下标
function nearest(arr, t) {
  let lo = 0, hi = arr.length - 1;
  while (lo < hi) { const mid = (lo + hi) >> 1; if (arr[mid] < t) lo = mid + 1; else hi = mid; }
  return lo > 0 && Math.abs(arr[lo - 1] - t) < Math.abs(arr[lo] - t) ? lo - 1 : lo;
}

// ---------- 人框和脚点 ----------
registerLayer({
  id: 'persons', label: '人框',
  available: v => v.has.persons || `还没有人体检测，先运行 .\\run.bat process ${v.id}`,
  async load(id) {
    data.persons = await fetch(`/api/${id}/frames/persons`).then(r => r.json());
    await ensureRoiData(id);
  },
  draw(ctx, t, s) {
    const P = data.persons; if (!P?.t?.length) return;
    const k = nearest(P.t, t);
    if (Math.abs(P.t[k] - t) > 0.12) return;          // 检测是每秒 10 帧采样，离得太远就不画
    const poly = roiPolygonAt(t);
    let nIn = 0;
    for (const [x1, y1, x2, y2, conf, fx, fy, far] of P.p[k]) {
      const isIn = poly ? inside(poly, fx, fy) : false;
      if (isIn) nIn++;
      ctx.strokeStyle = isIn ? 'rgba(80,230,120,.9)' : 'rgba(200,200,200,.45)';
      ctx.lineWidth = isIn ? 1.6 : 1; ctx.setLineDash(far ? [4, 3] : []);
      ctx.strokeRect(x1 * s, y1 * s, (x2 - x1) * s, (y2 - y1) * s);
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.arc(fx * s, fy * s, isIn ? 4 : 3, 0, Math.PI * 2);
      ctx.fillStyle = isIn ? '#50e678' : '#9aa0aa'; ctx.fill();
    }
    // 右上角：主场内几个人（正常应该是 4）
    ctx.fillStyle = 'rgba(0,0,0,.6)'; ctx.fillRect(ctx.canvas.clientWidth - 128, 8, 120, 24);
    ctx.fillStyle = nIn === 4 ? '#50e678' : '#f0b429'; ctx.font = '13px sans-serif';
    ctx.fillText(poly ? `主场内 ${nIn} 人` : '没有选区', ctx.canvas.clientWidth - 120, 25);
  },
});

// ---------- 球 ----------
const TRAIL = 12;   // 尾迹：最近 12 帧（约 0.4 秒）
registerLayer({
  id: 'shuttle', label: '球',
  drawInView: () => state.view !== 'shuttle',
  available: v => v.has.shuttle || `还没有球追踪，先运行 .\\run.bat process ${v.id}`,
  async load(id) { data.shuttle = await fetch(`/api/${id}/frames/shuttle`).then(r => r.json()); },
  draw(ctx, t, s) {
    const S = data.shuttle; if (!S?.x?.length) return;
    const i = Math.round((t - S.t0) * S.fps);
    if (i < 0 || i >= S.x.length) return;
    for (let j = Math.max(0, i - TRAIL); j < i; j++) {          // 尾迹：越早越淡
      if (S.s[j] === 'm' || S.x[j] == null) continue;
      ctx.globalAlpha = 0.25 + 0.6 * (j - (i - TRAIL)) / TRAIL;
      ctx.fillStyle = '#ffd84d';
      ctx.beginPath(); ctx.arc(S.x[j] * s, S.y[j] * s, 2.5, 0, Math.PI * 2); ctx.fill();
    }
    ctx.globalAlpha = 1;
    if (S.s[i] === 'm' || S.x[i] == null) return;
    ctx.strokeStyle = '#ffd84d'; ctx.lineWidth = 2;
    ctx.beginPath(); ctx.arc(S.x[i] * s, S.y[i] * s, 7, 0, Math.PI * 2);
    if (S.s[i] === 'd') { ctx.stroke(); } else { ctx.setLineDash([3, 3]); ctx.stroke(); ctx.setLineDash([]); }   // 虚线圈 = 插值补出来的点
  },
});

// ---------- 近端两人 A、B ----------
registerLayer({
  id: 'near', label: '近端 A/B',
  available: v => v.has.near_tracks || `还没有近端身份数据，先运行 .\\run.bat identity ${v.id}`,
  async load(id) { await loadNearTracks(id); },
  draw(ctx, t, s) {
    if (!hasNearTracks()) return;
    const now = nearAt(t); if (!now) return;
    for (const n of ['A', 'B']) {
      const p = now[n]; if (!p) continue;
      const [, , , occ, , x1, y1, x2, y2] = p;
      ctx.strokeStyle = NEAR_COLORS[n]; ctx.lineWidth = 2.5; ctx.setLineDash(occ ? [5, 3] : []);
      ctx.strokeRect(x1 * s, y1 * s, (x2 - x1) * s, (y2 - y1) * s); ctx.setLineDash([]);
      ctx.fillStyle = NEAR_COLORS[n]; ctx.fillRect(x1 * s, y1 * s - 18, 20, 18);
      ctx.fillStyle = '#fff'; ctx.font = 'bold 13px sans-serif'; ctx.fillText(n, x1 * s + 5, y1 * s - 4);
    }
  },
});
on('nearTracks', () => redraw());   // 修正了分局或对调了 A、B
