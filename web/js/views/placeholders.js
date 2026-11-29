// 还没实现的视图：先占位，说明会显示什么、属于哪一步、需要什么数据。
function placeholder({ id, label, step, what, needs }) {
  return {
    id, label, title: `${label}（${step} 实现）`,
    available: () => true,
    render(el, video) {
      const rows = needs.map(([name, ok, how]) => {
        const has = ok(video);
        return `<li>${has ? '✅' : '⬜'} ${name}${has ? '' : `：<code>${how.replace('{id}', video.id)}</code>`}</li>`;
      }).join('');
      el.innerHTML = `
        <div class="placeholder">
          <p><b>${label}</b> 将在 <b>${step}</b> 实现。</p>
          <p>${what}</p>
          <p>需要的数据：</p><ul>${rows}</ul>
        </div>`;
    },
  };
}

const webData = name => v => v.has.web_data.includes(name);

export default [
  placeholder({
    id: 'heatmap', label: '热度图', step: 'W3',
    what: '主场内脚点分布，可按“全部 / 仅回合内 / 仅空闲 / 指定回合”筛选。先在画面坐标上做；场地标定（P1）完成后加俯视球场版。',
    needs: [['人体检测', v => v.has.persons, '.\\run.bat detect {id}'],
            ['网页数据包', webData('heatmap_all'), '.\\run.bat build-web {id}']],
  }),
  placeholder({
    id: 'shuttle', label: '球轨迹', step: 'W5',
    what: '当前这一分的球飞行路线叠在画面上，区分模型检出、插值补点和缺失的帧；显示出点率。',
    needs: [['球追踪（TrackNet）', webData('shuttle'), '待 W5 封装 TrackNet 后生成']],
  }),
  placeholder({
    id: 'pose', label: '骨架', step: 'W5',
    what: '选一个人，叠加 17 个关节点，配合 0.25 倍慢放和逐帧看动作。',
    needs: [['带关节点的人体检测', webData('pose'), '待 W5 重跑检测并保存关节点']],
  }),
  placeholder({
    id: 'signals', label: '信号', step: 'W4',
    what: '运动量、击球声、球点出现率等曲线和视频同步，背景叠加自动切割和人工标注，用来看漏切和误切。',
    needs: [['信号曲线', v => v.has.signals, '.\\run.bat segment {id}'],
            ['网页数据包', webData('signals'), '.\\run.bat build-web {id}']],
  }),
  placeholder({
    id: 'stats', label: '统计', step: 'W3',
    what: '一场的概况：几分、每分时长分布、打球时间占比、最长的几分；点柱子列出并连播对应的回合。',
    needs: [['切片结果', v => v.has.segments_auto || v.has.segments_manual, '.\\run.bat segment {id}']],
  }),
];
