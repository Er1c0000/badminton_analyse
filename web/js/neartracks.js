import { emit } from './state.js';
// 近端两人每一分的轨迹 A、B（identity 命令生成），画面图层、站位视图、片段视图共用。
// 相邻的分近端是同一对人就算同一局，整局里 A、B 指同一个人；衣服变了就是新的一局。
// 每个点：[t, 球场x, 球场y, 被挡, 框序号, x1, y1, x2, y2]。
export const NEAR_COLORS = { A: '#3987e5', B: '#d95926' };   // 蓝、橙（dataviz 分类色第 1、2 位），深色背景上差异 31.8、色盲检查通过；远端用中性灰，不占颜色

const nt = { vid: null, rallies: null, games: [], loading: null };

export async function loadNearTracks(id, force = false) {
  if (!force && nt.vid === id && (nt.rallies || nt.loading)) return nt.loading;
  nt.vid = id; if (!force) nt.rallies = null;
  nt.loading = fetch(`/api/${id}/near_tracks`, { cache: 'no-store' }).then(r => (r.ok ? r.json() : null))
    .then(j => { nt.rallies = j?.rallies || []; nt.games = j?.games || []; emit('nearTracks'); })
    .catch(() => { nt.rallies = []; nt.games = []; })
    .finally(() => { nt.loading = null; });
  return nt.loading;
}
export const hasNearTracks = () => !!nt.rallies?.length;

function rallyAt(t) {
  const R = nt.rallies || [];
  let lo = 0, hi = R.length - 1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (R[m].end_s < t) lo = m + 1; else if (R[m].start_s > t) hi = m - 1; else return R[m]; }
  return null;
}
function lastIndex(pts, t) {        // 最后一个 t' <= t 的点
  let lo = 0, hi = pts.length - 1, k = -1;
  while (lo <= hi) { const m = (lo + hi) >> 1; if (pts[m][0] <= t + 1e-6) { k = m; lo = m + 1; } else hi = m - 1; }
  return k;
}

// t 时刻 A、B 的位置（0.3 秒内没有点就算这一刻没看到）和过去 trailS 秒的尾迹
export function nearAt(t, trailS = 0) {
  const r = rallyAt(t); if (!r) return null;
  const out = { rally: r };
  for (const n of ['A', 'B']) {
    const pts = r[n] || []; const k = lastIndex(pts, t);
    out[n] = k >= 0 && t - pts[k][0] <= 0.3 ? pts[k] : null;
    const trail = [];
    for (let j = k; j >= 0 && pts[j][0] > t - trailS; j--) trail.push(pts[j]);
    out[n + 'trail'] = trail;
  }
  // 两人相对位置（后端算好的，见 analysis.py）：[t, 类型 fb/lr/diag, 距离, 前后差, 左右差, 夹角, 谁在前]
  out.pair = null;
  if (out.A && out.B && out.A[0] === out.B[0] && r.pair) {
    const P = r.pair; let lo = 0, hi = P.length - 1;
    while (lo <= hi) { const m = (lo + hi) >> 1; if (Math.abs(P[m][0] - out.A[0]) < 1e-6) { out.pair = P[m]; break; } if (P[m][0] < out.A[0]) lo = m + 1; else hi = m - 1; }
  }
  return out;
}

// t 所在的那一分在第几局、是这一局的第几分
export function gameAt(t) {
  const r = rallyAt(t); if (!r) return null;
  const g = nt.games.find(g => g.game === r.game); if (!g) return null;
  const k = g.rallies.findIndex(i => nt.rallies[i] === r);
  return { rally: r, game: g, index: k, count: g.rallies.length, games: nt.games.length };
}
export const nearGames = () => nt.games;
export const nearRallies = () => nt.rallies || [];

// 修正：split 从这一分开新局 / join 和上一局合并 / swap 对调这一分的 A、B。再点一次撤销。
export async function editGames(id, action, t) {
  const r = await fetch(`/api/${id}/games`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ action, t }) });
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.statusText);
  await loadNearTracks(id, true);
  return j;
}
