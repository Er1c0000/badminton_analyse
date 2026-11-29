// 验收：场地标定视图。在 doubles02 上点 4 个交点 → 画出场地线 → 保存 → 选区改为自动生成、不能手画。
// run_web_tests.sh 负责备份并还原 configs/doubles02_court.json（测试前不存在，测完删除）。
import { launch, sleep } from './cdp.mjs';

const port = process.argv[2] || '8766';
const t = await launch();
try {
  await t.goto(`http://localhost:${port}/?video=doubles02&view=segments`, 3500);
  await t.js(`(() => { const v = document.getElementById('video'); v.pause(); v.currentTime = 5; })()`); await sleep(600);
  await t.js(`[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('标定')).click()`); await sleep(800);
  const nPts = await t.js(`document.querySelectorAll('#calSvg circle').length`);
  t.check('标定视图显示 32 个可点的交点', nPts === 32, `${nPts} 个`);
  t.check('进入标定后画布可以点', await t.js(`getComputedStyle(document.getElementById('overlay')).pointerEvents === 'auto'`));

  // 4 个交点：近端两角、远端两角，放在画面里一个合理的梯形上（原图像素）
  const picks = { near_base_L: [80, 1000], near_base_R: [1880, 1000], far_base_L: [560, 470], far_base_R: [1360, 470] };
  const geo = await t.js(`(() => { const v = document.getElementById('video'); const r = v.getBoundingClientRect(); return { x: r.left, y: r.top, s: v.clientWidth / v.videoWidth }; })()`);
  for (const [k, [x, y]] of Object.entries(picks)) {
    await t.js(`document.querySelector('#calSvg circle[data-k="${k}"]').dispatchEvent(new MouseEvent('click', { bubbles: true }))`); await sleep(150);
    const sx = geo.x + x * geo.s, sy = geo.y + y * geo.s;
    await t.mouse('mousePressed', sx, sy); await t.mouse('mouseReleased', sx, sy); await sleep(250);
  }
  await sleep(800);
  const panel = await t.js(`document.getElementById('panelBody').innerText`);
  t.check('点够 4 个后算出标定并显示误差', /已放 4 个点；误差/.test(panel), panel.match(/已放[^\n]*/)?.[0]);
  const blue = await t.js(`(() => { const c = document.getElementById('overlay'); const d = c.getContext('2d').getImageData(0, 0, c.width, c.height).data; let n = 0; for (let i = 0; i < d.length; i += 4) if (d[i+3] > 0 && d[i+2] > 200 && d[i] < 120) n++; return n; })()`);
  t.check('画面上画出了场地线', blue > 1000, `蓝色像素 ${blue}`);
  await t.shot('calibrate');

  await t.js(`document.getElementById('calSave').click()`); await sleep(1000);
  const court = await t.js(`fetch('/api/doubles02/court').then(r => r.json())`);
  t.check('标定已保存', court.segments?.length === 1 && Object.keys(court.segments[0].points).length === 4,
    `${court.segments?.length} 段，最大误差 ${court.segments?.[0] && Math.max(...Object.values(court.segments[0].error_px))}px`);
  t.check('保存后有自动选区', (court.segments?.[0]?.roi?.length || 0) >= 8);

  // 切回片段视图：画布不再可点；手动编辑选区被拒绝
  await t.js(`[...document.querySelectorAll('#viewTabs button')].find(b => b.textContent.startsWith('片段')).click()`); await sleep(500);
  t.check('离开标定后画布恢复不可点', await t.js(`getComputedStyle(document.getElementById('overlay')).pointerEvents === 'none'`));
  if (!(await t.js(`document.querySelector('#layerToggles label input')?.checked`))) {
    await t.js(`document.querySelector('#layerToggles label input').click()`); await sleep(500);
  }
  await t.js(`[...document.querySelectorAll('#layerToggles button')].find(b => b.textContent === '编辑').click()`); await sleep(400);
  const toast = await t.js(`document.getElementById('toast').textContent`);
  t.check('标定过的段不能手画选区', toast.includes('场地标定') && !(await t.js(`document.body.classList.contains('roi-editing')`)), toast);
} catch (err) {
  t.check('脚本异常', false, err.message);
}
process.exit(t.finish() ? 1 : 0);
