// 画面叠加层：canvas 贴在视频实际显示区域上，坐标按原片像素换算。
// 每个图层：{ id, label, available(video) -> true | '缺少数据的原因', load(videoId), draw(ctx, t, scale) }
import { state, on, toast } from './state.js';
import { segs } from './segments.js';
import { video } from './player.js';
import { api } from './api.js';
import { COLORS } from './colors.js';

const canvas = document.getElementById('overlay');
const badge = document.getElementById('badge');
const layers = [];
const loaded = {};   // {layerId: videoId} 已加载的数据属于哪个视频

export function registerLayer(layer) { layers.push(layer); }

let geom = '';   // 上次对齐时视频的位置和大小
function fit() {
  const dpr = window.devicePixelRatio || 1;
  canvas.style.left = video.offsetLeft + 'px'; canvas.style.top = video.offsetTop + 'px';
  canvas.style.width = video.clientWidth + 'px'; canvas.style.height = video.clientHeight + 'px';
  canvas.width = Math.round(video.clientWidth * dpr); canvas.height = Math.round(video.clientHeight * dpr);
  geom = `${video.offsetLeft},${video.offsetTop},${video.clientWidth},${video.clientHeight},${dpr}`;
}

export function redraw(t = state.time) {
  // 只要视频的位置或大小变了（不只是宽度），就重新对齐。以前只比宽度：布局变化让视频平移时画布没跟着动，
  // 叠加层整体偏移，编辑选区时存下的坐标也跟着偏了。
  const now = `${video.offsetLeft},${video.offsetTop},${video.clientWidth},${video.clientHeight},${window.devicePixelRatio || 1}`;
  if (now !== geom) fit();
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const scale = video.videoWidth ? video.clientWidth / video.videoWidth : 1;
  for (const l of layers) {
    if ((l.viewDraw ? l.viewDraw() : state.layers[l.id] && loaded[l.id] === state.video?.id) && (!l.drawInView || l.drawInView())) {
      ctx.save(); l.draw(ctx, t, scale); ctx.restore();
    }
  }
  // 左上角：第几分 / 空闲
  const i = segs.indexAt(t);
  const n = segs.active().length;
  badge.textContent = !segs.list.length ? '' : i >= 0 ? `第 ${segs.number(segs.list[i])} 分 / 共 ${n} 分` : '空闲';
}

/** 数据变了（比如保存了场地标定）后重新加载某个图层的数据 */
export async function reloadLayer(id) {
  delete loaded[id];
  if (state.layers[id]) await setLayer(id, true);
}

export async function setLayer(id, on_) {
  state.layers[id] = on_;
  const l = layers.find(x => x.id === id);
  if (on_ && l && loaded[id] !== state.video.id) {
    try { await l.load(state.video.id); loaded[id] = state.video.id; }
    catch (err) { state.layers[id] = false; toast(`${l.label}：${err.message}`); renderToggles(); }
  }
  redraw();
}

export function renderToggles() {
  const box = document.getElementById('layerToggles');
  box.querySelectorAll('label, button').forEach(x => x.remove());
  for (const l of layers) {
    if (l.viewDraw || (l.drawInView && !l.drawInView())) continue;
    const ok = state.video ? l.available(state.video) : false;
    const lab = document.createElement('label');
    lab.className = ok === true ? '' : 'na';
    lab.title = ok === true ? '' : ok;
    lab.innerHTML = `<input type="checkbox" ${state.layers[l.id] ? 'checked' : ''} ${ok === true ? '' : 'disabled'}> ${l.label}`;
    lab.querySelector('input').onchange = e => setLayer(l.id, e.target.checked);
    box.appendChild(lab);
    if (l.id === 'roi' && ok === true) {
      const b = document.createElement('button');
      b.textContent = '编辑'; b.title = '手动调整主场选区的顶点';
      b.onclick = () => startRoiEdit();
      box.appendChild(b);
    }
  }
}

export async function onVideoChanged() {
  if (edit.on) stopRoiEdit();
  for (const k of Object.keys(loaded)) delete loaded[k];
  renderToggles();
  for (const l of layers) if (state.layers[l.id] && l.available(state.video) === true) await setLayer(l.id, true);
  redraw();
}

on('frame', t => redraw(t));
on('segments', () => redraw());
window.addEventListener('resize', () => { fit(); redraw(); });
// 布局变化（侧栏、面板内容、滚动条）不会触发 window resize，用 ResizeObserver 盯住视频区域
new ResizeObserver(() => redraw()).observe(document.getElementById('vwrap'));
new ResizeObserver(() => redraw()).observe(video);
video.addEventListener('loadedmetadata', () => { fit(); redraw(); });

// ---------- 图层：主场选区（可手动编辑） ----------
let roi = null;
let court = null;   // 场地标定（有的话选区按场地自动生成）
let roiVid = null;

/** 确保某个视频的选区 / 场地标定数据已加载（其他图层也会用，比如脚点按是否在主场内上色） */
export async function ensureRoiData(id, force = false) {
  if (!force && roiVid === id) return;
  roi = await api.roi(id).catch(() => null);
  court = await fetch(`/api/${id}/court`).then(r => r.json()).catch(() => null);
  roiVid = id;
}
/** t 时刻的主场选区（多边形顶点，原图像素）；摄像机在动或没有选区时返回 null */
export function roiPolygonAt(t) {
  const seg = roiSegAt(t);
  return seg && !seg.moving ? seg.pts : null;
}
const edit = { on: false, pts: null, drag: -1, hover: -1 };
const HANDLE = 7;   // 顶点手柄半径（屏幕像素）

/** t 时刻属于哪个机位段：{from_s, to_s, index, count, pts}；摄像机在动返回 {moving: true}。
 *  摄像机被碰动过的视频（outputs/<编号>/camera.json 有多段）每段有自己的选区：
 *  第一段用 polygon_px，后面的段用 camera_rois 里 from_s 对应的那项（还没有就先沿用前一段的，并标“待画”）。 */
function roiSegAt(t) {
  if (!roi) return null;
  if (court?.segments?.length) {   // 有场地标定：选区由场地模型自动生成
    if ((court.camera?.unstable || []).some(([a, b]) => t >= a && t < b)) return { moving: true };
    let s = court.segments[0];
    for (const x of court.segments) if (t >= x.from_s - 0.01) s = x;
    const n = court.camera?.segments?.length || 1;
    return { from_s: s.from_s, to_s: Infinity, index: court.segments.indexOf(s), count: n, pts: s.roi, own: true, auto: true };
  }
  const cam = roi.camera?.segments?.length ? roi.camera.segments : [{ from_s: 0, to_s: Infinity }];
  if ((roi.camera?.unstable || []).some(([a, b]) => t >= a && t < b)) return { moving: true };
  let k = 0;
  cam.forEach((sg, i) => { if (t >= sg.from_s) k = i; });
  const from = k === 0 ? 0 : cam[k].from_s;
  let pts = roi.polygon_px, own = k === 0;
  for (const r of (roi.camera_rois || []).slice().sort((a, b) => a.from_s - b.from_s)) {
    if (r.from_s <= from + 0.01) { pts = r.polygon_px; own = own || Math.abs(r.from_s - from) < 0.01; }
  }
  return { from_s: from, to_s: cam[k].to_s, index: k, count: cam.length, pts, own };
}
const fmtS = s => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;

registerLayer({
  id: 'roi', label: '主场选区',
  available: v => v.has.roi || `缺少 configs/${v.id}_roi.json`,
  async load(id) { await ensureRoiData(id, true); },
  draw(ctx, t, s) {
    const seg = edit.on ? null : roiSegAt(t);
    if (seg?.moving) {   // 摄像机在动：不画选区，这段时间也不参与统计
      ctx.fillStyle = 'rgba(0,0,0,.6)'; ctx.fillRect(8, canvas.clientHeight - 34, 330, 26);
      ctx.fillStyle = COLORS.roi; ctx.font = '14px sans-serif'; ctx.fillText('摄像机在移动，这段时间不统计', 16, canvas.clientHeight - 16);
      return;
    }
    const pts = edit.on ? edit.pts : seg?.pts;
    if (!pts) return;
    if (seg && seg.count > 1) {   // 多个机位段时，左下角标明当前是哪一段
      ctx.fillStyle = 'rgba(0,0,0,.6)'; ctx.fillRect(8, canvas.clientHeight - 34, 360, 26);
      ctx.fillStyle = COLORS.roi; ctx.font = '14px sans-serif';
      ctx.fillText(`机位 ${seg.index + 1}/${seg.count}（${fmtS(seg.from_s)}–${Number.isFinite(seg.to_s) ? fmtS(seg.to_s) : '结束'}）${seg.own ? '' : ' · 还没画，沿用上一段'}`, 16, canvas.clientHeight - 16);
    }
    ctx.beginPath();
    pts.forEach(([x, y], i) => (i ? ctx.lineTo(x * s, y * s) : ctx.moveTo(x * s, y * s)));
    ctx.closePath();
    if (edit.on) { ctx.fillStyle = 'rgba(242,204,96,0.12)'; ctx.fill(); }
    ctx.strokeStyle = COLORS.roi; ctx.lineWidth = 2; ctx.setLineDash(edit.on ? [] : [8, 5]); ctx.stroke();
    if (!edit.on) return;
    ctx.setLineDash([]);
    pts.forEach(([x, y], i) => {
      ctx.beginPath(); ctx.arc(x * s, y * s, HANDLE, 0, Math.PI * 2);
      ctx.fillStyle = i === edit.drag || i === edit.hover ? '#ffffff' : COLORS.roi; ctx.fill();
      ctx.strokeStyle = '#000'; ctx.lineWidth = 1.5; ctx.stroke();
    });
  },
});

const editBar = document.createElement('div');
editBar.id = 'roiEditBar';
editBar.innerHTML = `<b>编辑主场选区</b>　拖动顶点移动 · 双击边线加点 · 右键顶点删除
  <button id="roiSave">保存</button><button id="roiCancel">取消</button>`;
document.getElementById('vwrap').appendChild(editBar);

function scaleNow() { return video.videoWidth ? video.clientWidth / video.videoWidth : 1; }
function toVideo(e) { const s = scaleNow(); return [e.offsetX / s, e.offsetY / s]; }
function hit(e) {
  const s = scaleNow();
  return edit.pts.findIndex(([x, y]) => Math.hypot(x * s - e.offsetX, y * s - e.offsetY) <= HANDLE + 3);
}
function clamp([x, y]) { return [Math.min(Math.max(x, 0), video.videoWidth), Math.min(Math.max(y, 0), video.videoHeight)]; }

export async function startRoiEdit() {
  if (!state.video?.has.roi) { toast('这个视频还没有主场选区文件'); return; }
  if (!state.layers.roi) { await setLayer('roi', true); renderToggles(); }
  video.pause();
  const seg = roiSegAt(state.time);
  if (seg?.moving) { toast('这里摄像机在移动，换到画面稳定的时刻再编辑'); return; }
  if (seg?.auto) { toast('这段已经做过场地标定，选区按场地自动生成；要改请在“标定”视图里调整交点'); return; }
  edit.on = true; edit.from = seg.from_s; edit.pts = seg.pts.map(p => [...p]); edit.drag = edit.hover = -1;
  editBar.querySelector('b').textContent = seg.count > 1
    ? `编辑主场选区 · 机位 ${seg.index + 1}/${seg.count}（${fmtS(seg.from_s)}–${Number.isFinite(seg.to_s) ? fmtS(seg.to_s) : '结束'}）`
    : '编辑主场选区';
  canvas.style.pointerEvents = 'auto'; canvas.style.cursor = 'crosshair';
  document.body.classList.add('roi-editing');
  redraw();
}
function stopRoiEdit() {
  edit.on = false; edit.pts = null; canvas.style.pointerEvents = 'none'; canvas.style.cursor = '';
  document.body.classList.remove('roi-editing'); redraw();
}
export function roiEditing() { return edit.on; }

canvas.addEventListener('mousedown', e => {
  if (!edit.on || e.button !== 0) return;
  edit.drag = hit(e); e.preventDefault();
});
canvas.addEventListener('mousemove', e => {
  if (!edit.on) return;
  if (edit.drag >= 0) { edit.pts[edit.drag] = clamp(toVideo(e)).map(v => +v.toFixed(1)); }
  else { const h = hit(e); if (h !== edit.hover) { edit.hover = h; canvas.style.cursor = h >= 0 ? 'grab' : 'crosshair'; } }
  redraw();
});
window.addEventListener('mouseup', () => { edit.drag = -1; });
canvas.addEventListener('dblclick', e => {
  if (!edit.on) return;
  const [px, py] = toVideo(e);
  let best = -1, bestD = Infinity;   // 找离点击位置最近的边，在那条边上插入新顶点
  edit.pts.forEach(([x1, y1], i) => {
    const [x2, y2] = edit.pts[(i + 1) % edit.pts.length];
    const len2 = (x2 - x1) ** 2 + (y2 - y1) ** 2 || 1;
    const u = Math.max(0, Math.min(1, ((px - x1) * (x2 - x1) + (py - y1) * (y2 - y1)) / len2));
    const d = Math.hypot(px - (x1 + u * (x2 - x1)), py - (y1 + u * (y2 - y1)));
    if (d < bestD) { bestD = d; best = i; }
  });
  edit.pts.splice(best + 1, 0, clamp([px, py]).map(v => +v.toFixed(1)));
  redraw();
});
canvas.addEventListener('contextmenu', e => {
  if (!edit.on) return;
  e.preventDefault();
  const h = hit(e);
  if (h < 0) return;
  if (edit.pts.length <= 3) { toast('至少要保留 3 个顶点'); return; }
  edit.pts.splice(h, 1); edit.hover = -1; redraw();
});
editBar.querySelector('#roiCancel').onclick = () => { stopRoiEdit(); toast('已取消，选区没有改动'); };
editBar.querySelector('#roiSave').onclick = async () => {
  try {
    const r = await api.saveRoi(state.video.id, {
      polygon_px: edit.pts, image_size: [video.videoWidth, video.videoHeight], edited: new Date().toISOString(),
      from_s: edit.from || 0,
    });
    roi = await api.roi(state.video.id);   // 重新读一遍，拿到各机位段的最新选区
    stopRoiEdit();
    toast(`选区已保存到 ${r.saved}。切割结果还是按旧选区算的，要更新请运行 .\\run.bat segment ${state.video.id}`);
  } catch (err) { toast(`保存失败：${err.message}`); }
};
