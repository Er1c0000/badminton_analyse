import { state, on, fmt } from '../state.js';
import { segs } from '../segments.js';
import { player, video } from '../player.js';
import { NEAR_COLORS } from '../neartracks.js';

const S = { body: null, vid: null, data: null, error: null, loading: false, selected: null, request: 0 };
const colors = { A: NEAR_COLORS.A, B: NEAR_COLORS.B, far: '#a0a6b0' };
const names = { A: '近端 A', B: '近端 B', far: '远端' };
const zoneNames = {
  near: '近端', far: '远端', front: '前场', mid: '中场', back: '后场',
  left: '左', center: '中', right: '右',
};
const zoneLabel = zone => {
  const parts = typeof zone === 'string' ? zone.split('_') : [];
  return parts.length === 3 && parts.every(part => zoneNames[part])
    ? parts.map(part => zoneNames[part]).join('') : null;
};
const point = p => Array.isArray(p) && p.length >= 2 && p.every(Number.isFinite);
const estimatedFoot = source => source === 'far_candidate' || source === 'far_pre_jump';
const xy = p => [20 + p[0] * 30, 412 - p[1] * 28];
const current = () => {
  const s = segs.list[segs.cur];
  return s && !s.deleted ? s : null;
};

function court(shots) {
  const lines = shots.filter(s => point(s.start_m) && point(s.end_m)).map(s => {
    const [x1, y1] = xy(s.start_m), [x2, y2] = xy(s.end_m);
    const color = colors[s.hitter] || '#fff';
    const estimated = estimatedFoot(s.start_source) || estimatedFoot(s.end_position_source);
    return `<g class="${s.shot_id === S.selected ? 'selected' : ''}" style="color:${color}"><line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" ${estimated ? 'stroke-dasharray="5 3"' : ''} marker-end="url(#shot-arrow)"/><circle cx="${x1}" cy="${y1}" r="3"/></g>`;
  }).join('');
  return `<svg class="shots-court" viewBox="0 0 223 432" role="img" aria-label="当前分的球路示意，近端在下方">
    <defs><marker id="shot-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="5" markerHeight="5" orient="auto-start-reverse"><path d="M 0 0 L 10 5 L 0 10 z" fill="context-stroke"/></marker></defs>
    <rect x="20" y="36.8" width="183" height="375.2" fill="#1c493b" stroke="#b3cec1"/>
    <g stroke="#93b4a5" stroke-width="1" fill="none"><path d="M 33.8 36.8 V 412 M 189.2 36.8 V 412 M 20 55.3 H 203 M 20 393.5 H 203 M 20 169.5 H 203 M 20 279.3 H 203 M 111.5 36.8 V 169.5 M 111.5 279.3 V 412"/><path d="M 20 224.4 H 203" stroke="#fff" stroke-width="2"/></g>
    <g class="shots-lines">${lines}</g><text x="111.5" y="23" text-anchor="middle">远端</text><text x="111.5" y="428" text-anchor="middle">近端</text></svg>`;
}
function refresh() {
  if (!S.body || state.view !== 'shots') return;
  const el = S.body;
  if (S.loading) { el.textContent = '正在加载球路…'; return; }
  if (S.error) { el.textContent = `球路加载失败：${S.error}`; return; }
  const s = current();
  if (!s) { el.innerHTML = '<div class="dim">没有选中的一分。点左侧列表，或者播放到某一分里。</div>'; return; }
  const rally = S.data?.rallies?.find(r => Math.abs(r.start_s - s.start_s) < 0.05);
  if (!rally) { el.innerHTML = '<div class="dim">这一分尚无已确认的击球记录。请先在“击球”视图标完这一分。</div>'; return; }
  const shots = rally.shots || [];
  el.innerHTML = `<h4>第 ${segs.number(s)} 分 · ${fmt.mmss(s.start_s, 1)}–${fmt.mmss(s.end_s, 1)}</h4>
    <div class="dim small">箭头连接击球和接球时的脚点。虚线含估计的远端位置。左右以近端看向远端为准。</div>
    <div class="shots-legend"><span style="color:${colors.A}">● 近端 A</span><span style="color:${colors.B}">● 近端 B</span><span style="color:${colors.far}">● 远端</span></div>
    ${court(shots)}<div class="shots-list"></div>`;
  const list = el.querySelector('.shots-list');
  if (!shots.length) { list.textContent = '这一分没有击球记录。'; return; }
  shots.forEach((shot, i) => {
    const b = document.createElement('button');
    b.dataset.shotId = shot.shot_id;
    b.className = shot.shot_id === S.selected ? 'selected' : '';
    const missing = !point(shot.start_m) || !point(shot.end_m);
    const summary = document.createElement('span');
    summary.textContent = `第 ${i + 1} 拍 · ${fmt.mmss(shot.hit_time_s, 2)} · ${names[shot.hitter] || '击球人待定'}${missing ? ' · 位置不足，无法画箭头' : ''}`;
    const route = document.createElement('span');
    route.className = 'shot-route';
    const direction = shot.start_zone && shot.end_zone ? { straight: '直线', cross: '斜线' }[shot.direction] : null;
    const preJump = shot.start_source === 'far_pre_jump' || shot.end_position_source === 'far_pre_jump';
    route.textContent = `${zoneLabel(shot.start_zone) || '起点未知'} → ${zoneLabel(shot.end_zone) || '终点未知'}${direction ? ` · ${direction}` : ''}${preJump ? ' · 用起跳前脚点' : ''}`;
    b.append(summary, route);
    b.onclick = () => { S.selected = shot.shot_id; video.pause(); player.seek(shot.hit_time_s); refresh(); };
    list.appendChild(b);
  });
}
export default {
  id: 'shots', label: '球路', title: '球路', available: () => true,
  async render(el, v) {
    S.body = el; S.vid = v.id; S.data = null; S.error = null; S.loading = true; S.selected = null;
    const request = ++S.request; refresh();
    try {
      const res = await fetch(`/api/${encodeURIComponent(v.id)}/shots`, { cache: 'no-store' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      if (request !== S.request) return;
      S.data = data;
    } catch (err) { if (request !== S.request) return; S.error = err.message; }
    S.loading = false; refresh();
  },
  leave() { S.request++; },
};
on('cur', () => { S.selected = null; refresh(); });
on('segments', refresh);
