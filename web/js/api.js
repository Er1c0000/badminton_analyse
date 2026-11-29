// 页面只通过这些接口读写数据（以后迁移到 FastAPI 时只改服务端）。
async function getJSON(url) {
  const r = await fetch(url);
  const j = await r.json().catch(() => ({ error: `${r.status} ${r.statusText}` }));
  if (!r.ok || j.error) throw new Error(j.error || `${r.status}`);
  return j;
}

// 后端不认识某个接口时，多半是旧版本服务器还在运行
const RESTART_HINT = '后端是旧版本，不认识这个操作。请点页面顶部的“重启后端”（或关掉黑色窗口后重新双击“启动工作台.bat”），'
  + '然后再试一次（不要刷新，未保存的修改还在）';
async function post(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: `${r.status} ${r.statusText}` }));
  if (r.status === 404 && j.error === 'not found') throw new Error(RESTART_HINT);
  if (!r.ok || j.error) throw new Error(j.error || `${r.status}`);
  return j;
}

/** 读取版本信息；返回 {state, info}：ok / backend_old / unreachable */
export async function checkBackend() {
  try {
    const r = await fetch('/api/version', { cache: 'no-store' });
    if (r.status === 404) return { state: 'backend_old', info: { can_restart: false } };
    const j = await r.json();
    return { state: j.running === j.on_disk ? 'ok' : 'backend_old', info: j };
  } catch { return { state: 'unreachable', info: null }; }
}
export const restartBackend = () => post('/api/restart', {});

export const api = {
  videos: () => getJSON('/api/videos').then(j => j.videos),
  segments: (id, source = 'final') => getJSON(`/api/${id}/segments?source=${source}`),
  roi: (id) => getJSON(`/api/${id}/roi`),
  data: (id, name) => getJSON(`/api/${id}/data/${name}`),
  mediaUrl: (id) => `/media/${id}`,
  saveRoi: (id, body) => post(`/api/${id}/roi`, body),
  saveSegments: (id, body) => post(`/api/${id}/segments`, body),
};
