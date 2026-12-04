// 球路视图验收：只写 doubles02，测试运行器负责备份和还原。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const base = `http://localhost:${port}`;
const fixture = { fps: 30, done_rallies: [0, 14], hits: [
  { t: 0.2667, frame: 8, hitter: 'far', pos: null, src: 'manual' },
  { t: 0.9, frame: 27, hitter: 'B', pos: [2, 3], src: 'manual' },
  { t: 14.5, frame: 435, hitter: 'A', pos: [4, 2], src: 'manual' },
] };
const t = await launch({ outDir: 'working/test/shots-browser', port: 9449 });
try {
  const saved = await fetch(`${base}/api/doubles02/hits`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fixture) });
  if (!saved.ok) throw new Error(`保存测试击球失败：${saved.status}`);
  const response = await fetch(`${base}/api/doubles02/shots`);
  if (!response.ok) throw new Error(`球路接口失败：${response.status}`);
  const data = await response.json();
  const first = data.rallies.find(r => r.start_s === 0);
  const second = data.rallies.find(r => r.start_s === 14);
  const a = first?.shots?.[0], b = first?.shots?.[1];
  t.check('接口按已确认分输出击球和接球位置', data.video_id === 'doubles02' && first?.shots.length === 2 && a?.hitter === 'far' && b?.hitter === 'B' && JSON.stringify(a.end_m) === '[2,3]' && a.end_source === 'receiver', JSON.stringify(first));
  t.check('最后一拍不连接下一分', b?.end_m === null && second?.shots.length === 1 && second.shots[0].end_m === null, JSON.stringify([b, second]));
  t.check('远端候选脚点可用于球路起点', Array.isArray(a?.start_m) && a.start_source === 'far_candidate', JSON.stringify(a));
  t.check('接口输出跨网球路的起点区、终点区和方向', /^far_(front|mid|back)_(left|center|right)$/.test(a?.start_zone) && a.end_zone === 'near_mid_left' && a.direction === 'straight', JSON.stringify(a));
  t.check('末拍保留起点区，终点区和方向留空', b?.start_zone === 'near_mid_left' && b.end_zone === null && b.direction === null, JSON.stringify(b));

  await t.goto(`${base}/?video=doubles02&view=shots`, 5000);
  await t.js(`[...document.querySelectorAll('.rally')].filter(e => !e.classList.contains('deleted'))[0].click()`);
  await sleep(1800);
  const visible = await t.js(`(() => { const court = document.querySelector('.shots-court'); return { court: !!court && court.getBoundingClientRect().width > 0, arrows: court?.querySelectorAll('.shots-lines line').length || 0, buttons: document.querySelectorAll('button[data-shot-id]').length, text: document.getElementById('panelBody').textContent }; })()`);
  t.check('球路视图显示球场、箭头和两拍', visible.court && visible.arrows >= 1 && visible.buttons === 2, JSON.stringify(visible));
  const routeText = await t.js(`Array.from(document.querySelectorAll('.shot-route'), route => route.textContent)`);
  t.check('球路列表显示首拍分区和直线，并保留末拍起点', routeText.length === 2 && /远端.*近端.*直线|直线.*远端.*近端/.test(routeText[0]) && /近端/.test(routeText[1]) && !/直线|斜线/.test(routeText[1]), JSON.stringify(routeText));
  await t.js(`document.querySelector('button[data-shot-id="${a.shot_id}"]').click()`);
  await sleep(1000);
  const now = await t.js(`document.getElementById('video').currentTime`);
  t.check('点击击球列表跳转到该拍', Math.abs(now - a.hit_time_s) < 0.1, `${now} / ${a.hit_time_s}`);
  t.check('选中的球路以虚线高亮', await t.js(`!!document.querySelector('.shots-lines g.selected line[stroke-dasharray]')`));
  await t.shot('shots');

  const crossFixture = { ...fixture, hits: fixture.hits.map(h => h.frame === 27 ? { ...h, pos: [0, 3] } : h) };
  const savedCross = await fetch(`${base}/api/doubles02/hits`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(crossFixture) });
  if (!savedCross.ok) throw new Error(`保存斜线测试击球失败：${savedCross.status}`);
  const cross = await fetch(`${base}/api/doubles02/shots`).then(r => r.json());
  t.check('横移足够的跨网球路标为斜线', cross.rallies[0]?.shots[0]?.direction === 'cross');
  await t.goto(`${base}/?video=doubles02&view=shots`, 4000);
  await t.js(`document.querySelector('.rally:not(.deleted)').click()`);
  await sleep(1200);
  t.check('球路列表显示斜线', await t.js(`document.querySelector('.shot-route')?.textContent.includes('斜线')`));

  await t.js(`(() => {
    const fetchReal = window.fetch;
    window.fetch = async (url, options) => {
      const response = await fetchReal(url, options);
      if (url !== '/api/doubles02/shots' || !response.ok) return response;
      const payload = await response.json();
      payload.rallies[0].shots[0].start_source = 'far_pre_jump';
      return Response.json(payload);
    };
    const tabs = [...document.querySelectorAll('#viewTabs button')];
    tabs.find(b => b.textContent.startsWith('片段')).click();
    tabs.find(b => b.textContent.startsWith('球路')).click();
  })()`);
  await sleep(1200);
  const preJumpDisplay = await t.js(`(() => ({
    text: document.querySelector('.shot-route')?.textContent,
    dashed: !!document.querySelector('.shots-lines line[stroke-dasharray]')
  }))()`);
  t.check('起跳前脚点带说明并显示虚线', preJumpDisplay.text?.includes('用起跳前脚点') && preJumpDisplay.dashed, JSON.stringify(preJumpDisplay));
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
