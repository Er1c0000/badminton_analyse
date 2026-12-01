// 播放器：播放模式、倍速、时间轴、快捷键、逐帧回调。
import { state, on, emit, fmt, toast } from './state.js';
import { segs } from './segments.js';
import { COLORS } from './colors.js';

export const FPS = 30;          // 现有素材都是 30 帧
const FRAME = 1 / FPS;
export const video = document.getElementById('video');
const tl = document.getElementById('timeline');

export const player = {
  seek(t) { video.currentTime = Math.max(0, Math.min(t, video.duration || t)); },
  play() { video.play(); },
  toggle() { video.paused ? video.play() : video.pause(); },
  jumpTo(i, autoplay = true) {
    const s = segs.list[i]; if (!s) return;
    segs.setCur(i); this.seek(s.start_s); if (autoplay) video.play();
  },
  setMode(m) {
    state.mode = m;
    document.querySelectorAll('[data-mode]').forEach(b => b.classList.toggle('on', b.dataset.mode === m));
  },
  setRate(r) {
    video.playbackRate = r;
    document.querySelectorAll('[data-rate]').forEach(b => b.classList.toggle('on', +b.dataset.rate === r));
  },
  load(url) { video.src = url; video.load(); },
};

// ---------- 逐帧：按实际显示的帧回调，比 timeupdate（约 4 次/秒）精确 ----------
function onFrame(mediaTime) {
  // mediaTime 是实际显示那一帧的时间，刚 seek 到某一分起点时会比 currentTime 小一点（比如 79.07 < 79.09）。
  // 判断“在哪一分”用两者中较大的，否则会误判成空闲，连播模式下还会反复跳回起点卡住。
  const t = Math.max(mediaTime, video.currentTime);
  state.time = t;
  const i = segs.indexAt(t);
  if (i >= 0 && i !== segs.cur) segs.setCur(i);
  if (!video.paused) {
    if (state.mode === 'one' && segs.cur >= 0 && t >= segs.list[segs.cur].end_s) {
      video.pause(); player.seek(segs.list[segs.cur].end_s - 0.01);
    } else if (state.mode === 'skip' && i < 0 && segs.list.length) {
      const next = segs.nextActiveAfter(t);
      if (next >= 0) { segs.setCur(next); player.seek(segs.list[next].start_s); }
      else video.pause();
    }
  }
  emit('frame', t);
  drawTimeline();
  document.getElementById('clock').textContent = `${fmt.mmss(t)} / ${fmt.mmss(video.duration || 0, 0)}`;
}
function loop(_now, meta) { onFrame(meta ? meta.mediaTime : video.currentTime); video.requestVideoFrameCallback(loop); }
if ('requestVideoFrameCallback' in HTMLVideoElement.prototype) video.requestVideoFrameCallback(loop);
else video.addEventListener('timeupdate', () => onFrame(video.currentTime));
video.addEventListener('seeked', () => onFrame(video.currentTime));   // 暂停时拖动也要刷新
video.addEventListener('play', () => { document.getElementById('playBtn').textContent = '❚❚'; });
video.addEventListener('pause', () => { document.getElementById('playBtn').textContent = '▶'; });
video.addEventListener('loadedmetadata', () => { emit('videoReady', video); drawTimeline(); });

// ---------- 时间轴 ----------
// 其他模块可以往时间轴上加画东西（比如击球标注的刻度）：timelineHooks.push((ctx, x, w, h) => {...})
export const timelineHooks = [];
export function drawTimeline() {
  const dpr = window.devicePixelRatio || 1;
  const w = tl.clientWidth, h = tl.clientHeight;
  if (tl.width !== Math.round(w * dpr)) { tl.width = Math.round(w * dpr); tl.height = Math.round(h * dpr); }
  const ctx = tl.getContext('2d');
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  const dur = video.duration || state.video?.duration_s || 1;
  const x = t => t / dur * w;
  segs.list.forEach((s, i) => {
    ctx.fillStyle = s.deleted ? COLORS.deleted : (i === segs.cur ? COLORS.current : COLORS.rally);
    ctx.globalAlpha = s.deleted ? 0.35 : (i === segs.cur ? 1 : 0.75);
    ctx.fillRect(x(s.start_s), 7, Math.max(1.5, x(s.end_s) - x(s.start_s)), h - 14);
  });
  ctx.globalAlpha = 1;
  // 已核对范围：顶部蓝线
  const rv = segs.reviewedUntil == null ? (segs.list.length ? dur : 0) : segs.reviewedUntil;
  if (rv > 0) { ctx.fillStyle = COLORS.manual; ctx.fillRect(0, 1, x(rv), 3); }
  for (const hook of timelineHooks) hook(ctx, x, w, h);
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(Math.round(x(state.time)) - 1, 0, 2, h);
  // 每分钟一个刻度
  ctx.fillStyle = COLORS.tick; ctx.font = '10px sans-serif';
  for (let m = 1; m * 60 < dur; m++) { ctx.fillRect(x(m * 60), h - 5, 1, 5); if (w / (dur / 60) > 28) ctx.fillText(`${m}′`, x(m * 60) + 2, h - 1); }
}
tl.addEventListener('click', e => {
  const r = tl.getBoundingClientRect();
  player.seek((e.clientX - r.left) / r.width * (video.duration || 0));
});
window.addEventListener('resize', drawTimeline);
on('segments', drawTimeline);
on('cur', drawTimeline);

// ---------- 按钮 ----------
document.getElementById('playBtn').onclick = () => player.toggle();
document.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => player.setMode(b.dataset.mode));
document.querySelectorAll('[data-rate]').forEach(b => b.onclick = () => player.setRate(+b.dataset.rate));

// ---------- 快捷键 ----------
function report(err, ok) { toast(err || ok); }
document.addEventListener('keydown', e => {
  if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName) || e.ctrlKey || e.altKey || e.metaKey) return;
  const t = video.currentTime;
  switch (e.key) {
    case ' ': player.toggle(); break;
    case 'ArrowDown': player.jumpTo(segs.neighbor(1, t)); break;
    case 'ArrowUp': player.jumpTo(segs.neighbor(-1, t)); break;
    case 'ArrowRight': player.seek(t + 2); break;
    case 'ArrowLeft': player.seek(t - 2); break;
    case '.': video.pause(); player.seek(t + FRAME); break;
    case ',': video.pause(); player.seek(t - FRAME); break;
    case '[': report(segs.setStart(t), `起点 → ${fmt.mmss(t)}`); break;
    case ']': report(segs.setEnd(t), `终点 → ${fmt.mmss(t)}`); break;
    case 'n': case 'N': report(segs.add(t), '新建一分（默认 5 秒），用 [ ] 调整起止'); break;
    case 'x': case 'X': report(segs.split(t), `在 ${fmt.mmss(t)} 拆成两分`); break;
    case 'm': case 'M': report(segs.merge(), '已和下一分合并'); break;
    case 'Delete': case 'Backspace': report(segs.toggleDelete(), '已切换删除状态'); break;
    case 'r': case 'R': report(segs.setReviewed(t), `已核对到 → ${fmt.mmss(t)}（按 S 保存）`); break;
    case 's': case 'S': emit('saveRequest'); break;
    default: return;
  }
  e.preventDefault();
});
