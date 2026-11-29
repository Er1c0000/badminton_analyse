// 场地标定视图：在右侧俯视场地图上点一个交点，再在视频上点它的位置；点够 4 个就把整个场地模型画回画面。
// 所有场地线都和画面对上，才说明标定准。保存后主场选区改为由场地模型外扩一圈自动生成。
import { state, toast } from '../state.js';
import { video } from '../player.js';
import { registerLayer, redraw, setLayer, renderToggles, reloadLayer } from '../overlay.js';

const canvas = document.getElementById('overlay');
const cal = { active: false, data: null, pts: {}, sel: null, fit: null, from: 0, drag: null, body: null };
const COURT_COLOR = '#39d0ff', PICK_COLOR = '#ff7bd5';
const fmtS = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

async function loadCourt(id) { cal.data = await fetch(`/api/${id}/court`).then(r => r.json()); cal.vid = id; }
function camSegAt(t) {
  const segs = cal.data?.camera?.segments?.length ? cal.data.camera.segments : [{ from_s: 0, to_s: Infinity }];
  if ((cal.data?.camera?.unstable || []).some(([a, b]) => t >= a && t < b)) return null;
  let k = 0; segs.forEach((s, i) => { if (t >= s.from_s) k = i; });
  return { from_s: k === 0 ? 0 : segs[k].from_s, to_s: segs[k].to_s, index: k, count: segs.length };
}
function savedAt(t) {
  let best = null;
  for (const s of cal.data?.segments || []) if (t >= s.from_s - 0.01 || !best) best = (t >= s.from_s - 0.01 ? s : best);
  return best;
}

function drawLines(ctx, lines, s, color, dash) {
  ctx.strokeStyle = color; ctx.lineWidth = 1.6; ctx.setLineDash(dash);
  for (const pts of Object.values(lines)) {
    ctx.beginPath(); pts.forEach(([x, y], i) => (i ? ctx.lineTo(x * s, y * s) : ctx.moveTo(x * s, y * s))); ctx.stroke();
  }
  ctx.setLineDash([]);
}

registerLayer({
  id: 'court', label: '场地线',
  available: () => true,
  async load(id) { await loadCourt(id); },
  draw(ctx, t, s) {
    if (cal.active) {
      if (cal.fit) drawLines(ctx, cal.fit.lines, s, COURT_COLOR, []);
      for (const [k, [x, y]] of Object.entries(cal.pts)) {
        ctx.strokeStyle = k === cal.sel ? '#fff' : PICK_COLOR; ctx.lineWidth = 2;
        ctx.beginPath(); ctx.moveTo(x * s - 9, y * s); ctx.lineTo(x * s + 9, y * s); ctx.moveTo(x * s, y * s - 9); ctx.lineTo(x * s, y * s + 9); ctx.stroke();
        const e = cal.fit?.error_px?.[k];
        ctx.fillStyle = PICK_COLOR; ctx.font = '12px sans-serif';
        ctx.fillText(e != null ? `${e.toFixed(1)}px` : '', x * s + 6, y * s - 6);
      }
      return;
    }
    const seg = savedAt(t);
    if (seg) drawLines(ctx, seg.lines, s, COURT_COLOR, [6, 4]);
  },
});

// ---------- 视频上的点击：放点 / 拖动已放的点 ----------
function videoXY(e) { const s = video.clientWidth / video.videoWidth; return [+(e.offsetX / s).toFixed(1), +(e.offsetY / s).toFixed(1)]; }
function hitPoint(e) {
  const s = video.clientWidth / video.videoWidth;
  return Object.keys(cal.pts).find(k => Math.hypot(cal.pts[k][0] * s - e.offsetX, cal.pts[k][1] * s - e.offsetY) < 10) || null;
}
canvas.addEventListener('mousedown', e => {
  if (!cal.active || e.button !== 0) return;
  const k = hitPoint(e);
  if (k) { cal.drag = k; cal.sel = k; renderPanel(); e.preventDefault(); return; }
  if (!cal.sel) { toast('先在右边的场地图上点选一个交点'); return; }
  cal.pts[cal.sel] = videoXY(e);
  cal.sel = nextUnplaced(); refit(); renderPanel();
});
canvas.addEventListener('mousemove', e => {
  if (!cal.active || !cal.drag) return;
  cal.pts[cal.drag] = videoXY(e); redraw();
});
window.addEventListener('mouseup', () => { if (cal.drag) { cal.drag = null; refit(); renderPanel(); } });

function nextUnplaced() { return null; }   // 放完一个点后不自动跳到下一个，避免误点

let fitTimer = null;
function refit() {
  clearTimeout(fitTimer);
  if (Object.keys(cal.pts).length < 4) { cal.fit = null; redraw(); renderPanel(); return; }
  fitTimer = setTimeout(async () => {
    const r = await fetch(`/api/${state.video.id}/court`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ from_s: cal.from, points: cal.pts, dry_run: true }) });
    const j = await r.json();
    cal.fit = j.error ? null : j;
    if (j.error) toast(j.error);
    redraw(); renderPanel();
  }, 120);
}

// ---------- 右侧面板 ----------
const SVG_W = 170, PAD = 14, SC = (SVG_W - 2 * PAD) / 6.10, SVG_H = 13.40 * SC + 2 * PAD;
const sx = x => PAD + x * SC, sy = y => SVG_H - PAD - y * SC;   // 近端（y=0）在下面，和画面一致
function courtSvg() {
  const lines = [[0, 0, 0, 13.4], [6.1, 0, 6.1, 13.4], [0.46, 0, 0.46, 13.4], [5.64, 0, 5.64, 13.4], [0, 0, 6.1, 0], [0, 13.4, 6.1, 13.4],
    [0, 0.76, 6.1, 0.76], [0, 12.64, 6.1, 12.64], [0, 4.72, 6.1, 4.72], [0, 8.68, 6.1, 8.68], [3.05, 0, 3.05, 4.72], [3.05, 8.68, 3.05, 13.4]];
  let s = `<svg width="${SVG_W}" height="${SVG_H}" style="background:#1d5a45;border-radius:4px">`;
  s += lines.map(([a, b, c, d]) => `<line x1="${sx(a)}" y1="${sy(b)}" x2="${sx(c)}" y2="${sy(d)}" stroke="#ddd" stroke-width="1"/>`).join('');
  s += `<line x1="${sx(-0.2)}" y1="${sy(6.7)}" x2="${sx(6.3)}" y2="${sy(6.7)}" stroke="#ffcf4d" stroke-width="2" stroke-dasharray="3 2"/>`;
  s += `<text x="${sx(3.05)}" y="${SVG_H - 2}" fill="#bbb" font-size="10" text-anchor="middle">近端（靠摄像机）</text>`;
  for (const [k, v] of Object.entries(cal.data.keypoints)) {
    const placed = k in cal.pts, sel = k === cal.sel;
    s += `<circle data-k="${k}" cx="${sx(v.m[0])}" cy="${sy(v.m[1])}" r="${sel ? 7 : 5}" fill="${placed ? PICK_COLOR : '#0000'}"
      stroke="${sel ? '#fff' : placed ? PICK_COLOR : '#ffffffaa'}" stroke-width="${sel ? 2.5 : 1.5}" style="cursor:pointer"><title>${v.label}</title></circle>`;
  }
  return s + '</svg>';
}

function renderPanel() {
  const el = cal.body; if (!el || !cal.data) return;
  const n = Object.keys(cal.pts).length, f = cal.fit;
  const seg = camSegAt(state.time);
  const segTxt = seg && seg.count > 1 ? `机位 ${seg.index + 1}/${seg.count}（${fmtS(seg.from_s)}–${Number.isFinite(seg.to_s) ? fmtS(seg.to_s) : '结束'}）` : '';
  // 4 个点总能精确拟合（误差恒为 0），看不出准不准；第 5 个点起误差才有意义
  const quality = !f ? '' : n <= 4 ? '（4 个点时误差总是 0，看不出准不准：再点 1–2 个，或者看蓝线是否和白线重合）'
    : f.max_error_px <= 4 ? '✅ 很准' : f.max_error_px <= 8 ? '⚠️ 还行，检查一下误差大的点' : '❌ 有点没点准，或者点错了交点';
  el.innerHTML = `
    <div class="small dim" style="margin-bottom:6px">${segTxt}${segTxt ? ' · ' : ''}先暂停在人少、场线清楚的画面</div>
    <div style="display:flex;gap:10px">
      <div id="calSvg">${courtSvg()}</div>
      <div class="small" style="flex:1">
        <p><b>1.</b> 在左图点一个交点（粉框 = 已放）</p>
        <p><b>2.</b> 在视频上点它的位置；放错了直接拖</p>
        <p><b>3.</b> 至少 4 个，<b>近端远端都要有</b>，6 个以上更稳</p>
        <p>当前选中：<b>${cal.sel ? cal.data.keypoints[cal.sel].label : '—'}</b></p>
        <p>已放 <b>${n}</b> 个点${f ? `；误差 平均 ${f.mean_error_px}px，最大 ${f.max_error_px}px ${quality}` : n >= 4 ? '；计算中…' : ''}</p>
        <p>${f ? '蓝线是按标定画回来的整个场地：<b>每条线都和画面上的白线重合</b>才算准。' : ''}</p>
        <button id="calSave" ${f ? '' : 'disabled'}>保存标定</button>
        <button id="calDel" ${cal.sel && cal.sel in cal.pts ? '' : 'disabled'}>删掉选中的点</button>
        <button id="calClear">清空</button>
      </div>
    </div>`;
  el.querySelectorAll('#calSvg circle').forEach(c => c.onclick = () => { cal.sel = c.dataset.k; renderPanel(); redraw(); });
  el.querySelector('#calDel').onclick = () => { delete cal.pts[cal.sel]; refit(); renderPanel(); };
  el.querySelector('#calClear').onclick = () => { cal.pts = {}; cal.fit = null; cal.sel = null; renderPanel(); redraw(); };
  el.querySelector('#calSave').onclick = save;
}

async function save() {
  const r = await fetch(`/api/${state.video.id}/court`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ from_s: cal.from, points: cal.pts, edited: new Date().toISOString() }) });
  const j = await r.json();
  if (j.error) { toast(`保存失败：${j.error}`); return; }
  await loadCourt(state.video.id);
  await reloadLayer('roi');
  toast(`标定已保存到 ${j.saved}。主场选区改为按场地自动生成，重新运行 segment 后切割生效`);
  renderPanel();
}

async function enter(el) {
  cal.body = el; cal.active = true;
  video.pause();
  if (!state.layers.court) { await setLayer('court', true); renderToggles(); }
  if (!cal.data || cal.vid !== state.video.id) { await loadCourt(state.video.id); cal.vid = state.video.id; }
  const seg = camSegAt(state.time);
  if (!seg) { el.innerHTML = '<div class="placeholder">这里摄像机在移动，换到画面稳定的时刻再标定</div>'; cal.active = false; return; }
  cal.from = seg.from_s;
  const saved = (cal.data.segments || []).find(s => Math.abs(s.from_s - cal.from) < 0.01);
  cal.pts = saved ? { ...saved.points } : {}; cal.sel = null;
  canvas.style.pointerEvents = 'auto'; canvas.style.cursor = 'crosshair';
  refit(); renderPanel(); redraw();
}

export default {
  id: 'calibrate', label: '标定', title: '场地标定',
  available: () => true,
  render(el) { enter(el); },
  leave() { cal.active = false; cal.drag = null; canvas.style.pointerEvents = 'none'; canvas.style.cursor = ''; redraw(); },
};
