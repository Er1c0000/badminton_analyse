// 回合（每一分）的数据模型：加载、查询、修正、保存。不涉及界面。
import { api } from './api.js';
import { emit } from './state.js';

const EPS = 0.03;

export const segs = {
  raw: null,          // 接口返回的完整对象（保存时原样带回其余字段）
  list: [],           // 全部回合，含已删除的，按起点排序
  dirty: false,
  loadedFrom: '',
  cur: -1,            // 当前回合在 list 里的下标

  reviewedUntil: 0,   // 人工已核对到哪个时刻（秒）：之前用人工结果，之后用最新自动结果

  async load(videoId) {
    this.raw = await api.segments(videoId);
    this.list = this.raw.segments.map(s => ({ ...s }));
    this.loadedFrom = (this.raw.sources || []).join(' + ');
    this.reviewedUntil = this.raw.reviewed_until ?? null;   // null：旧文件，整段视为已核对
    this.dirty = false; this.cur = -1;
    this.sort(); emit('segments', this);
  },
  setReviewed(t) { this.reviewedUntil = +t.toFixed(2); this.dirty = true; emit('segments', this); return null; },
  clear() { this.raw = null; this.list = []; this.dirty = false; this.cur = -1; emit('segments', this); },

  sort() {
    const curSeg = this.list[this.cur];
    this.list.sort((a, b) => a.start_s - b.start_s);
    this.cur = curSeg ? this.list.indexOf(curSeg) : -1;
  },
  active() { return this.list.filter(s => !s.deleted); },
  /** 第几分（只数未删除的），从 1 开始；已删除的返回 0 */
  number(seg) { return seg.deleted ? 0 : this.active().indexOf(seg) + 1; },
  // EPS：起点前 0.03 秒内也算进入这一分（约一帧），避免浮点误差造成误判
  indexAt(t) { return this.list.findIndex(s => !s.deleted && t >= s.start_s - EPS && t < s.end_s); },
  nextActiveAfter(t) { return this.list.findIndex(s => !s.deleted && s.start_s - EPS > t); },
  setCur(i) { if (i !== this.cur) { this.cur = i; emit('cur', i); } },

  /** dir = +1 / -1，从当前回合（或当前时间）移到下一个 / 上一个未删除的回合 */
  neighbor(dir, t) {
    const idx = this.list.map((_, i) => i).filter(i => !this.list[i].deleted);
    if (!idx.length) return -1;
    let pos = idx.indexOf(this.cur);
    if (pos < 0) {
      const after = idx.findIndex(i => this.list[i].start_s > t);
      pos = dir > 0 ? (after < 0 ? idx.length : after) - 1 : (after < 0 ? idx.length : after);
    }
    return idx[Math.min(idx.length - 1, Math.max(0, pos + dir))];
  },

  _touch(seg) { seg.source = 'manual'; this.dirty = true; this.sort(); emit('segments', this); },

  /** 以下修改函数返回 null 表示成功，返回字符串表示没改的原因 */
  setStart(t) {
    const s = this.list[this.cur];
    if (!s) return '先选中一分';
    if (t >= s.end_s) return `没改：${t.toFixed(1)} 秒晚于这一分的终点，选中的可能不是你想改的那一分`;
    s.start_s = +t.toFixed(2); this._touch(s); return null;
  },
  setEnd(t) {
    const s = this.list[this.cur];
    if (!s) return '先选中一分';
    if (t <= s.start_s) return `没改：${t.toFixed(1)} 秒早于这一分的起点，选中的可能不是你想改的那一分`;
    s.end_s = +t.toFixed(2); this._touch(s); return null;
  },
  add(t, len = 5) {
    const s = { start_s: +t.toFixed(2), end_s: +(t + len).toFixed(2), source: 'manual', hits: null };
    this.list.push(s); this.cur = -1; this.sort(); this.cur = this.list.indexOf(s);
    this.dirty = true; emit('segments', this); return null;
  },
  /** 在时刻 t 把选中的一分拆成两分：前一段到 t 结束，后一段从 t 开始 */
  split(t) {
    const s = this.list[this.cur];
    if (!s) return '先选中一分';
    if (s.deleted) return '这一分已删除，先按 Del 恢复';
    if (t <= s.start_s + 0.3 || t >= s.end_s - 0.3) return '没拆：当前时刻不在选中这一分的中间（离起止都要超过 0.3 秒）';
    const second = { start_s: +t.toFixed(2), end_s: s.end_s, source: 'manual', hits: null };
    s.end_s = +t.toFixed(2); s.hits = null;
    this.list.push(second); this.cur = -1; this.sort(); this.cur = this.list.indexOf(second);
    s.source = 'manual'; this.dirty = true; emit('segments', this); return null;
  },
  /** 把选中的一分和下一分（跳过已删除的）合并成一分 */
  merge() {
    const s = this.list[this.cur];
    if (!s) return '先选中一分';
    if (s.deleted) return '这一分已删除，先按 Del 恢复';
    const next = this.list.find(x => !x.deleted && x !== s && x.start_s >= s.start_s);
    if (!next) return '后面没有可以合并的一分';
    s.end_s = Math.max(s.end_s, next.end_s); s.hits = null;
    this.list.splice(this.list.indexOf(next), 1);
    this.cur = this.list.indexOf(s);
    this._touch(s); return null;
  },
  toggleDelete() {
    const s = this.list[this.cur];
    if (!s) return '先选中一分';
    s.deleted = !s.deleted; this._touch(s); return null;
  },

  async save(videoId) {
    const body = { ...this.raw, segments: this.list.map((s, i) => ({ ...s, id: i + 1 })),
                   reviewed_until: this.reviewedUntil, edited: new Date().toISOString() };
    delete body.sources;
    const r = await api.saveSegments(videoId, body);
    this.loadedFrom = this.reviewedUntil == null ? r.saved : `${r.saved} + 自动结果（${this.reviewedUntil.toFixed(0)} 秒之后）`;
    this.dirty = false; emit('segments', this);
    return r.saved;
  },

  summary(duration) {
    const act = this.active();
    const kept = act.reduce((t, s) => t + (s.end_s - s.start_s), 0);
    return { count: act.length, kept, ratio: duration ? kept / duration : null,
             manual: this.list.filter(s => s.source === 'manual').length,
             deleted: this.list.filter(s => s.deleted).length };
  },
};
