// 入口：加载视频列表，搭视图按钮、图层开关、回合列表，处理视频切换和保存。
import { state, on, fmt, toast, status } from './state.js';
import { api, checkBackend } from './api.js';
import { segs } from './segments.js';
import { player } from './player.js';
import { renderToggles, onVideoChanged } from './overlay.js';
import segmentsView from './views/segments.js';
import placeholderViews from './views/placeholders.js';

const VIEWS = [segmentsView, ...placeholderViews];
const params = new URLSearchParams(location.search);

// ---------- 视图切换 ----------
function renderTabs() {
  const nav = document.getElementById('viewTabs');
  nav.innerHTML = '';
  for (const v of VIEWS) {
    const b = document.createElement('button');
    const ok = state.video ? v.available(state.video) : true;
    b.innerHTML = v.label + (ok === true ? '' : '<span class="na">缺数据</span>');
    b.title = ok === true ? v.title : ok;
    b.classList.toggle('on', v.id === state.view);
    b.onclick = () => showView(v.id);
    nav.appendChild(b);
  }
}
function showView(id) {
  const v = VIEWS.find(x => x.id === id) || VIEWS[0];
  state.view = v.id;
  document.getElementById('panelTitle').textContent = v.title;
  const body = document.getElementById('panelBody');
  const ok = state.video ? v.available(state.video) : true;
  if (ok === true) v.render(body, state.video);
  else body.innerHTML = `<div class="placeholder">${ok.replace(/(\.\\run\.bat[^，。]*)/, '<code>$1</code>')}</div>`;
  renderTabs();
  syncUrl();
}
document.getElementById('panelWide').onclick = () => { document.body.classList.toggle('wide'); setTimeout(() => { window.dispatchEvent(new Event('resize')); }, 0); };

// ---------- 回合列表 ----------
function renderList() {
  const list = document.getElementById('rallyList');
  list.innerHTML = '';
  segs.list.forEach((s, i) => {
    const el = document.createElement('div');
    el.className = 'rally' + (i === segs.cur ? ' cur' : '') + (s.deleted ? ' deleted' : '') + (s.source === 'manual' ? ' manual' : '');
    const n = segs.number(s);
    el.innerHTML = `<span class="no">${s.deleted ? '已删' : `第 ${n} 分`}</span>
      <span class="meta">${fmt.mmss(s.start_s, 0)} · ${(s.end_s - s.start_s).toFixed(1)}s</span>`;
    el.onclick = () => player.jumpTo(i);
    list.appendChild(el);
  });
  const sum = segs.summary(state.video?.duration_s);
  document.getElementById('sideSum').textContent = segs.list.length
    ? `${sum.count} 分 · 保留 ${fmt.mmss(sum.kept, 0)}${sum.ratio != null ? `（${(sum.ratio * 100).toFixed(0)}%）` : ''}${segs.dirty ? ' · 未保存' : ''}`
    : '';
  scrollCur();
}
function scrollCur() {
  const list = document.getElementById('rallyList');
  [...list.children].forEach((el, i) => el.classList.toggle('cur', i === segs.cur));
  list.children[segs.cur]?.scrollIntoView({ block: 'nearest' });
}
on('segments', () => { renderList(); status(segs.dirty ? '有未保存的修改（按 S 保存）' : `已加载 ${segs.loadedFrom}`); });
on('cur', scrollCur);

// ---------- 保存 ----------
async function save() {
  if (!state.video || !segs.raw) return;
  try { const p = await segs.save(state.video.id); toast(`已保存到 ${p}`); }
  catch (err) { toast(`保存失败：${err.message}`); }
}
on('saveRequest', save);
document.getElementById('saveBtn').onclick = save;
window.addEventListener('beforeunload', e => { if (segs.dirty) { e.preventDefault(); e.returnValue = ''; } });

// ---------- 视频切换 ----------
async function selectVideo(id) {
  if (segs.dirty && !confirm('当前视频有未保存的修改，切换会丢失。继续吗？')) {
    document.getElementById('videoSelect').value = state.video.id; return;
  }
  state.video = state.videos.find(v => v.id === id) || state.videos[0];
  document.title = `${state.video.id} · 羽毛球复盘工作台`;
  player.load(api.mediaUrl(state.video.id));
  try { await segs.load(state.video.id); }
  catch (err) { segs.clear(); status(err.message); }
  await onVideoChanged();
  showView(state.view);
}
document.getElementById('videoSelect').onchange = e => selectVideo(e.target.value);

function syncUrl() {
  const q = new URLSearchParams({ video: state.video?.id || '', view: state.view });
  history.replaceState(null, '', `/?${q}`);
}

// ---------- 后端版本检查：代码更新后提示重启 ----------
async function watchBackend() {
  const msg = await checkBackend();
  const el = document.getElementById('banner');
  el.textContent = msg || ''; el.classList.toggle('show', !!msg);
}
watchBackend(); setInterval(watchBackend, 15000);

// ---------- 启动 ----------
async function init() {
  state.videos = await api.videos();
  const sel = document.getElementById('videoSelect');
  sel.innerHTML = state.videos.map(v => `<option value="${v.id}">${v.id}（${v.duration_s ? fmt.mmss(v.duration_s, 0) : '?'}）</option>`).join('');
  state.view = params.get('view') || 'segments';
  state.layers.roi = false;
  player.setMode('skip'); player.setRate(1);
  const id = params.get('video') && state.videos.some(v => v.id === params.get('video')) ? params.get('video') : state.videos[0]?.id;
  if (!id) { status('videos/raw 下没有视频'); return; }
  sel.value = id;
  renderToggles();
  await selectVideo(id);
}
init().catch(err => { status(`启动失败：${err.message}`); console.error(err); });
