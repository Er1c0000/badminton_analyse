// 片段视图：当前这一分的信息、整体统计、修正快捷键。
import { state, on, fmt, toast } from '../state.js';
import { segs } from '../segments.js';

let body = null;

function html() {
  const s = segs.list[segs.cur];
  const sum = segs.summary(state.video?.duration_s);
  const cur = s ? `
    <table>
      <tr><td>序号</td><td>${s.deleted ? '已删除' : `第 ${segs.number(s)} 分 / 共 ${sum.count} 分`}</td></tr>
      <tr><td>起点</td><td class="mono">${fmt.mmss(s.start_s, 2)}</td></tr>
      <tr><td>终点</td><td class="mono">${fmt.mmss(s.end_s, 2)}</td></tr>
      <tr><td>时长</td><td>${(s.end_s - s.start_s).toFixed(1)} 秒</td></tr>
      <tr><td>来源</td><td>${s.source === 'manual' ? '人工修正' : '自动'}</td></tr>
      ${s.hits != null ? `<tr><td>击球声</td><td>${s.hits} 次（含邻场，仅供参考）</td></tr>` : ''}
    </table>` : '<div class="dim">没有选中的回合。点左侧列表，或者播放到某一分里。</div>';
  return `
    <h4>选中的一分（修正快捷键作用在它上面）</h4>${cur}
    <h4>核对进度</h4>
    <table>
      <tr><td>已核对到</td><td>${segs.reviewedUntil == null ? '整段（旧格式文件）' : `<span class="mono">${fmt.mmss(segs.reviewedUntil, 1)}</span>`}
        <button id="setReviewed" style="margin-left:6px" title="快捷键 R">设为当前时刻</button></td></tr>
    </table>
    <div class="dim small" style="margin-top:4px">这个时刻之前用你的修正；之后用最新的自动切割结果，算法改进后重新运行 segment 会自动更新。时间轴上方的蓝线是已核对的范围。</div>
    <h4>整体</h4>
    <table>
      <tr><td>回合数</td><td>${sum.count} 分</td></tr>
      <tr><td>保留时间</td><td>${fmt.mmss(sum.kept, 0)} / 原片 ${fmt.mmss(state.video?.duration_s, 0)}
        ${sum.ratio != null ? `（${(sum.ratio * 100).toFixed(0)}%）` : ''}</td></tr>
      <tr><td>人工修正</td><td>${sum.manual} 处，删除 ${sum.deleted} 处</td></tr>
      <tr><td>数据来源</td><td class="small">${segs.loadedFrom}${segs.dirty ? ' <b style="color:var(--cur)">· 有未保存的修改</b>' : ''}</td></tr>
    </table>
    <h4>修正快捷键</h4>
    <table class="keys">
      <tr><td><kbd>[</kbd> <kbd>]</kbd></td><td>把当前这一分的起点 / 终点设为当前时刻。起点放在发球举拍时（第一次击球前 1–2 秒），终点放在球落地时</td></tr>
      <tr><td><kbd>N</kbd></td><td>在当前时刻新建一分（默认 5 秒）</td></tr>
      <tr><td><kbd>X</kbd></td><td>在当前时刻把这一分拆成两分（两分连成一段时用）</td></tr>
      <tr><td><kbd>M</kbd></td><td>把这一分和下一分合并（一分被切成两段时用）</td></tr>
      <tr><td><kbd>Del</kbd></td><td>删除 / 恢复当前这一分</td></tr>
      <tr><td><kbd>R</kbd></td><td>把“已核对到”设为当前时刻</td></tr>
      <tr><td><kbd>S</kbd></td><td>保存到 labels/，不覆盖自动结果</td></tr>
    </table>
    <h4>播放快捷键</h4>
    <table class="keys">
      <tr><td><kbd>空格</kbd></td><td>播放 / 暂停</td></tr>
      <tr><td><kbd>↑</kbd> <kbd>↓</kbd></td><td>上一分 / 下一分</td></tr>
      <tr><td><kbd>←</kbd> <kbd>→</kbd></td><td>后退 / 前进 2 秒</td></tr>
      <tr><td><kbd>,</kbd> <kbd>.</kbd></td><td>逐帧后退 / 前进</td></tr>
    </table>`;
}

function refresh() {
  if (!body || state.view !== 'segments') return;
  body.innerHTML = html();
  body.querySelector('#setReviewed').onclick = () => { segs.setReviewed(state.time); toast(`已核对到 → ${fmt.mmss(state.time)}（按 S 保存）`); };
}
on('cur', refresh);
on('segments', refresh);

export default {
  id: 'segments', label: '片段', title: '片段：每一分的起止',
  available: v => v.has.segments_auto || v.has.segments_manual || `还没有切片结果，先运行 .\\run.bat segment ${v.id}`,
  render(el) { body = el; refresh(); },
};
