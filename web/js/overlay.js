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

function fit() {
  const dpr = window.devicePixelRatio || 1;
  canvas.style.left = video.offsetLeft + 'px'; canvas.style.top = video.offsetTop + 'px';
  canvas.style.width = video.clientWidth + 'px'; canvas.style.height = video.clientHeight + 'px';
  canvas.width = Math.round(video.clientWidth * dpr); canvas.height = Math.round(video.clientHeight * dpr);
}

export function redraw(t = state.time) {
  if (canvas.width !== Math.round(video.clientWidth * (window.devicePixelRatio || 1))) fit();
  const ctx = canvas.getContext('2d');
  const dpr = window.devicePixelRatio || 1;
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const scale = video.videoWidth ? video.clientWidth / video.videoWidth : 1;
  for (const l of layers) {
    if (state.layers[l.id] && loaded[l.id] === state.video?.id) {
      ctx.save(); l.draw(ctx, t, scale); ctx.restore();
    }
  }
  // 左上角：第几分 / 空闲
  const i = segs.indexAt(t);
  const n = segs.active().length;
  badge.textContent = !segs.list.length ? '' : i >= 0 ? `第 ${segs.number(segs.list[i])} 分 / 共 ${n} 分` : '空闲';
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
  box.querySelectorAll('label').forEach(x => x.remove());
  for (const l of layers) {
    const ok = state.video ? l.available(state.video) : false;
    const lab = document.createElement('label');
    lab.className = ok === true ? '' : 'na';
    lab.title = ok === true ? '' : ok;
    lab.innerHTML = `<input type="checkbox" ${state.layers[l.id] ? 'checked' : ''} ${ok === true ? '' : 'disabled'}> ${l.label}`;
    lab.querySelector('input').onchange = e => setLayer(l.id, e.target.checked);
    box.appendChild(lab);
  }
}

export async function onVideoChanged() {
  for (const k of Object.keys(loaded)) delete loaded[k];
  renderToggles();
  for (const l of layers) if (state.layers[l.id] && l.available(state.video) === true) await setLayer(l.id, true);
  redraw();
}

on('frame', t => redraw(t));
on('segments', () => redraw());
window.addEventListener('resize', () => { fit(); redraw(); });
video.addEventListener('loadedmetadata', () => { fit(); redraw(); });

// ---------- 图层：主场选区 ----------
let roi = null;
registerLayer({
  id: 'roi', label: '主场选区',
  available: v => v.has.roi || `缺少 configs/${v.id}_roi.json`,
  async load(id) { roi = await api.roi(id); },
  draw(ctx, _t, s) {
    if (!roi) return;
    ctx.strokeStyle = COLORS.roi; ctx.lineWidth = 2; ctx.setLineDash([8, 5]);
    ctx.beginPath();
    roi.polygon_px.forEach(([x, y], i) => (i ? ctx.lineTo(x * s, y * s) : ctx.moveTo(x * s, y * s)));
    ctx.closePath(); ctx.stroke();
  },
});
