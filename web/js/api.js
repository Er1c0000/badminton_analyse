// 页面只通过这些接口读写数据（以后迁移到 FastAPI 时只改服务端）。
async function getJSON(url) {
  const r = await fetch(url);
  const j = await r.json().catch(() => ({ error: `${r.status} ${r.statusText}` }));
  if (!r.ok || j.error) throw new Error(j.error || `${r.status}`);
  return j;
}

// 后端不认识某个接口时，多半是旧版本服务器还在运行
const RESTART_HINT = '后端是旧版本，不认识这个操作。请在终端按 Ctrl+C，重新运行 .\\run.bat web --no-browser，'
  + '然后回到本页面再试一次（不要刷新，未保存的修改还在）';
async function post(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  const j = await r.json().catch(() => ({ error: `${r.status} ${r.statusText}` }));
  if (r.status === 404 && j.error === 'not found') throw new Error(RESTART_HINT);
  if (!r.ok || j.error) throw new Error(j.error || `${r.status}`);
  return j;
}

/** 返回 null 表示后端是最新的；否则返回提示文字 */
export async function checkBackend() {
  try {
    const r = await fetch('/api/version');
    if (r.status === 404) return '后端是旧版本，需要重启（终端 Ctrl+C 后重新运行 .\\run.bat web --no-browser）';
    const j = await r.json();
    return j.running === j.on_disk ? null : '后端代码已更新，需要重启（终端 Ctrl+C 后重新运行 .\\run.bat web --no-browser，本页面不用刷新）';
  } catch { return '连不上后端，可能服务已经停止'; }
}

export const api = {
  videos: () => getJSON('/api/videos').then(j => j.videos),
  segments: (id, source = 'final') => getJSON(`/api/${id}/segments?source=${source}`),
  roi: (id) => getJSON(`/api/${id}/roi`),
  data: (id, name) => getJSON(`/api/${id}/data/${name}`),
  mediaUrl: (id) => `/media/${id}`,
  saveRoi: (id, body) => post(`/api/${id}/roi`, body),
  saveSegments: (id, body) => post(`/api/${id}/segments`, body),
};
