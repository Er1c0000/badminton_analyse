// 击球视图（阶段 4）：人工标注每一拍的击球时刻和击球人，作为自动检测的参照。
// 快捷键只在这个视图里生效（捕获阶段处理，不和片段修正的快捷键冲突）：
//   H 在当前帧标一拍 · 1 / 2 / 3 把选中的那一拍设成近端 A / 近端 B / 远端 · D 删掉离当前帧最近的一拍
//   J / K 上一拍 / 下一拍 · Enter 这一分标完了（只有标完的分才拿来算指标）
//   Y 导入这一分的自动检测结果（模型给候选，人工确认：多的按 D 删，漏的按 H 补，击球人错了按 1 / 2 / 3 改）
// 每一拍记来源 src：manual 手动标 / auto 自动导入没改 / auto-edited 自动导入后改了击球人；每一分记确认花的秒数 review_s。
// 每次改动自动保存到 labels/<编号>_hits.json。近端 A、B 同时记下那个人当时的球场位置，分局修正对调 A、B 后也能按位置对回。
import { state, on, emit, fmt, toast } from '../state.js';
import { segs } from '../segments.js';
import { video, player, FPS, timelineHooks, drawTimeline } from '../player.js';
import { registerLayer, redraw } from '../overlay.js';
import { loadNearTracks, nearAt, NEAR_COLORS } from '../neartracks.js';

const WHO = { A: '近端 A', B: '近端 B', far: '远端' };
const WHO_COLOR = { A: NEAR_COLORS.A, B: NEAR_COLORS.B, far: '#a0a6b0' };
const H = { vid: null, hits: [], done: [], sel: -1, timer: null, body: null, dirty: false, auto: [], review: {} };
const AUTO_COLOR = 'rgba(255,255,255,.35)';

const sideOf = h => (h.hitter === 'far' ? 'far' : h.hitter === 'A' || h.hitter === 'B' ? 'near' : null);   // 近端 / 远端必须一拍一拍轮流
const frameOf = t => Math.round(t * FPS + 1e-6);
const curRally = () => { const s = segs.list[segs.cur]; return s && !s.deleted ? s : null; };
const inRally = (h, s) => h.t >= s.start_s - 0.05 && h.t <= s.end_s + 0.05;
const isDone = s => H.done.some(t => Math.abs(t - s.start_s) < 0.05);

async function load(id) {
  if (H.vid === id) return;
  const [j, a] = await Promise.all([fetch(`/api/${id}/hits`, { cache: 'no-store' }).then(r => r.json()),
    fetch(`/api/${id}/hits_auto`, { cache: 'no-store' }).then(r => (r.ok ? r.json() : { hits: [] })).catch(() => ({ hits: [] }))]);
  H.vid = id; H.hits = j.hits || []; H.done = j.done_rallies || []; H.review = j.review_s || {}; H.sel = -1; H.auto = a.hits || [];
}
function save() {               // 改动后 0.4 秒自动保存
  H.dirty = true; clearTimeout(H.timer);
  H.timer = setTimeout(async () => {
    try {
      const videoId = H.vid;
      const r = await fetch(`/api/${videoId}/hits`, { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ fps: FPS, hits: H.hits, done_rallies: H.done, review_s: H.review, edited: new Date().toISOString() }) });
      const j = await r.json(); if (!r.ok) throw new Error(j.error || r.statusText);
      H.dirty = false; refresh();
      emit('hits-saved', videoId);
    } catch (err) { toast(`击球标注保存失败：${err.message}`); }
  }, 400);
  refresh(); drawTimeline(); redraw();
}

function addHit(t) {
  const f = frameOf(t);
  const near = H.hits.findIndex(h => Math.abs(h.frame - f) <= 1);
  if (near >= 0) { H.sel = near; toast('这一帧附近已经有一拍，已选中它'); refresh(); return; }
  H.hits.push({ t: +(f / FPS).toFixed(4), frame: f, hitter: null, pos: null, src: 'manual' });
  H.hits.sort((a, b) => a.t - b.t);
  H.sel = H.hits.findIndex(h => h.frame === f);
  toast(`第 ${H.sel + 1} 拍 · 帧 ${f}：按 1 / 2 / 3 选击球人`);
  save();
}
function setHitter(who) {
  const h = H.hits[H.sel]; if (!h) { toast('先按 H 标一拍，或用 J / K 选中一拍'); return; }
  if (h.src === 'auto' && h.hitter !== who) h.src = 'auto-edited';
  h.hitter = who;
  const ab = who === 'far' ? null : nearAt(h.t);
  h.pos = ab && ab[who] ? [ab[who][1], ab[who][2]] : null;     // 记下这个人在球场上的位置（米）
  if (who !== 'far' && !h.pos) toast(`这一刻没有${WHO[who]}的位置数据，只记了 ${who}`);
  save();
}
function deleteNear(t) {
  let k = -1, best = 0.3;
  H.hits.forEach((h, i) => { const d = Math.abs(h.t - t); if (d <= best) { best = d; k = i; } });
  if (k < 0) { toast('0.3 秒内没有标过的拍'); return; }
  H.hits.splice(k, 1); H.sel = -1; toast('已删除'); save();
}
function jump(dir) {
  const t = state.time;
  const list = dir > 0 ? H.hits.filter(h => h.t > t + 0.01) : H.hits.filter(h => h.t < t - 0.01).reverse();
  if (!list.length) { toast(dir > 0 ? '后面没有了' : '前面没有了'); return; }
  video.pause(); player.seek(list[0].t + 0.001); H.sel = H.hits.indexOf(list[0]); refresh();
}
// 导入这一分的自动检测结果：已经有的拍（1 帧以内）不重复导入
function importAuto() {
  const s = curRally(); if (!s) { toast('当前不在某一分里'); return; }
  const list = H.auto.filter(a => inRally(a, s));
  if (!list.length) { toast(H.auto.length ? '这一分没有自动检测到的拍' : '还没有自动结果：运行 .\\run.bat hits ' + H.vid); return; }
  let n = 0;
  for (const a of list) {
    if (H.hits.some(h => Math.abs(h.frame - a.frame) <= 1)) continue;
    const who = a.hitter === 'A' || a.hitter === 'B' || a.hitter === 'far' ? a.hitter : null;
    const ab = who && who !== 'far' ? nearAt(a.t) : null;
    H.hits.push({ t: +(a.frame / FPS).toFixed(4), frame: a.frame, hitter: who, pos: ab && ab[who] ? [ab[who][1], ab[who][2]] : null, src: 'auto' });
    n++;
  }
  H.hits.sort((a, b) => a.t - b.t); H.sel = -1;
  toast(`导入了 ${n} 拍自动结果：多的按 D 删，漏的按 H 补，击球人错了按 1 / 2 / 3 改，好了按 Enter`);
  save();
}

// 确认计时：击球视图打开、页面在前台、当前在某一分里，每秒给这一分加 1 秒
setInterval(() => {
  if (state.view !== 'hits' || document.visibilityState !== 'visible' || !H.vid) return;
  const s = curRally(); if (!s || isDone(s)) return;
  const k = s.start_s.toFixed(2); H.review[k] = (H.review[k] || 0) + 1;
}, 1000);

function toggleDone() {
  const s = curRally(); if (!s) { toast('当前不在某一分里'); return; }
  if (isDone(s)) H.done = H.done.filter(t => Math.abs(t - s.start_s) >= 0.05);
  else H.done.push(+s.start_s.toFixed(2));
  toast(isDone(s) ? `第 ${segs.number(s)} 分标完了` : `第 ${segs.number(s)} 分改回未标完`); save();
}

// ---------- 快捷键（只在击球视图） ----------
document.addEventListener('keydown', e => {
  if (state.view !== 'hits' || ['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName) || e.ctrlKey || e.altKey || e.metaKey) return;
  const t = state.time, k = e.key.toLowerCase();
  if (k === 'h') addHit(t);
  else if (k === '1') setHitter('A');
  else if (k === '2') setHitter('B');
  else if (k === '3') setHitter('far');
  else if (k === 'd') deleteNear(t);
  else if (k === 'j') jump(-1);
  else if (k === 'k') jump(1);
  else if (e.key === 'Enter') toggleDone();
  else if (k === 'y') importAuto();
  else return;
  e.preventDefault(); e.stopImmediatePropagation();
}, true);

// ---------- 时间轴：标过的拍画成小刻度；标完的分顶上画一条线 ----------
timelineHooks.push((ctx, x, w, h) => {
  if (state.view !== 'hits' || H.vid !== state.video?.id) return;
  ctx.fillStyle = '#7ee0a1';
  for (const t of H.done) { const s = segs.list.find(s => Math.abs(s.start_s - t) < 0.05); if (s) ctx.fillRect(x(s.start_s), h - 4, Math.max(2, x(s.end_s) - x(s.start_s)), 3); }
  ctx.fillStyle = AUTO_COLOR;
  for (const a of H.auto) if (!H.hits.some(hh => Math.abs(hh.frame - a.frame) <= 1)) ctx.fillRect(Math.round(x(a.t)), 2, 1, (h - 8) / 2);
  for (const hit of H.hits) { ctx.fillStyle = WHO_COLOR[hit.hitter] || '#ffffff'; ctx.fillRect(Math.round(x(hit.t)), 2, 1, h - 8); }
});

// ---------- 画面图层：标过的拍前后 0.1 秒显示“第几拍 · 谁” ----------
registerLayer({
  id: 'hitmarks', label: '击球标注',
  available: () => true,
  async load(id) { await load(id); },
  draw(ctx, t) {
    const i = H.hits.findIndex(h => Math.abs(h.t - t) <= 0.1);
    if (i < 0) {      // 没导入的自动结果：浅色提示
      const a = H.auto.find(a => Math.abs(a.t - t) <= 0.1 && !H.hits.some(h => Math.abs(h.frame - a.frame) <= 1)); if (!a) return;
      const text = `自动：${WHO[a.hitter] || '近端'}？（按 Y 导入这一分）`;
      ctx.font = '16px sans-serif'; const w = ctx.measureText(text).width + 16;
      ctx.fillStyle = 'rgba(0,0,0,.5)'; ctx.fillRect(12, 44, w, 26); ctx.fillStyle = 'rgba(255,255,255,.8)'; ctx.fillText(text, 20, 62);
      return;
    }
    const h = H.hits[i], s = segs.list.find(s => inRally(h, s));
    const k = s ? H.hits.filter(x => inRally(x, s) && x.t <= h.t).length : i + 1;
    const text = `第 ${k} 拍 · ${WHO[h.hitter] || '击球人待定'}`;
    ctx.font = 'bold 20px sans-serif';
    const w = ctx.measureText(text).width + 20;
    ctx.fillStyle = 'rgba(0,0,0,.65)'; ctx.fillRect(12, 44, w, 32);
    ctx.fillStyle = WHO_COLOR[h.hitter] || '#ffffff'; ctx.fillText(text, 22, 67);
  },
});

// ---------- 面板 ----------
function html() {
  const s = curRally();
  const nDone = H.done.length, nHits = H.hits.length;
  const doneHits = H.hits.filter(h => segs.list.some(r => !r.deleted && isDone(r) && inRally(h, r))).length;
  let cur = '<div class="dim">没有选中的一分。点左侧列表，或者播放到某一分里。</div>';
  if (s) {
    const list = H.hits.map((h, i) => ({ h, i })).filter(({ h }) => inRally(h, s));
    const autoN = H.auto.filter(a => inRally(a, s)).length;
    const autoLeft = H.auto.filter(a => inRally(a, s) && !H.hits.some(h => Math.abs(h.frame - a.frame) <= 1)).length;
    var autoRow = autoN ? `<tr><td>自动检测</td><td>${autoN} 拍${autoLeft ? `，<b>${autoLeft} 拍未导入</b> <button id="hitsImport">导入（Y）</button>` : '（已导入）'}</td></tr>` : '';
    const sec = H.review[s.start_s.toFixed(2)];
    cur = `
      <table>
        <tr><td>这一分</td><td>第 ${segs.number(s)} 分 · ${fmt.mmss(s.start_s, 1)}–${fmt.mmss(s.end_s, 1)}
          · ${isDone(s) ? '<b style="color:#7ee0a1">已标完</b>' : '未标完'}</td></tr>
        ${autoRow}
        ${sec ? `<tr><td>确认用时</td><td>${sec} 秒</td></tr>` : ''}
      </table>
      <table class="hits">${list.length ? list.map(({ h, i }, k) => `
        <tr data-i="${i}" class="${i === H.sel ? 'sel' : ''}"><td>第 ${k + 1} 拍</td><td class="mono">${fmt.mmss(h.t, 2)}（帧 ${h.frame}）</td>
          <td><i class="dotc" style="background:${WHO_COLOR[h.hitter] || '#fff'}"></i>${WHO[h.hitter] || '<b>待定</b>'}${h.src === 'auto' ? ' <span class="dim small">自动</span>' : h.src === 'auto-edited' ? ' <span class="dim small">自动·改过</span>' : ''}</td>
          <td class="dim">${k ? `+${(h.t - list[k - 1].h.t).toFixed(2)} 秒` : ''}${k && sideOf(h) && sideOf(h) === sideOf(list[k - 1].h) ? ' <b class="warn" title="同一边连续两拍：按规则这一分已经结束，多半有一拍标错了">⚠ 同一边连续</b>' : ''}</td></tr>`).join('')
        : '<tr><td class="dim">这一分还没标</td></tr>'}</table>`;
  }
  return `
    <h4>当前这一分</h4>${cur}
    <h4>进度</h4>
    <table>
      <tr><td>已标完</td><td>${nDone} 分，其中 ${doneHits} 拍（全部已标 ${nHits} 拍）${H.dirty ? ' · 保存中…' : ''}</td></tr>
      <tr><td>击球人待定</td><td>${H.hits.filter(h => !h.hitter).length} 拍</td></tr>
      ${(() => { const bad = segs.list.filter(r => !r.deleted).map(r => H.hits.filter(h => inRally(h, r))).filter(l => l.some((h, i) => i && sideOf(h) && sideOf(h) === sideOf(l[i - 1]))).length;
        return bad ? `<tr><td>同一边连续两拍</td><td><b class="warn">${bad} 分</b>（按规则不可能，多半有一拍标错了）</td></tr>` : ''; })()}
      ${(() => { const v = H.done.map(t => H.review[t.toFixed(2)]).filter(Boolean); return v.length ? `<tr><td>确认用时</td><td>已标完且计了时的 ${v.length} 分，平均每分 ${Math.round(v.reduce((a, b) => a + b, 0) / v.length)} 秒（目标 ≤ 30 秒）</td></tr>` : ''; })()}
    </table>
    <h4>怎么标</h4>
    <div class="small" style="margin:2px 0 4px"><b>有自动结果时</b>：到一分里按 <kbd>Y</kbd> 导入，看一遍：多的按 <kbd>D</kbd> 删，漏的按 <kbd>H</kbd> 补，击球人错了按 <kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd> 改，好了按 <kbd>Enter</kbd>。时间轴上浅色短线是还没导入的自动结果。</div>
    <ol class="small" style="padding-left:18px;margin:4px 0">
      <li>速度选 0.25×，播放到球拍碰到球的那一帧按 <kbd>H</kbd>（可以先暂停，用 <kbd>,</kbd> <kbd>.</kbd> 逐帧找准）</li>
      <li>马上按 <kbd>1</kbd> 近端 A、<kbd>2</kbd> 近端 B、<kbd>3</kbd> 远端（打开“近端 A/B”图层能看到谁是 A、谁是 B）</li>
      <li>发球也算一拍；最后一拍之后球落地不用标</li>
      <li>一分里所有拍都标好了按 <kbd>Enter</kbd> 标成“已标完”。只有标完的分才用来算准确率，没标完的不会被当成漏检</li>
    </ol>
    <table class="keys">
      <tr><td><kbd>H</kbd></td><td>在当前帧标一拍（附近 1 帧内已有就选中它）</td></tr>
      <tr><td><kbd>1</kbd> <kbd>2</kbd> <kbd>3</kbd></td><td>选中那一拍的击球人：近端 A / 近端 B / 远端</td></tr>
      <tr><td><kbd>D</kbd></td><td>删掉离当前帧最近的一拍（0.3 秒内）</td></tr>
      <tr><td><kbd>J</kbd> <kbd>K</kbd></td><td>跳到上一拍 / 下一拍</td></tr>
      <tr><td><kbd>Enter</kbd></td><td>这一分标完了 / 改回未标完</td></tr>
      <tr><td><kbd>Y</kbd></td><td>导入这一分的自动检测结果</td></tr>
      <tr><td><kbd>,</kbd> <kbd>.</kbd> <kbd>空格</kbd></td><td>逐帧后退 / 前进、播放暂停（和片段视图一样）</td></tr>
    </table>
    <div class="dim small" style="margin-top:6px">自动保存到 labels/${H.vid}_hits.json，不会覆盖任何模型输出。</div>`;
}
function refresh() {
  if (!H.body || state.view !== 'hits') return;
  H.body.innerHTML = html();
  H.body.querySelector('#hitsImport')?.addEventListener('click', importAuto);
  H.body.querySelectorAll('tr[data-i]').forEach(tr => tr.onclick = () => {
    const h = H.hits[+tr.dataset.i]; H.sel = +tr.dataset.i; video.pause(); player.seek(h.t + 0.001); refresh();
  });
}

export default {
  id: 'hits', label: '击球', title: '击球标注（阶段 4 的参照）',
  available: () => true,
  async render(el, v) {
    H.body = el; el.innerHTML = '<div class="dim">加载中…</div>';
    await Promise.all([load(v.id), v.has.near_tracks ? loadNearTracks(v.id) : null]);
    refresh(); drawTimeline();
  },
  leave() { drawTimeline(); },
};

on('cur', refresh);
on('segments', refresh);
