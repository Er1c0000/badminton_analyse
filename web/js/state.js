// 全局状态和简单的事件总线。视图和图层只通过这里通信，不互相引用。
export const state = {
  videos: [],          // /api/videos 的结果
  video: null,         // 当前视频信息 {id, file, duration_s, has}
  view: 'segments',    // 当前视图 id
  mode: 'skip',        // 播放模式：skip 连播跳过空闲 / one 只播这一分 / all 原片
  layers: {},          // 图层开关 {roi: true, ...}
  time: 0,             // 当前播放时间（秒，原片时间）
};

const listeners = {};
export function on(event, fn) { (listeners[event] ||= []).push(fn); }
export function emit(event, payload) { (listeners[event] || []).forEach(fn => fn(payload)); }

export const fmt = {
  mmss(s, digits = 1) {
    s = Math.max(0, s || 0);
    const m = Math.floor(s / 60), r = s - m * 60;
    return `${String(m).padStart(2, '0')}:${r.toFixed(digits).padStart(digits ? 3 + digits : 2, '0')}`;
  },
};

let toastTimer = null;
export function toast(text) {
  const el = document.getElementById('toast');
  el.textContent = text; el.classList.add('show');
  // 长提示（比如出错说明）多停留一会儿：约每 12 个字 1 秒，2.2–10 秒
  clearTimeout(toastTimer); toastTimer = setTimeout(() => el.classList.remove('show'), Math.min(10000, Math.max(2200, text.length * 85)));
}
export function status(text) { document.getElementById('status').textContent = text; }
