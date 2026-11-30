// 验收：站位视图（俯视回放 + 热度图），只读，用 doubles03（有检测和场地标定）。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const t = await launch();
const count = test => t.js(`(() => { const c = document.getElementById('tvCanvas'); if (!c) return -1; const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (${test}) n++; return n; })()`);
const NEAR = 'Math.abs(d[i]-0x39) < 12 && Math.abs(d[i+1]-0x87) < 12 && Math.abs(d[i+2]-0xe5) < 12';
const FAR = 'Math.abs(d[i]-0xa0) < 8 && Math.abs(d[i+1]-0xa6) < 8 && Math.abs(d[i+2]-0xb0) < 8';
const HEAT = 'Math.max(d[i], d[i+1], d[i+2]) - Math.min(d[i], d[i+1], d[i+2]) > 40';   // 有颜色的像素（热度、轮廓、点）
try {
  const t0 = Date.now();
  const D = await (await fetch(`http://localhost:${port}/api/doubles03/frames/court`)).json();
  const pts = D.p.flat();
  const inRange = pts.filter(([x, y]) => x > -1 && x < 7.2 && y > -0.5 && y < 15.2).length;
  t.check('接口返回球场坐标的站位', D.t?.length > 10000 && inRange === pts.length,
    `${D.t?.length} 个采样时刻，${pts.length} 个脚点，${inRange} 个在场地外扩范围内，耗时 ${Date.now() - t0} 毫秒`);

  await t.goto(`http://localhost:${port}/?video=doubles03&view=heatmap`, 2500);
  for (let i = 0; i < 40 && !(await t.js(`!!document.getElementById('tvCanvas')`)); i++) await sleep(500);
  // 跳到第 20 分的中间（回合内，近端一般有两个人）
  const seg = await t.js(`(async () => { const r = await fetch('/api/doubles03/segments').then(r => r.json()); const s = r.segments.filter(s => !s.deleted)[19]; return [s.start_s, s.end_s]; })()`);
  const mid = (seg[0] + seg[1]) / 2;
  await t.js(`(() => { const v = document.getElementById('video'); v.pause(); v.currentTime = ${mid}; })()`); await sleep(1200);
  const defFilter = await t.js(`document.getElementById('tvFilter').value`);
  t.check('有近端身份数据时，默认筛选是“当前这一局”', defFilter === 'game', defFilter);
  await t.js(`(() => { const s = document.getElementById('tvFilter'); s.value = 'rally'; s.dispatchEvent(new Event('change')); })()`); await sleep(800);
  const heat = await count(HEAT), near = await count(NEAR), far = await count(FAR);
  t.check('热度图画出来了', heat > 1500, `有颜色的像素 ${heat}`);
  t.check('当前时刻的近端、远端点画出来了', near > 50 && far > 50, `近端色像素 ${near}，远端色像素 ${far}`);
  const now = await t.js(`document.getElementById('tvNow').textContent`);
  t.check('显示此刻近端、远端人数', /近端 \d 人.* · 远端 \d 人/.test(now), now);
  const legend = await t.js(`document.getElementById('tvLegend').textContent`);
  const nB = await count('Math.abs(d[i]-0xd9) < 12 && Math.abs(d[i+1]-0x59) < 12 && Math.abs(d[i+2]-0x26) < 12');
  t.check('有近端身份数据时，近端分成 A、B 两色并标字母', legend.includes('近端 A') && /A ✓ B ✓/.test(now) && nB > 50, `图例：${legend.trim().replace(/\s+/g, ' ')}；B 色像素 ${nB}`);
  const pair = await t.js(`document.getElementById('tvPair').textContent`);
  t.check('A、B 连线：实时显示站位类型、距离、前后差和左右差', /(前后站位|左右站位|斜线).*相距 [\d.]+ 米.*前后差.*左右差/.test(pair), pair);
  const statsAll = await t.js(`document.getElementById('tvStats').textContent`);
  t.check('统计里有两人站位占比和平均相距', /两人站位前后 \d+%.*左右 \d+%.*斜线 \d+%/.test(statsAll.replace(/\s+/g, '')) || /两人站位/.test(statsAll) && /平均相距/.test(statsAll), (statsAll.match(/两人站位[^米]*米/) || [''])[0].replace(/\s+/g, ' '));
  t.check('站位统计有分母', /\d+\/\d+/.test(statsAll) && statsAll.includes('前 / 中 / 后场'), statsAll.replace(/\s+/g, ' ').slice(0, 120));
  await t.shot('topview');

  // 筛选“当前这一分”：样本数应该远少于“仅回合内”
  const samples = () => t.js(`+document.getElementById('tvStats').textContent.match(/(\\d+) 个采样时刻/)[1]`);
  const nRally = await samples();
  await t.js(`(() => { const s = document.getElementById('tvFilter'); s.value = 'cur'; s.dispatchEvent(new Event('change')); })()`); await sleep(400);
  const nCur = await samples();
  t.check('筛选“当前这一分”只统计这一分', nCur > 0 && nCur < nRally / 10, `仅回合内 ${nRally} 个，当前这一分 ${nCur} 个（这一分 ${(seg[1] - seg[0]).toFixed(1)} 秒）`);
  await t.shot('topview_cur');

  // 当前这一局 + 只看近端 A：样本数介于“这一分”和“回合内”之间；表格里有 A、B 各自的分区占比
  await t.js(`(() => { const s = document.getElementById('tvFilter'); s.value = 'game'; s.dispatchEvent(new Event('change')); const w = document.getElementById('tvWho'); w.value = 'A'; w.dispatchEvent(new Event('change')); })()`); await sleep(500);
  const nGame = await samples();
  const st = await t.js(`document.getElementById('tvStats').textContent`);
  t.check('筛选“当前这一局”、只看近端 A', nGame > nCur && nGame < nRally && /A 前 \/ 中 \/ 后/.test(st), `这一局 ${nGame} 个采样时刻；${(st.match(/A 前[^）]*）/) || [''])[0]}`);
  await t.shot('topview_game_A');
  await t.js(`(() => { const w = document.getElementById('tvWho'); w.value = 'both'; w.dispatchEvent(new Event('change')); })()`); await sleep(500);
  const leg2 = await t.js(`document.getElementById('tvLegend').textContent`);
  const stG = await t.js(`document.getElementById('tvStats').textContent`);
  t.check('统计里有 A、B 覆盖面积和重叠面积', /覆盖范围（80% 时间）.*A [\d.]+ 平方米.*B [\d.]+ 平方米.*两人重叠 [\d.]+ 平方米/.test(stG.replace(/\s+/g, ' ')), (stG.replace(/\s+/g, ' ').match(/覆盖范围[^常]*/) || [''])[0]);
  t.check('A、B 两色热度图：图例有 A、B 两条色阶', /A\s*≥[\d.]+ 秒\/格[\s\S]*B\s*≥[\d.]+ 秒\/格/.test(leg2), leg2.replace(/\s+/g, ' ').trim());
  await t.shot('topview_game_both');
  // 覆盖范围（实线）、常驻区域（虚线）可以单独隐藏：关掉两个，画面要变，图例不再提实线
  const sigC = () => t.js(`(() => { const c = document.getElementById('tvCanvas'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let h = 0; for (let i = 0; i < d.length; i += 97) h = (h * 31 + d[i]) % 1000000007; return h; })()`);
  const c0 = await sigC();
  await t.js(`document.getElementById('tvC80').click(); document.getElementById('tvC50').click()`); await sleep(400);
  const c1 = await sigC(), leg4 = await t.js(`document.getElementById('tvLegend').textContent`);
  t.check('可以隐藏覆盖范围和常驻区域轮廓线', c0 !== c1 && !leg4.includes('实线'), '');
  await t.js(`document.getElementById('tvC80').click(); document.getElementById('tvC50').click()`); await sleep(300);
  // 两人共同区域：图例注明“不代表同时在”
  await t.js(`(() => { const w = document.getElementById('tvWho'); w.value = 'overlap'; w.dispatchEvent(new Event('change')); })()`); await sleep(500);
  const leg3 = await t.js(`document.getElementById('tvLegend').textContent`);
  t.check('两人共同区域：图例注明不代表同时在', leg3.includes('不代表同时'), leg3.replace(/\s+/g, ' ').trim().slice(0, 80));
  await t.shot('topview_game_overlap');
  // 平滑 / 网格切换：画面要变
  await t.js(`(() => { const w = document.getElementById('tvWho'); w.value = 'both'; w.dispatchEvent(new Event('change')); })()`); await sleep(500);
  const sig = () => t.js(`(() => { const c = document.getElementById('tvCanvas'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let h = 0; for (let i = 0; i < d.length; i += 97) h = (h * 31 + d[i]) % 1000000007; return h; })()`);
  const s1 = await sig();
  await t.js(`document.getElementById('tvSmooth').click()`); await sleep(400);
  const s2 = await sig();
  t.check('平滑 / 网格切换后热度图变化', s1 !== s2, '');
  await t.shot('topview_game_grid');
  await t.js(`document.getElementById('tvSmooth').click()`); await sleep(300);
  await t.js(`(() => { const s = document.getElementById('tvFilter'); s.value = 'cur'; s.dispatchEvent(new Event('change')); const w = document.getElementById('tvWho'); w.value = 'all'; w.dispatchEvent(new Event('change')); })()`); await sleep(300);

  // 关掉热度图：蓝色格子消失，只剩点
  await t.js(`document.getElementById('tvHeat').click()`); await sleep(400);
  const heatOff = await count(HEAT);
  t.check('关掉热度图后只剩点', heatOff < heat / 5, `蓝色像素 ${heat} → ${heatOff}`);
  await t.js(`document.getElementById('tvHeat').click()`); await sleep(300);

  // 悬停提示
  await t.js(`(() => { const c = document.getElementById('tvCanvas'); const r = c.getBoundingClientRect(); c.dispatchEvent(new MouseEvent('mousemove', { clientX: r.left + r.width / 2, clientY: r.top + r.height * 0.8, bubbles: true })); })()`);
  await sleep(200);
  const tip = await t.js(`document.getElementById('tvTip').textContent`);
  t.check('悬停显示格子位置和停留时间', /米.*秒/.test(tip), tip);

  // 播放时同步：播 2 秒，点的位置跟着变
  const before = await t.js(`document.getElementById('tvNow').textContent`);
  await t.js(`document.querySelector('[data-mode=all]').click(); document.getElementById('video').play()`); await sleep(2000);
  await t.js(`document.getElementById('video').pause()`); await sleep(300);
  const after = await t.js(`document.getElementById('tvNow').textContent`);
  t.check('播放时站位跟着视频时间更新', before.slice(0, 7) !== after.slice(0, 7), `${before} → ${after}`);
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
