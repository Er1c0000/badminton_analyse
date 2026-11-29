// 页面只通过这些接口读写数据（以后迁移到 FastAPI 时只改服务端）。
async function getJSON(url) {
  const r = await fetch(url);
  const j = await r.json().catch(() => ({ error: `${r.status} ${r.statusText}` }));
  if (!r.ok || j.error) throw new Error(j.error || `${r.status}`);
  return j;
}

export const api = {
  videos: () => getJSON('/api/videos').then(j => j.videos),
  segments: (id, source = 'final') => getJSON(`/api/${id}/segments?source=${source}`),
  roi: (id) => getJSON(`/api/${id}/roi`),
  data: (id, name) => getJSON(`/api/${id}/data/${name}`),
  mediaUrl: (id) => `/media/${id}`,
  async saveSegments(id, body) {
    const r = await fetch(`/api/${id}/segments`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
    const j = await r.json();
    if (!r.ok || j.error) throw new Error(j.error || `${r.status}`);
    return j;
  },
};
