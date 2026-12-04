import { state, on, fmt } from '../state.js';
import { segs } from '../segments.js';
import { player, video } from '../player.js';
import { registerLayer, redraw } from '../overlay.js';

const T = { body: null, data: null, key: null, request: 0, mode: 'recent', source: 'auto', rallyKey: null, loading: false, error: null };
const current = () => { const s = segs.list[segs.cur]; return s && !s.deleted ? s : null; };
const valid = p => p && p.source !== 'missing' && Number.isFinite(p.x) && Number.isFinite(p.y);
function lowerBound(points, t) {
  let lo = 0, hi = points.length;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].t < t) lo = mid + 1;
    else hi = mid;
  }
  return lo;
}
function nearest(points, t) {
  const i = lowerBound(points, t);
  if (i === points.length) return points[i - 1];
  if (i > 0 && t - points[i - 1].t < points[i].t - t) return points[i - 1];
  return points[i];
}
function updateStatus() {
  const el = T.body?.querySelector('.trajectory-current');
  if (!el || !T.data?.points?.length) return;
  if (state.time < T.data.start_s || state.time >= T.data.end_s) {
    el.textContent = '当前播放位置在所选回合之外。'; return;
  }
  const p = nearest(T.data.points, state.time);
  const confirmed = T.data.mode === 'confirmed';
  const label = { detected: confirmed ? '候选球点' : '模型检出', interpolated: '插值补点', missing: confirmed ? '证据不足，留白' : '缺失' }[p.source] || '未知';
  el.textContent = `当前帧 ${p.frame} · ${fmt.mmss(p.t, 2)} · ${label}${p.jump ? ' · 跳变' : ''}`;
}
function refresh() {
  if (!T.body || state.view !== 'shuttle') return;
  if (!state.video?.has.shuttle) { T.body.textContent = '这段录像还没有整片追球结果。'; return; }
  const s = current();
  if (!s) { T.body.innerHTML = '<div class="dim">没有选中的一分。点左侧列表，或者播放到某一分里。</div>'; return; }
  if (T.loading) { T.body.textContent = '正在加载球轨迹…'; return; }
  if (T.error) { T.body.textContent = `球轨迹加载失败：${T.error}`; return; }
  const d = T.data;
  const sum = d.summary;
  const confirmed = d.mode === 'confirmed';
  const detected = confirmed ? '候选球点' : '模型检出';
  const missing = confirmed ? '证据不足（留白）' : '缺失';
  T.body.innerHTML = `<h4>第 ${segs.number(s)} 分 · ${fmt.mmss(s.start_s, 1)}–${fmt.mmss(s.end_s, 1)}</h4>
    ${d.confirmed_available ? `<p><button data-trajectory-source="auto">本场候选</button> <button data-trajectory-source="raw">原始轨迹</button></p>` : '<p class="dim small">原始轨迹</p>'}
    <p class="dim small">${confirmed ? '根据相邻两次已确认击球筛选球点。' : 'TrackNet 球点可能混入邻场球。实线为模型检出，虚线含插值，缺失处断开。'}</p>
    <div class="trajectory-summary">${d.points.length ? `${detected} ${sum.detected} 帧 · ${confirmed ? '' : `插值 ${sum.interpolated} 帧 · `}${missing} ${sum.missing} 帧 · 跳变 ${sum.jumps} 次` : (confirmed ? '证据不足，暂时留白。' : '这段时间没有球点记录。')}</div>
    <p><button data-trajectory-mode="recent">最近轨迹</button> <button data-trajectory-mode="all">本分全部</button></p>
    <div class="trajectory-current"></div><div class="trajectory-events"></div>`;
  T.body.querySelectorAll('[data-trajectory-source]').forEach(b => {
    b.classList.toggle('on', b.dataset.trajectorySource === T.source);
    b.onclick = () => { T.source = b.dataset.trajectorySource; load(); };
  });
  T.body.querySelectorAll('[data-trajectory-mode]').forEach(b => {
    b.classList.toggle('on', b.dataset.trajectoryMode === T.mode);
    b.onclick = () => { T.mode = b.dataset.trajectoryMode; refresh(); redraw(); };
  });
  const events = T.body.querySelector('.trajectory-events');
  for (const [name, test] of [[detected, p => p.source === 'detected'], ['插值', p => p.source === 'interpolated'], [missing, p => p.source === 'missing'], ['跳变', p => p.jump]]) {
    const p = d.points.find(test); if (!p) continue;
    const b = document.createElement('button'); b.dataset.trajectoryFrame = p.frame;
    b.textContent = `${name} · ${fmt.mmss(p.t, 2)}（帧 ${p.frame}）`;
    b.onclick = () => { video.pause(); player.seek(p.t); };
    events.appendChild(b);
  }
  updateStatus();
}
async function load() {
  if (state.view !== 'shuttle' || !T.body) return;
  const s = current(), id = state.video?.id;
  const rallyKey = s && state.video?.has.shuttle ? `${id}:${s.start_s}:${s.end_s}` : null;
  if (rallyKey !== T.rallyKey) { T.rallyKey = rallyKey; T.source = 'auto'; }
  const key = rallyKey && `${rallyKey}:${T.source}`;
  if (key === T.key) return;
  T.key = key; T.data = null; T.error = null; T.loading = !!key;
  const request = ++T.request; refresh(); redraw();
  if (!key) return;
  try {
    const q = new URLSearchParams({ start: s.start_s, end: s.end_s, mode: T.source });
    const res = await fetch(`/api/${encodeURIComponent(id)}/trajectory?${q}`, { cache: 'no-store' });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const data = await res.json();
    if (request !== T.request) return;
    T.data = data;
  } catch (err) { if (request !== T.request) return; T.error = err.message; }
  T.loading = false; refresh(); redraw();
}
registerLayer({
  id: 'trajectory-view', viewDraw: () => state.view === 'shuttle' && !!T.data && T.data.video_id === state.video?.id,
  draw(ctx, t, scale) {
    const pts = T.data.points, from = T.mode === 'recent' ? t - 1 : -Infinity, to = T.mode === 'recent' ? t : Infinity;
    const first = lowerBound(pts, from);
    ctx.lineWidth = 2; ctx.strokeStyle = '#ffd84d'; ctx.fillStyle = '#ffd84d';
    for (let i = first; i < pts.length && pts[i].t <= to; i++) {
      const b = pts[i];
      if (!valid(b)) continue;
      if (i > first && b.link) {
        const a = pts[i - 1];
        ctx.setLineDash(a.source === 'interpolated' || b.source === 'interpolated' ? [5, 4] : []);
        ctx.beginPath(); ctx.moveTo(a.x * scale, a.y * scale); ctx.lineTo(b.x * scale, b.y * scale); ctx.stroke();
      } else if (b.source === 'detected') {
        ctx.beginPath(); ctx.arc(b.x * scale, b.y * scale, 2, 0, Math.PI * 2); ctx.fill();
      } else {
        ctx.setLineDash([2, 2]);
        ctx.beginPath(); ctx.arc(b.x * scale, b.y * scale, 3, 0, Math.PI * 2); ctx.stroke();
      }
    }
    const p = nearest(pts, t);
    if (valid(p) && t >= T.data.start_s && t < T.data.end_s && Math.abs(p.t - t) < 0.05) {
      ctx.setLineDash(p.source === 'interpolated' ? [3, 3] : []);
      ctx.beginPath(); ctx.arc(p.x * scale, p.y * scale, 7, 0, Math.PI * 2); ctx.stroke();
    }
  },
});
export default {
  id: 'shuttle', label: '球轨迹', title: '球轨迹', available: () => true,
  render(el) { T.body = el; T.key = undefined; T.rallyKey = null; load(); },
  leave() { T.request++; T.data = null; T.key = null; T.rallyKey = null; redraw(); },
};
on('cur', load); on('segments', load); on('frame', updateStatus);
on('hits-saved', videoId => {
  if (state.view !== 'shuttle' || state.video?.id !== videoId) return;
  T.key = null;
  load();
});
